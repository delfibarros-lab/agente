# RAG: diseño y decisiones

La idea central es unir RAG con base de datos. Lo interpreto así: el agente necesita dos tipos de
conocimiento y cada uno se consulta con la herramienta que le corresponde.

| Tipo | Ejemplos | Cómo se consulta |
|---|---|---|
| **Estructurado y exacto** | monto, score, estado, historial del cliente, tasa de CB del comercio | SQL (tools `get_transaction`, `get_customer_history`, `get_merchant_profile`) |
| **No estructurado / semántico** | texto de políticas, observaciones de analistas, timelines de logs | RAG (tools `search_policies`, `find_similar_cases`) |
| **Mixto** | "casos parecidos a este" | RAG + atributos SQL fusionados |

Preguntarle a un vector store "¿cuánto fue el monto?" es un error de diseño, y preguntarle a SQL
"¿qué política aplica a un cargo en cripto?" también. Por eso son tools separadas y el agente elige.

## 1. Fuentes e indexación

| Fuente | Unidad de chunk | Metadata | Por qué |
|---|---|---|---|
| Políticas (`data/politicas/*.md`) | 1 política | `categoria`, `titulo`, `ref_id=POL-…` | Son párrafos cortos y autocontenidos; el LLM tiene que citar la política entera |
| Casos históricos | 1 caso + contexto de su transacción | `motivo`, `resolucion`, `comercio`, `metodo_pago`, `canal`, `score_band`, `monto`, `analista` | El texto solo ("Comercio no respondió…") no alcanza para saber si un caso es comparable; el contexto de la TXN sí |
| Logs de eventos | 1 timeline por transacción | `eventos[]`, `errores` | Un evento aislado no dice nada; la secuencia sí (timeout → reintento → cargo doble) |
| Feedback de analistas | 1 corrección | `veredicto`, `ref_id` | Es el canal de auto-mejora (ver mejora_continua.md) |

**Chunking por unidad semántica, no por tokens.** Ningún documento supera los ~600 caracteres, así que
partir por tamaño solo rompería la unidad citable. En el workflow de n8n el splitter está configurado
con `chunkSize: 4000` justamente para que no corte. Si mañana entra un manual de 40 páginas, ahí sí
haría chunking por secciones (headers del Markdown) con overlap, manteniendo el `ref_id` de la sección.

**Re-indexado incremental.** Cada chunk lleva `content_hash` (sha256 del contenido). La ingesta diaria
compara contra lo indexado y solo embebe lo nuevo o modificado. Si una política cambia, su versión
sube en la tabla `politicas` y el chunk se reemplaza.

## 2. Embeddings

- **Producción:** Cohere `embed-multilingual-v3.0` (1024 dimensiones) en pgvector con índice HNSW
  coseno. Lo elegí por rendimiento en español y porque Anthropic no ofrece endpoint de embeddings.
- **Demo local:** LSA = TF-IDF de n-gramas de caracteres (3–5) + SVD a 96 dimensiones + normalización.
  Es un embedding denso de verdad (mismo contrato: texto → vector normalizado), corre sin red ni API
  key, y los n-gramas de caracteres manejan bien tildes, plurales y typos en español.

## 3. Búsqueda

**Híbrida con Reciprocal Rank Fusion.** Por cada query se calculan dos rankings:

1. Semántico (coseno sobre embeddings).
2. Léxico (BM25 local / trigramas `pg_trgm` en Postgres).

y se fusionan con RRF: `score = Σ 1/(60 + rank)`. RRF no necesita calibrar escalas entre los dos
sistemas y es robusto. La parte léxica importa porque los IDs y términos exactos ("IVR", "120 días",
"cripto") a veces se pierden en el espacio semántico. La función `buscar_contexto()` de
`sql/01_schema.sql` implementa lo mismo en Postgres.

**Pre-filtro por fuente.** `search_policies` solo busca en políticas, `find_similar_cases` solo en casos.
Evita que un timeline de logs "le gane" a la política correcta por compartir palabras.

Resultado sobre consultas de prueba (top-1):

| Consulta | Top-1 |
|---|---|
| "pago con criptomonedas no reversible" | POL-EXC-003 ✓ |
| "límite de monto por canal telefónico IVR" | POL-FRD-003 ✓ |
| "tarjeta robada denuncia bloqueo" | POL-FRD-004 ✓ |
| "comercio no respondió en plazo, a favor del cliente" | POL-CB-003 ✓ |

## 4. Casos similares: RAG + base de datos

```
score = 0.5 × similitud_semántica(RRF normalizado)
      + 0.5 × similitud_estructurada
similitud_estructurada = 0.35·motivo + 0.20·comercio + 0.15·método + 0.10·canal
                       + 0.10·banda_score + 0.10·monto±30%
```

Recupero 25 candidatos semánticos, re-rankeo con los atributos y devuelvo top-3 con **en qué coincide
cada uno** ("motivo, método_pago, canal, monto±30%"). El analista ve por qué un precedente es relevante
y el LLM también. Se excluyen casos de la misma transacción (serían trampa).

## 5. Contexto al LLM

- Cada resultado viaja con su `ref_id` y el prompt exige citar IDs en `evidencia`.
- Todo ID que pasa por una tool se registra; al final, cualquier ID citado que no esté en ese conjunto
  se cuenta como alucinación (`verify_citations`). Es barato, determinístico y atrapa el error más
  peligroso en este dominio: inventar una política.
- Los precedentes llegan con su resolución y una advertencia explícita en el prompt: el dataset tiene
  resoluciones inconsistentes, la política gana.
- Los IDs de cliente llegan enmascarados (`CLI-•••08`) desde las tools.

## 6. Qué mejoraría

- Reranker cross-encoder (Cohere Rerank) sobre los 25 candidatos.
- Evaluación del retrieval aparte de la del agente (recall@k sobre un set de pares consulta → política).
- Chunks de "lecciones" generados a partir de clusters de feedback, no solo correcciones individuales.
