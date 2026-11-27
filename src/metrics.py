"""Ejecuta sql/02_metricas.sql y la auditoría de casos históricos."""
from __future__ import annotations

import re
from collections import Counter

from . import rules
from .config import ROOT
from .etl import connect

SQL_FILE = ROOT / "sql" / "02_metricas.sql"


def load_queries() -> dict[str, str]:
    text = SQL_FILE.read_text(encoding="utf-8")
    blocks = re.split(r"^-- name:\s*", text, flags=re.M)[1:]
    out = {}
    for b in blocks:
        name, body = b.split("\n", 1)
        out[name.strip()] = body.strip().rstrip(";")
    return out


def run_all() -> dict[str, dict]:
    con = connect()
    res = {}
    for name, sql in load_queries().items():
        cur = con.execute(sql)
        cols = [d[0] for d in cur.description]
        res[name] = {"sql": sql, "columns": cols, "rows": [list(r) for r in cur.fetchall()]}
    return res


def historical_audit() -> dict:
    con = connect()
    rows = [dict(r) for r in con.execute(
        "SELECT c.*, t.metodo_pago FROM casos_historicos c JOIN transacciones t ON t.id = c.id_transaccion")]
    logs: dict[str, list] = {}
    for r in con.execute("SELECT * FROM logs_eventos"):
        logs.setdefault(r["id_transaccion"], []).append(dict(r))
    findings = rules.audit_historical(rows, logs)
    graves = {"violacion_politica", "contradiccion_logs", "contradiccion_interna"}
    casos_graves = {f["id_caso"] for f in findings if f["tipo"] in graves}
    por_analista = Counter(f["analista"] for f in findings if f["tipo"] in graves)
    casos_por_analista = Counter(r["analista"] for r in rows)
    return {
        "total_casos": len(rows),
        "hallazgos": findings,
        "por_tipo": Counter(f["tipo"] for f in findings),
        "por_politica": Counter(f["politica"] for f in findings if f["politica"]),
        "casos_con_contradiccion": len(casos_graves),
        "pct_casos_con_contradiccion": round(100 * len(casos_graves) / len(rows), 1),
        "analistas": {a: {"contradicciones": por_analista.get(a, 0), "casos": n,
                          "casos_afectados": len({f["id_caso"] for f in findings
                                                  if f["analista"] == a and f["tipo"] in graves})}
                      for a, n in casos_por_analista.items()},
    }


if __name__ == "__main__":
    for k, v in run_all().items():
        print(f"\n## {k}  ({len(v['rows'])} filas)")
        print(v["columns"])
        for r in v["rows"][:6]:
            print(r)
    a = historical_audit()
    print("\nAUDITORÍA:", a["casos_con_contradiccion"], "/", a["total_casos"], a["por_tipo"], a["por_politica"])
