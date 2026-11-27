"""Motor de reglas determinístico (políticas como código).

Por qué existe además del LLM:
1. Guardrail: lo que una política define de forma tajante (cripto no es elegible, >120 días
   se rechaza) no se le deja "a criterio" del modelo. El LLM recibe estos hallazgos como
   hechos y el post-procesamiento bloquea cualquier sugerencia que los contradiga.
2. Identificación de fallas: detecta errores operativos/técnicos en los logs y en los datos
   (controles antifraude que no actuaron, webhooks caídos, cargos dobles, etc.).
3. Es barato, auditable y testeable. El LLM aporta el razonamiento sobre lo ambiguo.

Cada hallazgo referencia la política o el log que lo origina => trazabilidad completa.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime

from .config import INTERNATIONAL_MERCHANTS

# efecto sobre la resolución
NO_ELEGIBLE = "no_elegible"
FAVOR_CLIENTE = "favor_cliente"
ESCALAR = "escalar"
PEND_DOC = "pendiente_documentacion"
INFO = "informativo"


@dataclass
class Finding:
    regla: str
    tipo: str                  # elegibilidad | error_operativo | falla_tecnica | riesgo | calidad_dato | sla
    severidad: str             # alta | media | baja
    detalle: str
    efecto: str = INFO
    politica: str | None = None
    evidencia: list[str] = field(default_factory=list)

    def dict(self) -> dict:
        return asdict(self)


def _d(value) -> date:
    return value if isinstance(value, date) else datetime.strptime(str(value)[:10], "%Y-%m-%d").date()


def _events(logs: list[dict], name: str) -> list[dict]:
    return [e for e in logs if e["evento"] == name]


MOBILE = {"iPhone 14", "Samsung S23", "Huawei P50", "iPad"}
DESKTOP = {"Desktop/Linux", "Chrome/Win", "Firefox/Mac"}


def evaluate_case(case: dict, txn: dict, logs: list[dict], customer: dict,
                  merchant: dict) -> list[Finding]:
    """Evalúa un caso nuevo contra políticas + logs + historial. Devuelve hallazgos."""
    f: list[Finding] = []
    tx_id = txn["id"]
    monto = float(txn["monto_usd"])
    score = int(txn["score_antifraude"])
    motivo = case["motivo"]

    # --- Elegibilidad -------------------------------------------------------
    if txn["metodo_pago"] == "Cripto":
        f.append(Finding("cripto_no_elegible", "elegibilidad", "alta",
                         "La transacción se pagó con cripto: no admite contracargo bajo ninguna circunstancia.",
                         NO_ELEGIBLE, "POL-EXC-003", [tx_id]))

    dias = (_d(case["fecha_reclamo"]) - _d(txn["fecha"])).days
    if dias > 120:
        f.append(Finding("fuera_de_plazo", "elegibilidad", "alta",
                         f"El reclamo se inició {dias} días después de la transacción (máximo 120).",
                         NO_ELEGIBLE, "POL-CB-001", [tx_id]))
    elif dias < 0:
        f.append(Finding("reclamo_previo_a_txn", "calidad_dato", "alta",
                         f"La fecha de reclamo es {abs(dias)} días ANTERIOR a la transacción. Dato inconsistente.",
                         ESCALAR, None, [tx_id]))

    docs = set(case.get("documentacion", []))
    faltan = {"comprobante", "comunicacion_comercio", "evidencia_cliente"} - docs
    vip = case.get("nivel_fidelidad") in {"Gold", "Platinum"}
    if faltan and not vip:
        f.append(Finding("documentacion_incompleta", "elegibilidad", "media",
                         f"Faltan elementos obligatorios: {', '.join(sorted(faltan))}. El caso no puede avanzar sin ellos.",
                         PEND_DOC, "POL-CB-002", [case["id_caso"]]))
    elif faltan and vip:
        f.append(Finding("vip_sin_documentacion", "elegibilidad", "baja",
                         f"Cliente {case['nivel_fidelidad']}: puede iniciar sin documentación inicial; "
                         "SLA prioritario de 5 días hábiles.", INFO, "POL-EXC-002", [case["id_caso"]]))

    # --- Controles antifraude que no actuaron (errores operativos) ----------
    aprobado_en_logs = any("APROBADO" in e["detalle"] for e in _events(logs, "FRAUD_CHECK")) \
        or bool(_events(logs, "PAYMENT_COMPLETED"))
    if score < 30 and (txn["estado"] != "Rechazada" or aprobado_en_logs):
        f.append(Finding("score_bajo_no_bloqueado", "error_operativo", "alta",
                         f"Score antifraude {score} (< 30) y la transacción igual se procesó "
                         f"(estado '{txn['estado']}'). El control de POL-FRD-001 no actuó: si es fraude, "
                         "la pérdida es atribuible a nuestro control, no al comercio.",
                         INFO, "POL-FRD-001", [tx_id]))
    for e in _events(logs, "FRAUD_ALERT"):
        m = re.search(r"\((\d+)\)", e["detalle"])
        if m and int(m.group(1)) >= 30:
            f.append(Finding("umbral_fraude_mal_configurado", "falla_tecnica", "media",
                             f"FraudEngine bloqueó por 'score debajo del umbral' con score {m.group(1)} "
                             "(el umbral de política es 30). Posible regla mal parametrizada.",
                             INFO, "POL-FRD-001", [f"{tx_id}@{e['ts']}"]))
        if _events(logs, "PAYMENT_COMPLETED") or txn["estado"] in {"Aprobada", "Resuelta"}:
            f.append(Finding("alerta_fraude_ignorada", "error_operativo", "alta",
                             "Hubo FRAUD_ALERT con bloqueo y aun así la transacción figura como liquidada/aprobada.",
                             INFO, "POL-FRD-001", [f"{tx_id}@{e['ts']}"]))

    if txn["canal"] == "IVR" and monto > 500:
        f.append(Finding("limite_ivr_excedido", "error_operativo", "alta",
                         f"Operación IVR por USD {monto:,.2f}; el límite por operación es USD 500. "
                         "No debió autorizarse.", INFO, "POL-FRD-003", [tx_id]))
    if txn["canal"] == "App Móvil" and customer.get("app_mismo_dia_usd", 0) > 3000:
        f.append(Finding("limite_app_diario_excedido", "error_operativo", "media",
                         f"El cliente acumuló USD {customer['app_mismo_dia_usd']:,.2f} por App Móvil ese día "
                         "(límite USD 3.000).", INFO, "POL-FRD-003", [tx_id]))

    if _events(logs, "GEO_ANOMALY") or customer.get("paises_24h", 1) > 3:
        det = "; ".join(e["detalle"] for e in _events(logs, "GEO_ANOMALY")) or \
              f"{customer['paises_24h']} países distintos en 24h"
        f.append(Finding("anomalia_geografica", "riesgo", "media", f"Señal geográfica: {det}.",
                         INFO, "POL-FRD-002", [tx_id]))

    if motivo == "Fraude con tarjeta robada":
        f.append(Finding("verificar_denuncia", "riesgo", "media",
                         "Verificar timestamp de la denuncia vs. la transacción: si es posterior a la denuncia "
                         "y la tarjeta no se bloqueó en 15 min, es inelegible para reembolso al comercio.",
                         INFO, "POL-FRD-004", [tx_id]))

    # --- Fallas técnicas en el procesamiento --------------------------------
    if _events(logs, "DOUBLE_CHARGE_DETECT"):
        f.append(Finding("cargo_doble_sistema", "falla_tecnica", "alta",
                         "PaymentGateway detectó cargo duplicado en esta transacción. El origen del reclamo es "
                         "un error interno, no del comercio.",
                         FAVOR_CLIENTE if motivo in {"Cargo duplicado", "Monto incorrecto"} else INFO,
                         None, [tx_id]))
    retries = [e for e in _events(logs, "TIMEOUT_RETRY") if "3/3" in e["detalle"]]
    if retries:
        f.append(Finding("timeout_reintentos_agotados", "falla_tecnica", "media",
                         "Timeout con la red y 3 reintentos: patrón asociado a cobros duplicados.",
                         INFO, None, [tx_id]))
    if _events(logs, "WEBHOOK_FAILED") and not _events(logs, "WEBHOOK_SENT"):
        f.append(Finding("webhook_comercio_fallido", "falla_tecnica", "alta",
                         "El webhook al comercio falló y no hay reenvío exitoso: el comercio pudo no enterarse "
                         "del CB. Antes de aplicar POL-CB-003 hay que re-notificar.",
                         ESCALAR, "POL-CB-003", [tx_id]))
    if _events(logs, "MERCHANT_NO_RESPONSE") and not (
            _events(logs, "WEBHOOK_FAILED") and not _events(logs, "WEBHOOK_SENT")):
        plazo = 15 if txn["comercio"] in INTERNATIONAL_MERCHANTS else 10
        f.append(Finding("comercio_sin_respuesta", "elegibilidad", "alta",
                         f"El comercio no respondió dentro de los {plazo} días hábiles: corresponde resolver "
                         "a favor del cliente.", FAVOR_CLIENTE,
                         "POL-EXC-004" if plazo == 15 else "POL-CB-003", [tx_id]))
    if _events(logs, "SLA_BREACH"):
        f.append(Finding("sla_incumplido", "sla", "media",
                         "Ya hay SLA_BREACH registrado: corresponde compensar USD 15 en cuenta virtual.",
                         INFO, "POL-SLA-004", [tx_id]))

    # --- Reincidencia / comercio ---------------------------------------------
    if customer.get("cbs_6m", 0) > 3:
        f.append(Finding("cliente_reincidente", "riesgo", "alta",
                         f"El cliente tiene {customer['cbs_6m']} CBs en los últimos 6 meses (> 3): alto riesgo, "
                         "requiere aprobación del jefe de área.", ESCALAR, "POL-CB-005",
                         customer.get("casos_ids", [])[:6]))
    if merchant.get("tasa_cb", 0) > merchant.get("tasa_cb_cartera", 1) * 1.5:
        f.append(Finding("comercio_tasa_cb_alta", "riesgo", "media",
                         f"{txn['comercio']} tiene tasa de CB {merchant['tasa_cb']:.0%} vs {merchant['tasa_cb_cartera']:.0%} "
                         "de la cartera: candidato a revisión (POL-CB-004).", INFO, "POL-CB-004", [txn["comercio"]]))
    if customer.get("casos_misma_txn"):
        f.append(Finding("txn_con_casos_previos", "calidad_dato", "media",
                         f"La transacción ya tuvo casos: {', '.join(customer['casos_misma_txn'])}. "
                         "Posible reclamo duplicado/reapertura.", ESCALAR, None, customer["casos_misma_txn"]))

    # --- Calidad de dato -------------------------------------------------------
    disp = txn.get("dispositivo")
    if (txn["canal"] == "App Móvil" and disp in DESKTOP) or (txn["canal"] == "POS" and disp in DESKTOP):
        f.append(Finding("canal_dispositivo_inconsistente", "calidad_dato", "baja",
                         f"Canal {txn['canal']} con dispositivo {disp}: combinación imposible; "
                         "revisar captura de device fingerprint (o señal de emulación).", INFO, None, [tx_id]))
    if _events(logs, "AUTH_DECLINED") and txn["estado"] != "Rechazada":
        f.append(Finding("auth_declinada_con_reclamo", "calidad_dato", "alta",
                         f"La red declinó la autorización (fondos insuficientes) pero la transacción figura "
                         f"'{txn['estado']}'. Confirmar si existió el débito antes de avanzar.", ESCALAR, None, [tx_id]))
    previos = [e for e in logs if e["ts"][:10] < str(txn["fecha"])[:10]]
    if previos:
        f.append(Finding("logs_anteriores_a_txn", "calidad_dato", "baja",
                         f"{len(previos)} evento(s) de log con timestamp anterior a la fecha de la transacción: "
                         "desfase de relojes o ingesta que pisa el timestamp original.", INFO, None,
                         [f"{tx_id}@{previos[0]['ts']}"]))
    if txn.get("notas") == "Alto riesgo detectado" and txn["estado"] == "Aprobada":
        f.append(Finding("alto_riesgo_aprobado", "error_operativo", "alta",
                         "La transacción tiene nota 'Alto riesgo detectado' y está Aprobada.",
                         INFO, "POL-FRD-001", [tx_id]))
    return f


def sla_target(case: dict, txn: dict, findings: list[Finding]) -> dict:
    vip = case.get("nivel_fidelidad") in {"Gold", "Platinum"}
    complejo = any(x.efecto == ESCALAR for x in findings)
    dias = 5 if vip else 20 if complejo else 10
    return {"dias_habiles_resolucion": dias, "primera_respuesta_horas": 48,
            "escalar_si_supera_dias": 15,
            "plazo_respuesta_comercio": 15 if txn["comercio"] in INTERNATIONAL_MERCHANTS else 10,
            "politicas": ["POL-SLA-001", "POL-SLA-002", "POL-SLA-003"]
            + (["POL-EXC-002"] if vip else []) + (["POL-EXC-004"] if txn["comercio"] in INTERNATIONAL_MERCHANTS else [])}


def hard_constraints(findings: list[Finding]) -> dict:
    """Restricciones que el LLM NO puede contradecir (guardrail post-generación)."""
    efectos = {x.efecto for x in findings}
    if NO_ELEGIBLE in efectos:
        return {"forzar": "Rechazar CB (no elegible)", "por": [x.politica for x in findings if x.efecto == NO_ELEGIBLE]}
    if FAVOR_CLIENTE in efectos and ESCALAR not in efectos:
        return {"forzar": "A favor del cliente", "por": [x.politica or x.regla for x in findings if x.efecto == FAVOR_CLIENTE]}
    return {}


# ---------------------------------------------------------------------------
# Auditoría de los casos históricos (consistencia entre analistas y políticas)
# ---------------------------------------------------------------------------
OBS_COMPAT = {
    "envío con tracking": {"Producto no recibido", "Servicio no prestado", "Defecto de producto"},
    "no entrega": {"Producto no recibido", "Servicio no prestado"},
    "cargo doble": {"Cargo duplicado", "Monto incorrecto"},
    "Tarjeta clonada": {"Fraude con tarjeta robada", "No reconoce la compra", "Suscripción no autorizada"},
}
FAVORABLES = {"A favor del cliente", "Reembolso parcial"}


def audit_historical(rows: list[dict], logs_by_tx: dict[str, list[dict]]) -> list[dict]:
    """Detecta resoluciones que contradicen políticas, observaciones o los propios logs."""
    out = []
    txn_count: dict[str, int] = {}
    for r in rows:
        txn_count[r["id_transaccion"]] = txn_count.get(r["id_transaccion"], 0) + 1

    def add(r, tipo, politica, detalle, sev="alta"):
        out.append({"id_caso": r["id_caso"], "id_transaccion": r["id_transaccion"], "analista": r["analista"],
                    "tipo": tipo, "politica": politica, "detalle": detalle, "severidad": sev})

    for r in rows:
        obs, res, logs = r["observaciones"], r["resolucion"], logs_by_tx.get(r["id_transaccion"], [])
        if r["metodo_pago"] == "Cripto" and res in FAVORABLES:
            add(r, "violacion_politica", "POL-EXC-003", f"CB sobre pago en cripto resuelto '{res}'.")
        elif r["metodo_pago"] == "Cripto" and res == "En escalación":
            add(r, "violacion_politica", "POL-EXC-003", "CB sobre cripto escalado: debió rechazarse de entrada.", "media")
        if r["dias_desde_txn"] is not None and r["dias_desde_txn"] > 120 and res != "A favor del comercio":
            add(r, "violacion_politica", "POL-CB-001",
                f"Abierto a {r['dias_desde_txn']} días de la transacción y no se rechazó ('{res}').")
        if r["dias_desde_txn"] is not None and r["dias_desde_txn"] < 0:
            add(r, "calidad_dato", None,
                f"Caso abierto {abs(r['dias_desde_txn'])} días ANTES de la transacción.", "media")
        if "no respondió" in obs and res != "A favor del cliente":
            add(r, "violacion_politica", "POL-CB-003", f"Comercio sin respuesta en SLA pero se resolvió '{res}'.")
        if any(e["evento"] == "MERCHANT_NO_RESPONSE" for e in logs) and res == "A favor del comercio":
            add(r, "contradiccion_logs", "POL-CB-003",
                "Los logs registran MERCHANT_NO_RESPONSE y el caso se resolvió a favor del comercio.")
        if "Documentación incompleta" in obs and res in FAVORABLES:
            add(r, "violacion_politica", "POL-CB-002", f"Documentación incompleta y aun así '{res}'.")
        if "vencida" in obs and res in FAVORABLES:
            add(r, "contradiccion_interna", None, f"La observación dice que se rechaza el CB pero la resolución es '{res}'.")
        if "desistió" in obs and res in FAVORABLES | {"En escalación"}:
            add(r, "contradiccion_interna", None, f"Cliente desistió pero la resolución es '{res}'.", "media")
        if "Reembolso del 50%" in obs and res != "Reembolso parcial":
            add(r, "contradiccion_interna", None, f"Observación indica reembolso 50% y la resolución es '{res}'.", "media")
        if "cargo doble" in obs and res == "A favor del comercio":
            add(r, "contradiccion_interna", None, "Error de sistema propio (cargo doble) resuelto a favor del comercio.")
        for key, motivos in OBS_COMPAT.items():
            if key in obs and r["motivo"] not in motivos:
                add(r, "observacion_incoherente", None,
                    f"Motivo '{r['motivo']}' con observación '{obs}'.", "baja")
        if r["dias_habiles_resolucion"] > 20:
            add(r, "sla", "POL-SLA-002",
                f"{r['dias_habiles_resolucion']} días hábiles de resolución (objetivo máx. 20). Compensación USD 15.", "media")
        if txn_count[r["id_transaccion"]] > 1:
            add(r, "duplicado", None,
                f"{r['id_transaccion']} tiene {txn_count[r['id_transaccion']]} casos abiertos.", "baja")
    return out
