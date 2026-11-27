-- =============================================================================
-- Objetos de soporte que usan los workflows n8n (Postgres). Correr después de 01_schema.sql.
-- =============================================================================

-- Perfil de comercio que consulta la tool get_merchant_profile del agente
CREATE OR REPLACE VIEW v_perfil_comercio AS
WITH m AS (
  SELECT t.comercio, COUNT(*) AS transacciones,
         COUNT(*) FILTER (WHERE t.estado IN ('Contracargo iniciado','En disputa')
                          OR EXISTS (SELECT 1 FROM casos_historicos c WHERE c.id_transaccion = t.id)) AS con_cb,
         SUM(t.monto_usd) AS volumen_usd
  FROM transacciones t GROUP BY t.comercio
)
SELECT m.*, ROUND(m.con_cb::numeric / m.transacciones, 3) AS tasa_cb,
       ROUND((SELECT SUM(con_cb)::numeric / SUM(transacciones) FROM m), 3) AS tasa_cb_cartera,
       (SELECT AVG((c.resolucion = 'A favor del comercio')::int) FROM casos_historicos c
          JOIN transacciones x ON x.id = c.id_transaccion WHERE x.comercio = m.comercio) AS win_rate_comercio,
       m.comercio IN ('Amazon','eBay','AliExpress','Netflix','Spotify','Steam','Airbnb','Booking','Uber','PayPal Store') AS internacional
FROM m;

-- POL-CB-004 mensual (lo usa el workflow 04 para alertar)
CREATE OR REPLACE VIEW v_comercios_problematicos AS
SELECT t.comercio, date_trunc('month', t.fecha)::date AS mes, COUNT(*) AS transacciones,
       COUNT(*) FILTER (WHERE t.estado IN ('Contracargo iniciado','En disputa')) AS cbs,
       ROUND(100.0 * COUNT(*) FILTER (WHERE t.estado IN ('Contracargo iniciado','En disputa')) / COUNT(*), 2) AS tasa_cb_pct
FROM transacciones t
WHERE t.fecha >= date_trunc('month', now()) - INTERVAL '1 month'
GROUP BY 1, 2;

-- Upsert genérico usado por la ingesta (una función, cuatro tablas)
CREATE OR REPLACE FUNCTION ciri_upsert(p_tabla TEXT, p_fila JSONB) RETURNS VOID LANGUAGE plpgsql AS $$
BEGIN
  IF p_tabla = 'transacciones' THEN
    INSERT INTO transacciones SELECT * FROM jsonb_populate_record(NULL::transacciones, p_fila)
    ON CONFLICT (id) DO UPDATE SET estado = EXCLUDED.estado, notas = EXCLUDED.notas, score_antifraude = EXCLUDED.score_antifraude;
  ELSIF p_tabla = 'casos_historicos' THEN
    INSERT INTO casos_historicos SELECT * FROM jsonb_populate_record(NULL::casos_historicos, p_fila)
    ON CONFLICT (id_caso) DO UPDATE SET resolucion = EXCLUDED.resolucion, observaciones = EXCLUDED.observaciones,
      fecha_cierre = EXCLUDED.fecha_cierre, tiempo_resolucion_dias = EXCLUDED.tiempo_resolucion_dias;
    UPDATE casos_historicos c SET
      dias_desde_txn = c.fecha_apertura - t.fecha,
      dias_habiles_resolucion = (SELECT COUNT(*) FROM generate_series(c.fecha_apertura, c.fecha_cierre - 1, '1 day') d
                                 WHERE extract(isodow FROM d) < 6)
    FROM transacciones t WHERE t.id = c.id_transaccion AND c.id_caso = p_fila->>'id_caso';
  ELSIF p_tabla = 'politicas' THEN
    INSERT INTO politicas (id, categoria, titulo, descripcion, referencia)
    VALUES (p_fila->>'id', p_fila->>'categoria', p_fila->>'titulo', p_fila->>'descripcion', p_fila->>'referencia')
    ON CONFLICT (id) DO UPDATE SET descripcion = EXCLUDED.descripcion, referencia = EXCLUDED.referencia,
      version = politicas.version + (politicas.descripcion <> EXCLUDED.descripcion)::int;
  ELSIF p_tabla = 'logs_eventos' THEN
    INSERT INTO logs_eventos (ts, id_transaccion, evento, servicio, codigo, detalle, severity)
    SELECT (p_fila->>'ts')::timestamptz, p_fila->>'id_transaccion', p_fila->>'evento', p_fila->>'servicio',
           (p_fila->>'codigo')::int, p_fila->>'detalle', p_fila->>'severity'
    WHERE NOT EXISTS (SELECT 1 FROM logs_eventos l WHERE l.ts = (p_fila->>'ts')::timestamptz
                      AND l.id_transaccion = p_fila->>'id_transaccion' AND l.evento = p_fila->>'evento');
  END IF;
END $$;

-- Golden set vivo: se alimenta de las correcciones críticas de analistas (workflow 03)
CREATE TABLE IF NOT EXISTS golden_set (
    id_caso             TEXT PRIMARY KEY,
    payload             JSONB NOT NULL,
    resolucion_esperada TEXT NOT NULL,
    restriccion_dura    BOOLEAN DEFAULT FALSE,
    origen              TEXT DEFAULT 'manual',   -- manual | feedback_analista
    created_at          TIMESTAMPTZ DEFAULT now()
);

-- Dead-letter queue: casos cuyo procesamiento falló y no son reintentables
CREATE TABLE IF NOT EXISTS dlq_casos (
    id           BIGSERIAL PRIMARY KEY,
    execution_id TEXT, workflow TEXT, nodo TEXT, tipo TEXT, mensaje TEXT,
    resuelto     BOOLEAN DEFAULT FALSE,
    creado       TIMESTAMPTZ DEFAULT now()
);

-- Nota: `rag_chunks_lc` (tabla del nodo PGVector de n8n/LangChain) y `agente_memoria`
-- (Postgres Chat Memory) los crea n8n automáticamente en la primera ejecución.
