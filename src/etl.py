"""Ingesta: Excel -> SQLite (+ políticas a Markdown).

En producción este paso lo hace el workflow n8n `01_ingesta_indexacion_rag`
contra Postgres. Acá lo replico en Python para que la demo corra sin infra.

Uso:  python -m src.etl [ruta_xlsx]
"""
from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from .config import DB_PATH, INTERNATIONAL_MERCHANTS, POLICIES_DIR, RAW_XLSX

SHEETS = {
    "Transacciones": {
        "ID": "id", "Cliente": "cliente", "Comercio": "comercio", "Monto (USD)": "monto_usd",
        "Fecha": "fecha", "Método de Pago": "metodo_pago", "País": "pais", "Canal": "canal",
        "Dispositivo": "dispositivo", "Score Antifraude": "score_antifraude",
        "Estado": "estado", "Notas": "notas",
    },
    "Casos Históricos": {
        "ID Caso": "id_caso", "ID Transacción": "id_transaccion", "Motivo": "motivo",
        "Resolución": "resolucion", "Tiempo Resolución (días)": "tiempo_resolucion_dias",
        "Analista": "analista", "Observaciones": "observaciones",
        "Fecha Apertura": "fecha_apertura", "Fecha Cierre": "fecha_cierre",
    },
    "Políticas Internas": {
        "Categoría": "categoria", "Política": "politica", "Descripción": "descripcion",
        "Referencia": "referencia",
    },
    "Logs de Eventos": {
        "Timestamp": "ts", "ID Transacción": "id_transaccion", "Evento": "evento",
        "Servicio / Módulo": "servicio", "Código": "codigo", "Detalle": "detalle",
        "Severity": "severity",
    },
}

DDL = """
DROP TABLE IF EXISTS transacciones; DROP TABLE IF EXISTS casos_historicos;
DROP TABLE IF EXISTS politicas; DROP TABLE IF EXISTS logs_eventos;
CREATE TABLE transacciones (id TEXT PRIMARY KEY, cliente TEXT, comercio TEXT, monto_usd REAL,
  fecha TEXT, metodo_pago TEXT, pais TEXT, canal TEXT, dispositivo TEXT, score_antifraude INTEGER,
  estado TEXT, notas TEXT, comercio_internacional INTEGER);
CREATE TABLE casos_historicos (id_caso TEXT PRIMARY KEY, id_transaccion TEXT, motivo TEXT,
  resolucion TEXT, tiempo_resolucion_dias INTEGER, analista TEXT, observaciones TEXT,
  fecha_apertura TEXT, fecha_cierre TEXT, dias_desde_txn INTEGER, dias_habiles_resolucion INTEGER);
CREATE TABLE politicas (id TEXT PRIMARY KEY, categoria TEXT, titulo TEXT, descripcion TEXT,
  referencia TEXT, version INTEGER DEFAULT 1, vigente INTEGER DEFAULT 1);
CREATE TABLE logs_eventos (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, id_transaccion TEXT,
  evento TEXT, servicio TEXT, codigo INTEGER, detalle TEXT, severity TEXT);
CREATE TABLE IF NOT EXISTS analisis_agente (id_analisis TEXT PRIMARY KEY, id_caso TEXT,
  id_transaccion TEXT, categoria TEXT, prioridad TEXT, resolucion_sugerida TEXT, confianza REAL,
  requiere_humano INTEGER, motivo_derivacion TEXT, juez_score REAL, alucinaciones INTEGER,
  prompt_version TEXT, modelo TEXT, payload TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS feedback_analista (id INTEGER PRIMARY KEY AUTOINCREMENT,
  id_analisis TEXT, analista TEXT, veredicto TEXT, resolucion_final TEXT, comentario TEXT,
  etiquetas TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS trazas (trace_id TEXT, span_id TEXT PRIMARY KEY, parent_id TEXT,
  nombre TEXT, modelo TEXT, input_tokens INTEGER, output_tokens INTEGER, costo_usd REAL,
  latencia_ms INTEGER, estado TEXT, error TEXT, started_at TEXT);
"""


def _read(xlsx: Path, sheet: str) -> pd.DataFrame:
    # Las hojas traen un título decorativo en la fila 1; el header real está en la 2.
    df = pd.read_excel(xlsx, sheet_name=sheet, header=1)
    df = df.rename(columns=SHEETS[sheet])[list(SHEETS[sheet].values())]
    return df.dropna(how="all")


def load(xlsx: Path = RAW_XLSX, db: Path = DB_PATH) -> dict[str, int]:
    tx = _read(xlsx, "Transacciones")
    tx["fecha"] = pd.to_datetime(tx["fecha"]).dt.strftime("%Y-%m-%d")
    tx["notas"] = tx["notas"].where(tx["notas"].notna(), None)
    tx["comercio_internacional"] = tx["comercio"].isin(INTERNATIONAL_MERCHANTS).astype(int)

    cases = _read(xlsx, "Casos Históricos")
    for col in ("fecha_apertura", "fecha_cierre"):
        cases[col] = pd.to_datetime(cases[col])
    fecha_tx = cases["id_transaccion"].map(tx.set_index("id")["fecha"]).pipe(pd.to_datetime)
    cases["dias_desde_txn"] = (cases["fecha_apertura"] - fecha_tx).dt.days
    cases["dias_habiles_resolucion"] = np.busday_count(
        cases["fecha_apertura"].values.astype("datetime64[D]"),
        cases["fecha_cierre"].values.astype("datetime64[D]"),
    )
    for col in ("fecha_apertura", "fecha_cierre"):
        cases[col] = cases[col].dt.strftime("%Y-%m-%d")

    pol = _read(xlsx, "Políticas Internas")
    parts = pol["politica"].str.split(" — ", n=1, expand=True)
    pol = pd.DataFrame({
        "id": parts[0].str.strip(), "categoria": pol["categoria"], "titulo": parts[1].str.strip(),
        "descripcion": pol["descripcion"], "referencia": pol["referencia"],
    })

    logs = _read(xlsx, "Logs de Eventos")
    logs["ts"] = pd.to_datetime(logs["ts"]).dt.strftime("%Y-%m-%d %H:%M:%S")

    db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db) as con:
        con.executescript(DDL)
        tx.to_sql("transacciones", con, if_exists="append", index=False)
        cases.to_sql("casos_historicos", con, if_exists="append", index=False)
        pol.to_sql("politicas", con, if_exists="append", index=False)
        logs.to_sql("logs_eventos", con, if_exists="append", index=False)

    export_policies_md(pol)
    return {"transacciones": len(tx), "casos_historicos": len(cases),
            "politicas": len(pol), "logs_eventos": len(logs)}


def export_policies_md(pol: pd.DataFrame) -> None:
    """Las políticas viven como Markdown (una por archivo de categoría).

    Es el formato que mantendría el equipo de Riesgo en un repo/Confluence;
    el indexador del RAG parte de estos .md y no del Excel.
    """
    POLICIES_DIR.mkdir(parents=True, exist_ok=True)
    for cat, grp in pol.groupby("categoria", sort=False):
        slug = re.sub(r"[^a-z]", "", cat.lower().replace("ó", "o"))
        lines = [f"# Políticas — {cat.title()}", "",
                 "> Fuente: dataset de contracargos (Excel, datos ficticios). Documento indexado por el RAG "
                 "(1 chunk = 1 política, ver docs/rag.md).", ""]
        for _, r in grp.iterrows():
            lines += [f"## {r['id']} — {r['titulo']}", "", r["descripcion"], "",
                      f"*Referencia:* {r['referencia']}", ""]
        (POLICIES_DIR / f"{slug}.md").write_text("\n".join(lines), encoding="utf-8")


def connect(db: Path = DB_PATH) -> sqlite3.Connection:
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    return con


if __name__ == "__main__":
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else RAW_XLSX
    print(load(src))
