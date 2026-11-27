-- =============================================================================
-- CIRI · Agente de Contracargos — Esquema productivo (PostgreSQL 15 + pgvector)
-- Pensado para Supabase / RDS. La demo local usa SQLite con las mismas tablas
-- y columnas (ver src/etl.py), así las queries de 02_metricas.sql corren igual.
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;   -- búsqueda léxica (parte "keyword" del híbrido)

-- -----------------------------------------------------------------------------
-- 1. Datos operativos (fuente de verdad estructurada)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS transacciones (
    id               TEXT PRIMARY KEY,           -- TXN-00001
    cliente          TEXT NOT NULL,
    comercio         TEXT NOT NULL,
    monto_usd        NUMERIC(12,2) NOT NULL,
    fecha            DATE NOT NULL,
    metodo_pago      TEXT NOT NULL,
    pais             CHAR(3) NOT NULL,
    canal            TEXT NOT NULL,
    dispositivo      TEXT,
    score_antifraude SMALLINT CHECK (score_antifraude BETWEEN 0 AND 100),
    estado           TEXT NOT NULL,
    notas            TEXT,
    comercio_internacional BOOLEAN DEFAULT FALSE,
    ingested_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_txn_cliente  ON transacciones (cliente, fecha);
CREATE INDEX IF NOT EXISTS ix_txn_comercio ON transacciones (comercio, fecha);

CREATE TABLE IF NOT EXISTS casos_historicos (
    id_caso                TEXT PRIMARY KEY,     -- CB-0001
    id_transaccion         TEXT NOT NULL REFERENCES transacciones(id),
    motivo                 TEXT NOT NULL,
    resolucion             TEXT NOT NULL,
    tiempo_resolucion_dias INT,
    analista               TEXT,
    observaciones          TEXT,
    fecha_apertura         DATE,
    fecha_cierre           DATE,
    -- derivadas en la ingesta (para que las métricas no dependan del dialecto SQL)
    dias_desde_txn         INT,                  -- apertura - fecha de la transacción
    dias_habiles_resolucion INT,                 -- días hábiles apertura -> cierre
    ingested_at            TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_casos_txn ON casos_historicos (id_transaccion);

CREATE TABLE IF NOT EXISTS politicas (
    id          TEXT PRIMARY KEY,                -- POL-CB-003
    categoria   TEXT NOT NULL,                   -- FRAUDE | CHARGEBACK | SLA | EXCEPCIÓN
    titulo      TEXT NOT NULL,
    descripcion TEXT NOT NULL,
    referencia  TEXT,
    version     INT DEFAULT 1,
    vigente     BOOLEAN DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS logs_eventos (
    id              BIGSERIAL PRIMARY KEY,
    ts              TIMESTAMPTZ NOT NULL,
    id_transaccion  TEXT,
    evento          TEXT NOT NULL,
    servicio        TEXT,
    codigo          INT,
    detalle         TEXT,
    severity        TEXT CHECK (severity IN ('INFO','WARN','ERROR'))
);
CREATE INDEX IF NOT EXISTS ix_logs_txn ON logs_eventos (id_transaccion, ts);

-- -----------------------------------------------------------------------------
-- 2. Conocimiento vectorizado (RAG)
--    Una sola tabla con metadata tipada: permite filtrar por fuente antes del
--    ranking semántico (pre-filtering) y combinar con búsqueda léxica.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rag_chunks (
    chunk_id     TEXT PRIMARY KEY,               -- politica:POL-CB-003 | caso:CB-0012 | logs:TXN-00031
    fuente       TEXT NOT NULL,                  -- politica | caso | timeline_logs | feedback
    ref_id       TEXT NOT NULL,                  -- id de negocio citable por el LLM
    contenido    TEXT NOT NULL,
    metadata     JSONB NOT NULL DEFAULT '{}',
    embedding    vector(1024),                   -- Cohere embed-multilingual-v3.0
    content_hash TEXT NOT NULL,                  -- re-indexado incremental
    indexed_at   TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_rag_emb  ON rag_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS ix_rag_trgm ON rag_chunks USING gin (contenido gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_rag_meta ON rag_chunks USING gin (metadata);

-- Búsqueda híbrida (Reciprocal Rank Fusion entre vector y trigramas)
CREATE OR REPLACE FUNCTION buscar_contexto(
    q_embedding vector(1024), q_texto TEXT, p_fuente TEXT DEFAULT NULL, k INT DEFAULT 6
) RETURNS TABLE (chunk_id TEXT, ref_id TEXT, fuente TEXT, contenido TEXT, score FLOAT)
LANGUAGE sql STABLE AS $$
    WITH sem AS (
        SELECT c.chunk_id, row_number() OVER (ORDER BY c.embedding <=> q_embedding) AS r
        FROM rag_chunks c WHERE p_fuente IS NULL OR c.fuente = p_fuente
        ORDER BY c.embedding <=> q_embedding LIMIT 30
    ), lex AS (
        SELECT c.chunk_id, row_number() OVER (ORDER BY similarity(c.contenido, q_texto) DESC) AS r
        FROM rag_chunks c WHERE (p_fuente IS NULL OR c.fuente = p_fuente) AND c.contenido % q_texto
        LIMIT 30
    ), fused AS (
        SELECT chunk_id, SUM(1.0 / (60 + r)) AS score
        FROM (SELECT * FROM sem UNION ALL SELECT * FROM lex) u GROUP BY chunk_id
    )
    SELECT c.chunk_id, c.ref_id, c.fuente, c.contenido, f.score
    FROM fused f JOIN rag_chunks c USING (chunk_id)
    ORDER BY f.score DESC LIMIT k;
$$;

-- Caché semántico: si vuelve a entrar el mismo reclamo (misma TXN + motivo + reglas, descripción
-- casi igual: reintentos de webhook, reclamo por dos canales) se reutiliza el análisis sin llamar al LLM.
CREATE TABLE IF NOT EXISTS cache_semantico (
    id            BIGSERIAL PRIMARY KEY,
    firma         TEXT NOT NULL,                 -- md5(id_transaccion|motivo|reglas)
    embedding     vector(1024),
    respuesta     JSONB NOT NULL,
    prompt_version TEXT NOT NULL,
    hits          INT DEFAULT 0,
    created_at    TIMESTAMPTZ DEFAULT now()
);

-- -----------------------------------------------------------------------------
-- 3. Salidas del agente, feedback humano y observabilidad
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS analisis_agente (
    id_analisis      TEXT PRIMARY KEY,
    id_caso          TEXT NOT NULL,
    id_transaccion   TEXT NOT NULL,
    categoria        TEXT,
    prioridad        TEXT,
    resolucion_sugerida TEXT,
    confianza        NUMERIC(3,2),
    requiere_humano  BOOLEAN,
    motivo_derivacion TEXT,
    juez_score       NUMERIC(3,2),
    alucinaciones    INT DEFAULT 0,
    prompt_version   TEXT,
    modelo           TEXT,
    payload          JSONB,                      -- respuesta completa (razonamiento, citas, errores)
    created_at       TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS feedback_analista (
    id               BIGSERIAL PRIMARY KEY,
    id_analisis      TEXT REFERENCES analisis_agente(id_analisis),
    analista         TEXT NOT NULL,
    veredicto        TEXT CHECK (veredicto IN ('aceptada','modificada','rechazada')),
    resolucion_final TEXT,
    comentario       TEXT,
    etiquetas        TEXT[],                     -- ej: {'cita_incorrecta','politica_mal_aplicada'}
    created_at       TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS prompt_versions (
    version      TEXT NOT NULL,
    rol          TEXT NOT NULL,                  -- triage | investigador | resolutor | juez
    contenido    TEXT NOT NULL,
    hash         TEXT NOT NULL,
    activo       BOOLEAN DEFAULT FALSE,
    eval_score   NUMERIC(4,3),                   -- resultado en el golden set antes de promover
    created_at   TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (version, rol)
);

CREATE TABLE IF NOT EXISTS trazas (
    trace_id     TEXT NOT NULL,
    span_id      TEXT PRIMARY KEY,
    parent_id    TEXT,
    nombre       TEXT NOT NULL,                  -- triage | tool:get_transaction | judge ...
    modelo       TEXT,
    input_tokens INT DEFAULT 0,
    output_tokens INT DEFAULT 0,
    costo_usd    NUMERIC(10,6) DEFAULT 0,
    latencia_ms  INT,
    estado       TEXT,                           -- ok | error
    error        TEXT,
    started_at   TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_trazas_trace ON trazas (trace_id);
