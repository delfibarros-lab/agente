"""Corre todo el pipeline de punta a punta y genera el reporte.

    python -m src.main            # ETL → RAG → agente (10 casos) → feedback demo → métricas → HTML
"""
from __future__ import annotations

import json
from collections import Counter

from . import agent, config, feedback, metrics, rag, report
from .etl import connect, load


def main() -> None:
    print("1/6 Ingesta Excel → SQLite + políticas .md")
    print("    ", load())
    for f in ("trazas.jsonl", "cache_semantico.json", "errores_ingesta.json"):
        (config.OUTPUT / f).unlink(missing_ok=True)
    with connect() as con:
        con.executescript("DELETE FROM analisis_agente; DELETE FROM feedback_analista; DELETE FROM trazas;")

    print("2/6 Indexado RAG")
    idx = rag.reindex()
    print("    ", Counter(c.fuente for c in idx.chunks))

    print("3/6 Agente sobre casos nuevos")
    results = agent.run_batch()
    for r in results:
        rec = r["recomendacion"]
        print(f"     {r['caso']['id_caso']}  {rec['resolucion_sugerida']:<26} conf={rec['confianza']:.2f} "
              f"juez={r['juez']['score']:.1f} humano={'sí' if rec['requiere_humano'] else 'no'}")

    print("4/6 Feedback de analistas (simulado para demostrar el circuito) + re-indexado")
    by_case = {r["caso"]["id_caso"]: r for r in results}
    demo = [
        ("CB-1004", "aceptada", None, "Coincide: el score 4 debió bloquearse, absorbemos la pérdida."),
        ("CB-1009", "modificada", "A favor del cliente",
         "Cliente Platinum con mail de confirmación de baja previo al cobro: alcanza como evidencia (POL-EXC-002)."),
        ("CB-1001", "aceptada", None, ""),
    ]
    for cid, ver, res, com in demo:
        if cid in by_case:
            r = by_case[cid]
            feedback.register(r["id_analisis"], ver, res or r["recomendacion"]["resolucion_sugerida"],
                              com, analista="demo (simulado)")
    print("     chunks feedback en RAG:", sum(c.fuente == "feedback" for c in rag.get_index().chunks))

    print("5/6 Métricas SQL + auditoría histórica + golden set")
    m = metrics.run_all()
    audit = metrics.historical_audit()
    ev = feedback.evaluate(results)
    print(f"     auditoría: {audit['casos_con_contradiccion']}/{audit['total_casos']} casos con contradicción · "
          f"golden set accuracy={ev['accuracy']:.0%} duras={ev['cumplimiento_restricciones_duras']:.0%} "
          f"promovible={ev['promovible']}")
    (config.OUTPUT / "auditoria_historica.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2, default=str))
    (config.OUTPUT / "evaluacion_golden_set.json").write_text(json.dumps(ev, ensure_ascii=False, indent=2))

    print("6/6 Reporte HTML")
    cnt = Counter(c.fuente for c in rag.get_index().chunks)
    html = report.render(results, m, audit, ev,
                         {"total": sum(cnt.values()), "detalle": ", ".join(f"{v} {k}" for k, v in cnt.items())})
    out = config.OUTPUT / "reporte_contracargos.html"
    out.write_text(html, encoding="utf-8")
    print("     →", out)


if __name__ == "__main__":
    main()
