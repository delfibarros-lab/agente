"""RAG híbrido: conocimiento no estructurado (políticas, casos, logs) + base relacional.

Decisiones (detalle en docs/rag.md):
- Chunking por unidad semántica, no por cantidad de tokens: 1 política = 1 chunk,
  1 caso histórico = 1 chunk, 1 timeline de logs por transacción = 1 chunk.
  Los documentos son cortos; partirlos por tamaño rompería la unidad que el LLM tiene que citar.
- Cada chunk lleva `ref_id` (POL-CB-003, CB-0012, TXN-00031) => el LLM cita IDs y después
  verificamos que existan (detección de alucinaciones).
- Búsqueda híbrida: vector denso + BM25 fusionados con Reciprocal Rank Fusion, con
  pre-filtro por fuente. Para casos similares se suma similitud estructurada (SQL).
- Embeddings: en prod Cohere embed-multilingual-v3 sobre pgvector (ver n8n/01). Localmente
  uso LSA (TF-IDF + SVD) para que la demo corra sin API keys ni red: mismo contrato
  (texto -> vector denso normalizado), distinto proveedor.
"""
from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import Normalizer

from .etl import connect

STOP = set("""de la el en y a los las del se por con un una para al lo que es su o no
fue sin como mas más ya le cb caso txn usd""".split())


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", _norm(text)) if t not in STOP and len(t) > 1]


def score_band(score: int) -> str:
    return "bajo" if score < 30 else "medio" if score < 60 else "alto"


@dataclass
class Chunk:
    chunk_id: str
    fuente: str          # politica | caso | timeline_logs | feedback
    ref_id: str
    contenido: str
    metadata: dict = field(default_factory=dict)

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.contenido.encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Construcción de chunks
# ---------------------------------------------------------------------------
def build_chunks() -> list[Chunk]:
    con = connect()
    chunks: list[Chunk] = []

    for p in con.execute("SELECT * FROM politicas WHERE vigente = 1"):
        chunks.append(Chunk(
            f"politica:{p['id']}", "politica", p["id"],
            f"[{p['id']}] {p['titulo']} (categoría {p['categoria']}). {p['descripcion']} "
            f"Referencia: {p['referencia']}.",
            {"categoria": p["categoria"], "titulo": p["titulo"]},
        ))

    q = """SELECT c.*, t.comercio, t.monto_usd, t.metodo_pago, t.canal, t.pais,
                  t.score_antifraude, t.dispositivo
           FROM casos_historicos c JOIN transacciones t ON t.id = c.id_transaccion"""
    for c in con.execute(q):
        band = score_band(c["score_antifraude"])
        chunks.append(Chunk(
            f"caso:{c['id_caso']}", "caso", c["id_caso"],
            f"Caso {c['id_caso']} sobre {c['id_transaccion']}. Motivo: {c['motivo']}. "
            f"Resolución: {c['resolucion']} en {c['tiempo_resolucion_dias']} días. "
            f"Observaciones del analista: {c['observaciones']} "
            f"Contexto: comercio {c['comercio']}, USD {c['monto_usd']:.2f}, {c['metodo_pago']}, "
            f"canal {c['canal']}, país {c['pais']}, score antifraude {band} ({c['score_antifraude']}).",
            {"motivo": c["motivo"], "resolucion": c["resolucion"], "comercio": c["comercio"],
             "metodo_pago": c["metodo_pago"], "canal": c["canal"], "score_band": band,
             "monto_usd": c["monto_usd"], "analista": c["analista"],
             "tiempo": c["tiempo_resolucion_dias"], "id_transaccion": c["id_transaccion"]},
        ))

    rows = con.execute("SELECT * FROM logs_eventos ORDER BY id_transaccion, ts").fetchall()
    by_tx: dict[str, list] = {}
    for r in rows:
        by_tx.setdefault(r["id_transaccion"], []).append(r)
    for tx, evs in by_tx.items():
        lines = [f"{e['ts']} {e['evento']} [{e['servicio']} {e['codigo']} {e['severity']}] {e['detalle']}"
                 for e in evs]
        chunks.append(Chunk(
            f"logs:{tx}", "timeline_logs", tx,
            f"Timeline de procesamiento de {tx}:\n" + "\n".join(lines),
            {"eventos": sorted({e["evento"] for e in evs}),
             "errores": sum(e["severity"] == "ERROR" for e in evs)},
        ))

    # Conocimiento generado por feedback humano (auto-mejora): se indexa igual que un caso.
    try:
        for f in con.execute("""SELECT f.*, a.id_caso, a.categoria FROM feedback_analista f
                                JOIN analisis_agente a USING (id_analisis)
                                WHERE f.veredicto IN ('modificada','rechazada')"""):
            chunks.append(Chunk(
                f"feedback:{f['id']}", "feedback", f["id_caso"],
                f"Corrección de analista sobre {f['id_caso']} ({f['categoria']}): la resolución "
                f"correcta fue '{f['resolucion_final']}'. Motivo: {f['comentario']}",
                {"veredicto": f["veredicto"]},
            ))
    except Exception:  # la tabla puede no existir en la primera corrida
        pass
    return chunks


# ---------------------------------------------------------------------------
# Índice
# ---------------------------------------------------------------------------
class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.4, b: float = 0.75):
        self.docs, self.k1, self.b = docs, k1, b
        self.avgdl = sum(map(len, docs)) / max(len(docs), 1)
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.tf = [Counter(d) for d in docs]

    def scores(self, query: list[str]) -> np.ndarray:
        out = np.zeros(len(self.docs))
        for i, tf in enumerate(self.tf):
            dl = len(self.docs[i])
            for t in query:
                if t in tf:
                    f = tf[t]
                    out[i] += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
        return out


class HybridIndex:
    def __init__(self, chunks: list[Chunk]):
        self.chunks = chunks
        texts = [_norm(c.contenido) for c in chunks]
        n_comp = min(96, len(chunks) - 1)
        self.embedder = make_pipeline(
            TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=1),
            TruncatedSVD(n_components=n_comp, random_state=42),
            Normalizer(copy=False),
        )
        self.vectors = self.embedder.fit_transform(texts)
        self.bm25 = BM25([_tokens(c.contenido) for c in chunks])

    def embed(self, text: str) -> np.ndarray:
        return self.embedder.transform([_norm(text)])[0]

    def search(self, query: str, fuente: str | None = None, k: int = 5,
               rrf_k: int = 60) -> list[tuple[Chunk, float]]:
        mask = np.array([fuente is None or c.fuente == fuente for c in self.chunks])
        if not mask.any():
            return []
        sem = self.vectors @ self.embed(query)
        lex = self.bm25.scores(_tokens(query))
        idx = np.where(mask)[0]
        sem_rank = {i: r for r, i in enumerate(idx[np.argsort(-sem[idx])])}
        lex_rank = {i: r for r, i in enumerate(idx[np.argsort(-lex[idx])])}
        fused = {i: 1 / (rrf_k + sem_rank[i]) + 1 / (rrf_k + lex_rank[i]) for i in idx}
        best = sorted(fused, key=fused.get, reverse=True)[:k]
        top = 2 / rrf_k
        return [(self.chunks[i], round(fused[i] / top, 3)) for i in best]


@lru_cache(maxsize=1)
def get_index() -> HybridIndex:
    return HybridIndex(build_chunks())


def reindex() -> HybridIndex:
    get_index.cache_clear()
    return get_index()


# ---------------------------------------------------------------------------
# Casos similares = semántica (RAG) + similitud estructurada (DB)
# ---------------------------------------------------------------------------
STRUCT_WEIGHTS = {"motivo": .35, "comercio": .20, "metodo_pago": .15, "canal": .10,
                  "score_band": .10, "monto": .10}


def similar_cases(txn: dict, motivo: str, descripcion: str = "", k: int = 3,
                  exclude_txn: str | None = None) -> list[dict]:
    index = get_index()
    query = (f"Motivo: {motivo}. {descripcion} Comercio {txn['comercio']}, {txn['metodo_pago']}, "
             f"canal {txn['canal']}, score {score_band(txn['score_antifraude'])}.")
    hits = index.search(query, fuente="caso", k=25)
    band = score_band(txn["score_antifraude"])
    out = []
    for chunk, sem_score in hits:
        m = chunk.metadata
        if exclude_txn and m["id_transaccion"] == exclude_txn:
            continue
        matches = []
        struct = 0.0
        for key in ("motivo", "comercio", "metodo_pago", "canal"):
            target = motivo if key == "motivo" else txn[key]
            if m[key] == target:
                struct += STRUCT_WEIGHTS[key]
                matches.append(key)
        if m["score_band"] == band:
            struct += STRUCT_WEIGHTS["score_band"]
            matches.append("score_band")
        if abs(m["monto_usd"] - txn["monto_usd"]) <= 0.3 * txn["monto_usd"]:
            struct += STRUCT_WEIGHTS["monto"]
            matches.append("monto±30%")
        score = round(0.5 * sem_score + 0.5 * struct, 3)
        out.append({"id_caso": chunk.ref_id, "score": score, "coincide_en": matches,
                    "motivo": m["motivo"], "resolucion": m["resolucion"], "comercio": m["comercio"],
                    "tiempo_dias": m["tiempo"], "analista": m["analista"],
                    "resumen": chunk.contenido})
    return sorted(out, key=lambda d: d["score"], reverse=True)[:k]


if __name__ == "__main__":
    idx = get_index()
    print(f"{len(idx.chunks)} chunks:", Counter(c.fuente for c in idx.chunks))
    for c, s in idx.search("comercio no respondió en plazo, se resuelve a favor del cliente", k=4):
        print(s, c.chunk_id)
