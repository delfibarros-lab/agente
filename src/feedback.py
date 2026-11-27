"""Auto-mejora: feedback del analista → conocimiento → RAG, y gate de prompts con golden set.

Circuito (ver docs/mejora_continua.md):
1. El analista acepta / modifica / rechaza la sugerencia (botones del HTML o webhook n8n 03).
2. Se guarda en `feedback_analista` con etiquetas de error.
3. Las correcciones (modificada/rechazada) se indexan como chunks `feedback` en el RAG:
   el próximo caso parecido ya ve el criterio correcto como precedente.
4. Las métricas de aceptación por versión de prompt deciden si una versión nueva se promueve.

Uso:
  python -m src.feedback registrar AN-CB-1009-xxxx modificada "A favor del cliente" "comentario" --analista "Nombre"
  python -m src.feedback evaluar            # corre el golden set y muestra el gate de promoción
"""
from __future__ import annotations

import argparse
import json

from . import rag
from .config import ROOT
from .etl import connect

GOLDEN = ROOT / "tests" / "golden_set.json"


def register(id_analisis: str, veredicto: str, resolucion_final: str, comentario: str,
             analista: str, etiquetas: list[str] | None = None) -> int:
    assert veredicto in {"aceptada", "modificada", "rechazada"}
    with connect() as con:
        if not con.execute("SELECT 1 FROM analisis_agente WHERE id_analisis = ?", (id_analisis,)).fetchone():
            raise LookupError(f"No existe el análisis {id_analisis}")
        cur = con.execute(
            "INSERT INTO feedback_analista (id_analisis, analista, veredicto, resolucion_final, comentario, etiquetas) "
            "VALUES (?,?,?,?,?,?)",
            (id_analisis, analista, veredicto, resolucion_final, comentario, json.dumps(etiquetas or [])))
        fid = cur.lastrowid
    if veredicto != "aceptada":
        rag.reindex()   # en prod: upsert incremental del chunk nuevo (content_hash), no re-index total
    return fid


def evaluate(results: list[dict]) -> dict:
    """Compara resultados del agente contra el golden set. Es el gate para promover un prompt."""
    golden = {g["id_caso"]: g for g in json.loads(GOLDEN.read_text(encoding="utf-8"))}
    rows, ok, hard_ok, hard_n, halluc = [], 0, 0, 0, 0
    for r in results:
        g = golden.get(r["caso"]["id_caso"])
        if not g:
            continue
        pred = r["recomendacion"]["resolucion_sugerida"]
        hit = pred in g["aceptables"]
        ok += hit
        if g.get("restriccion_dura"):
            hard_n += 1
            hard_ok += pred == g["aceptables"][0]
        halluc += len(r["verificacion"]["citas_no_verificables"])
        rows.append({"id_caso": g["id_caso"], "esperado": g["aceptables"], "predicho": pred, "ok": hit,
                     "nota": g.get("nota", "")})
    n = len(rows) or 1
    summary = {
        "casos": len(rows), "accuracy": round(ok / n, 3),
        "cumplimiento_restricciones_duras": round(hard_ok / hard_n, 3) if hard_n else None,
        "citas_no_verificables": halluc, "detalle": rows,
    }
    summary["promovible"] = (summary["cumplimiento_restricciones_duras"] in (None, 1.0)
                             and halluc == 0 and summary["accuracy"] >= 0.8)
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("registrar")
    r.add_argument("id_analisis"); r.add_argument("veredicto"); r.add_argument("resolucion_final")
    r.add_argument("comentario"); r.add_argument("--analista", required=True)
    sub.add_parser("evaluar")
    a = ap.parse_args()
    if a.cmd == "registrar":
        print("feedback id", register(a.id_analisis, a.veredicto, a.resolucion_final, a.comentario, a.analista))
    else:
        from .agent import run_batch
        print(json.dumps(evaluate(run_batch()), ensure_ascii=False, indent=2))
