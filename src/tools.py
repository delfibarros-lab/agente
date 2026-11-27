"""Herramientas del agente. Las mismas funciones se usan:
- como tools de Claude (tool calling) en modo LLM,
- directamente por el orquestador en modo offline,
- y equivalen 1:1 a los nodos "Postgres Tool" / "Vector Store Tool" del workflow n8n.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from . import rag, rules
from .etl import connect

MASK = lambda s: s[:4] + "•••" + s[-2:] if s else s  # noqa: E731  (PII: nunca mandamos el ID crudo al LLM)


def get_transaction(id_transaccion: str) -> dict:
    con = connect()
    r = con.execute("SELECT * FROM transacciones WHERE id = ?", (id_transaccion,)).fetchone()
    if not r:
        raise LookupError(f"Transacción {id_transaccion} inexistente")
    return dict(r)


def get_event_logs(id_transaccion: str) -> list[dict]:
    con = connect()
    return [dict(r) for r in con.execute(
        "SELECT ts, evento, servicio, codigo, detalle, severity FROM logs_eventos "
        "WHERE id_transaccion = ? ORDER BY ts", (id_transaccion,))]


def get_customer_history(cliente: str, fecha_referencia: str, id_transaccion: str | None = None) -> dict:
    con = connect()
    ref = datetime.strptime(fecha_referencia[:10], "%Y-%m-%d")
    desde = (ref - timedelta(days=182)).strftime("%Y-%m-%d")
    casos = [dict(r) for r in con.execute(
        """SELECT c.id_caso, c.id_transaccion, c.motivo, c.resolucion, c.fecha_apertura
           FROM casos_historicos c JOIN transacciones t ON t.id = c.id_transaccion
           WHERE t.cliente = ? ORDER BY c.fecha_apertura""", (cliente,))]
    cbs_6m = [c for c in casos if desde <= c["fecha_apertura"] <= fecha_referencia[:10]]
    txs = [dict(r) for r in con.execute(
        "SELECT id, fecha, pais, canal, monto_usd, estado FROM transacciones WHERE cliente = ?", (cliente,))]
    tx = next((t for t in txs if t["id"] == id_transaccion), None)
    app_dia = sum(t["monto_usd"] for t in txs
                  if tx and t["fecha"] == tx["fecha"] and t["canal"] == "App Móvil")
    paises_24h = len({t["pais"] for t in txs if tx and t["fecha"] == tx["fecha"]}) if tx else 1
    return {
        "cliente": MASK(cliente),
        "transacciones_totales": len(txs),
        "cbs_totales": len(casos),
        "cbs_6m": len(cbs_6m),
        "casos_ids": [c["id_caso"] for c in cbs_6m],
        "casos_misma_txn": [c["id_caso"] for c in casos if c["id_transaccion"] == id_transaccion],
        "motivos_previos": sorted({c["motivo"] for c in casos}),
        "app_mismo_dia_usd": round(app_dia, 2),
        "paises_24h": paises_24h,
    }


def get_merchant_profile(comercio: str) -> dict:
    con = connect()
    q = """
    WITH m AS (
      SELECT t.comercio, COUNT(*) AS txs,
             SUM(CASE WHEN t.estado IN ('Contracargo iniciado','En disputa')
                       OR EXISTS (SELECT 1 FROM casos_historicos c WHERE c.id_transaccion = t.id)
                 THEN 1 ELSE 0 END) AS con_cb,
             SUM(t.monto_usd) AS volumen
      FROM transacciones t GROUP BY t.comercio)
    SELECT m.*, (SELECT SUM(con_cb)*1.0/SUM(txs) FROM m) AS tasa_cartera FROM m WHERE comercio = ?"""
    r = con.execute(q, (comercio,)).fetchone()
    res = dict(con.execute(
        """SELECT SUM(resolucion='A favor del comercio') AS gana, COUNT(*) AS n,
                  AVG(tiempo_resolucion_dias) AS t_medio
           FROM casos_historicos c JOIN transacciones t ON t.id=c.id_transaccion WHERE t.comercio = ?""",
        (comercio,)).fetchone())
    return {
        "comercio": comercio, "transacciones": r["txs"], "con_cb": r["con_cb"],
        "tasa_cb": round(r["con_cb"] / r["txs"], 3), "tasa_cb_cartera": round(r["tasa_cartera"], 3),
        "volumen_usd": round(r["volumen"], 2), "casos_historicos": res["n"],
        "win_rate_comercio": round((res["gana"] or 0) / res["n"], 2) if res["n"] else None,
        "tiempo_medio_dias": round(res["t_medio"], 1) if res["t_medio"] else None,
        "internacional": comercio in rules.INTERNATIONAL_MERCHANTS,
    }


def search_policies(query: str, categoria: str = "TODAS", k: int = 4) -> list[dict]:
    hits = rag.get_index().search(query, fuente="politica", k=12)
    out = [{"id": c.ref_id, "score": s, "texto": c.contenido} for c, s in hits
           if categoria == "TODAS" or c.metadata["categoria"] == categoria]
    return out[:k]


def find_similar_cases(txn: dict, motivo: str, descripcion: str = "", k: int = 3) -> list[dict]:
    return rag.similar_cases(txn, motivo, descripcion, k=k, exclude_txn=txn["id"])


def run_policy_checks(case: dict) -> dict:
    txn = get_transaction(case["id_transaccion"])
    logs = get_event_logs(txn["id"])
    cust = get_customer_history(txn["cliente"], case["fecha_reclamo"], txn["id"])
    merch = get_merchant_profile(txn["comercio"])
    findings = rules.evaluate_case(case, txn, logs, cust, merch)
    return {"hallazgos": [x.dict() for x in findings],
            "restricciones_duras": rules.hard_constraints(findings),
            "sla": rules.sla_target(case, txn, findings)}


# ---------------------------------------------------------------------------
# Definiciones para Claude (strict tool use)
# ---------------------------------------------------------------------------
def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


TOOL_SPECS = [
    {"name": "get_transaction",
     "description": "Devuelve la transacción completa (monto, comercio, canal, dispositivo, score antifraude, estado). "
                    "Usala primero para entender el caso.",
     "input_schema": _obj({"id_transaccion": {"type": "string", "description": "Ej: TXN-00031"}})},
    {"name": "get_event_logs",
     "description": "Timeline de eventos de procesamiento del pago (autorización, antifraude, webhooks, SLA). "
                    "Clave para detectar fallas técnicas y si el comercio fue notificado o respondió.",
     "input_schema": _obj({"id_transaccion": {"type": "string"}})},
    {"name": "get_customer_history",
     "description": "Historial del cliente: CBs previos (total y últimos 6 meses), casos sobre la misma transacción, "
                    "acumulado por App Móvil en el día y países en 24h.",
     "input_schema": _obj({"id_transaccion": {"type": "string"},
                           "fecha_referencia": {"type": "string", "description": "YYYY-MM-DD (fecha del reclamo)"}})},
    {"name": "get_merchant_profile",
     "description": "Perfil del comercio: tasa de CB vs la cartera, casos históricos, win-rate y tiempos.",
     "input_schema": _obj({"comercio": {"type": "string"}})},
    {"name": "search_policies",
     "description": "Búsqueda semántica + léxica en las políticas internas. Devuelve el texto con su ID (POL-...) "
                    "para que puedas citarlo. Hacé una búsqueda por cada tema relevante.",
     "input_schema": _obj({"query": {"type": "string"},
                           "categoria": {"type": "string", "enum": ["TODAS", "FRAUDE", "CHARGEBACK", "SLA", "EXCEPCIÓN"]}})},
    {"name": "find_similar_cases",
     "description": "Casos históricos similares (similitud semántica + atributos: motivo, comercio, método, canal, "
                    "score, monto) con su resolución. Usalos como precedente, no como verdad: hay resoluciones "
                    "históricas inconsistentes.",
     "input_schema": _obj({"id_transaccion": {"type": "string"}, "motivo": {"type": "string"},
                           "descripcion": {"type": "string"}})},
    {"name": "run_policy_checks",
     "description": "Ejecuta el motor de reglas determinístico sobre el caso actual. Devuelve hallazgos con política "
                    "asociada y 'restricciones_duras' que tu resolución NO puede contradecir.",
     "input_schema": _obj({"id_caso": {"type": "string"}})},
]


class ToolBox:
    """Ejecuta tools en el contexto de un caso y registra cada llamada (trazabilidad)."""

    def __init__(self, case: dict, tracer=None):
        self.case = case
        self.tracer = tracer
        self.calls: list[dict] = []
        self.retrieved_ids: set[str] = set()   # todo lo que el agente "vio" => base para detectar alucinaciones

    def run(self, name: str, args: dict) -> str:
        span = self.tracer.span(f"tool:{name}") if self.tracer else None
        try:
            result = self._dispatch(name, args)
            self._collect_ids(result)
            ok = True
        except Exception as exc:  # el error vuelve al modelo como tool_result con is_error
            result, ok = {"error": str(exc)}, False
        if span:
            span.end(estado="ok" if ok else "error", error=None if ok else result["error"])
        self.calls.append({"tool": name, "args": args, "ok": ok})
        return json.dumps(result, ensure_ascii=False, default=str)

    def _dispatch(self, name: str, a: dict):
        if name == "get_transaction":
            t = get_transaction(a["id_transaccion"])
            return {**t, "cliente": MASK(t["cliente"])}
        if name == "get_event_logs":
            return get_event_logs(a["id_transaccion"])
        if name == "get_customer_history":
            t = get_transaction(a["id_transaccion"])
            return get_customer_history(t["cliente"], a["fecha_referencia"], t["id"])
        if name == "get_merchant_profile":
            return get_merchant_profile(a["comercio"])
        if name == "search_policies":
            return search_policies(a["query"], a.get("categoria", "TODAS"))
        if name == "find_similar_cases":
            return find_similar_cases(get_transaction(a["id_transaccion"]), a["motivo"], a.get("descripcion", ""))
        if name == "run_policy_checks":
            return run_policy_checks(self.case)
        raise ValueError(f"Tool desconocida: {name}")

    def _collect_ids(self, obj) -> None:
        import re
        for m in re.findall(r"\b(?:POL-[A-Z]{2,3}-\d{3}|CB-\d{4}|TXN-\d{5})\b", json.dumps(obj, default=str)):
            self.retrieved_ids.add(m)
