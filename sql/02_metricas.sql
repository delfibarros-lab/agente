-- =============================================================================
-- CIRI · Métricas de contracargos y del agente
-- Cada bloque arranca con "-- name:" para que src/metrics.py lo ejecute y lo
-- muestre en el reporte HTML. Escritas en SQL estándar; donde SQLite y Postgres
-- difieren dejo la variante Postgres comentada.
-- =============================================================================

-- name: kpis_generales
-- Foto del proceso: volumen, monto expuesto, tiempos y cumplimiento de SLA.
SELECT
  (SELECT COUNT(*) FROM transacciones)                                                     AS transacciones,
  (SELECT COUNT(*) FROM casos_historicos)                                                  AS casos_historicos,
  (SELECT ROUND(SUM(monto_usd), 2) FROM transacciones
     WHERE estado IN ('Contracargo iniciado', 'En disputa'))                               AS monto_en_disputa_usd,
  (SELECT ROUND(AVG(tiempo_resolucion_dias), 1) FROM casos_historicos)                     AS dias_promedio_resolucion,
  (SELECT ROUND(100.0 * SUM(dias_habiles_resolucion <= 10) / COUNT(*), 1)
     FROM casos_historicos)                                                                AS pct_sla_estandar_10d,
  (SELECT ROUND(100.0 * SUM(dias_habiles_resolucion <= 20) / COUNT(*), 1)
     FROM casos_historicos)                                                                AS pct_sla_complejo_20d;

-- name: resolucion_por_motivo
-- ¿Qué motivos ganan los clientes y cuáles los comercios? Base para priorizar defensa.
SELECT motivo,
       COUNT(*)                                                             AS casos,
       SUM(resolucion = 'A favor del cliente')                              AS favor_cliente,
       SUM(resolucion = 'A favor del comercio')                             AS favor_comercio,
       SUM(resolucion = 'Reembolso parcial')                                AS parcial,
       SUM(resolucion IN ('En escalación', 'Caso cerrado sin resolución'))  AS sin_resolver,
       ROUND(AVG(tiempo_resolucion_dias), 1)                                AS dias_prom
FROM casos_historicos
GROUP BY motivo
ORDER BY casos DESC;

-- name: comercios_problematicos
-- POL-CB-004: tasa de CB por comercio y mes. >1% revisión, >2% suspensión preventiva.
-- (Con una muestra de 100 transacciones todos superan el umbral: lo relevante es el ranking.)
WITH cb_mes AS (
  SELECT t.comercio, substr(c.fecha_apertura, 1, 7) AS mes, COUNT(*) AS cbs   -- PG: to_char(c.fecha_apertura,'YYYY-MM')
  FROM casos_historicos c JOIN transacciones t ON t.id = c.id_transaccion
  GROUP BY 1, 2
), tx_mes AS (
  SELECT comercio, substr(fecha, 1, 7) AS mes, COUNT(*) AS txs FROM transacciones GROUP BY 1, 2
), por_comercio AS (
  SELECT t.comercio,
         COUNT(*)                                                              AS transacciones,
         SUM(t.estado IN ('Contracargo iniciado','En disputa'))                AS cb_abiertos,
         (SELECT COUNT(*) FROM casos_historicos c JOIN transacciones x ON x.id = c.id_transaccion
           WHERE x.comercio = t.comercio)                                      AS cb_historicos,
         ROUND(SUM(CASE WHEN t.estado IN ('Contracargo iniciado','En disputa') THEN t.monto_usd END), 2) AS usd_en_disputa,
         SUM(t.score_antifraude < 30)                                          AS txs_score_bajo,
         SUM(t.estado IN ('Contracargo iniciado','En disputa')
             OR EXISTS (SELECT 1 FROM casos_historicos c WHERE c.id_transaccion = t.id)) AS txs_con_cb
  FROM transacciones t GROUP BY t.comercio
)
SELECT p.comercio, p.transacciones, p.txs_con_cb, p.cb_abiertos, p.cb_historicos, p.usd_en_disputa, p.txs_score_bajo,
       ROUND(100.0 * p.txs_con_cb / p.transacciones, 1)                    AS tasa_cb_pct,
       (SELECT COUNT(*) FROM cb_mes m LEFT JOIN tx_mes x USING (comercio, mes)
         WHERE m.comercio = p.comercio AND m.cbs > 0.02 * COALESCE(x.txs, 0))  AS meses_sobre_2pct,
       CASE WHEN p.txs_con_cb * 1.0 / p.transacciones > 0.02 THEN 'SUSPENSIÓN PREVENTIVA'
            WHEN p.txs_con_cb * 1.0 / p.transacciones > 0.01 THEN 'EN REVISIÓN'
            ELSE 'OK' END                                                      AS estado_pol_cb_004
FROM por_comercio p
ORDER BY tasa_cb_pct DESC, usd_en_disputa DESC;

-- name: desempeno_analistas
-- Consistencia entre analistas: tiempos, SLA y sesgo de resolución vs. la media del equipo.
WITH base AS (
  SELECT analista, COUNT(*) AS casos,
         ROUND(AVG(tiempo_resolucion_dias), 1)                                     AS dias_prom,
         ROUND(100.0 * SUM(dias_habiles_resolucion <= 20) / COUNT(*), 0)          AS pct_en_sla,
         ROUND(100.0 * SUM(resolucion = 'A favor del cliente') / COUNT(*), 0)     AS pct_favor_cliente,
         ROUND(100.0 * SUM(resolucion = 'A favor del comercio') / COUNT(*), 0)    AS pct_favor_comercio,
         ROUND(100.0 * SUM(resolucion IN ('En escalación','Caso cerrado sin resolución')) / COUNT(*), 0) AS pct_sin_resolver
  FROM casos_historicos GROUP BY analista
)
SELECT b.*,
       ROUND(b.dias_prom - (SELECT AVG(tiempo_resolucion_dias) FROM casos_historicos), 1) AS desvio_dias_vs_equipo
FROM base b ORDER BY dias_prom DESC;

-- name: violaciones_politica_transacciones
-- Controles que no actuaron (errores operativos). Cada fila es una política incumplida.
SELECT 'POL-FRD-001 score < 30 no rechazado' AS control,
       COUNT(*) AS casos, ROUND(SUM(monto_usd), 2) AS usd_expuestos
FROM transacciones WHERE score_antifraude < 30 AND estado <> 'Rechazada'
UNION ALL
SELECT 'POL-FRD-003 IVR > USD 500 autorizado', COUNT(*), ROUND(SUM(monto_usd), 2)
FROM transacciones WHERE canal = 'IVR' AND monto_usd > 500 AND estado <> 'Rechazada'
UNION ALL
SELECT 'POL-EXC-003 CB sobre pago cripto', COUNT(*), ROUND(SUM(monto_usd), 2)
FROM transacciones WHERE metodo_pago = 'Cripto' AND estado IN ('Contracargo iniciado','En disputa')
UNION ALL
SELECT 'POL-FRD-001 "Alto riesgo detectado" y Aprobada', COUNT(*), ROUND(SUM(monto_usd), 2)
FROM transacciones WHERE notas = 'Alto riesgo detectado' AND estado = 'Aprobada'
UNION ALL
SELECT 'POL-CB-001 caso abierto > 120 días y no rechazado', COUNT(*), ROUND(SUM(t.monto_usd), 2)
FROM casos_historicos c JOIN transacciones t ON t.id = c.id_transaccion
WHERE c.dias_desde_txn > 120 AND c.resolucion <> 'A favor del comercio';

-- name: clientes_reincidentes
-- POL-CB-005: clientes con más de 3 CBs en una ventana de 6 meses.
SELECT t.cliente,
       COUNT(DISTINCT c.id_caso) AS cbs_totales,
       MAX(v.cbs_6m)             AS max_cbs_en_6m,
       GROUP_CONCAT(DISTINCT c.motivo) AS motivos
FROM casos_historicos c
JOIN transacciones t ON t.id = c.id_transaccion
JOIN (
  SELECT c1.id_caso, COUNT(*) AS cbs_6m
  FROM casos_historicos c1
  JOIN transacciones t1 ON t1.id = c1.id_transaccion
  JOIN casos_historicos c2 ON c2.fecha_apertura BETWEEN date(c1.fecha_apertura, '-6 months') AND c1.fecha_apertura
                           -- PG: c2.fecha_apertura BETWEEN c1.fecha_apertura - INTERVAL '6 months' AND c1.fecha_apertura
  JOIN transacciones t2 ON t2.id = c2.id_transaccion AND t2.cliente = t1.cliente
  GROUP BY c1.id_caso
) v ON v.id_caso = c.id_caso
GROUP BY t.cliente
HAVING COUNT(DISTINCT c.id_caso) >= 3
ORDER BY max_cbs_en_6m DESC, cbs_totales DESC;

-- name: fallas_tecnicas_por_servicio
-- Patrones de error en el procesamiento de pagos.
SELECT servicio, evento,
       COUNT(*)                         AS ocurrencias,
       COUNT(DISTINCT id_transaccion)   AS transacciones,
       GROUP_CONCAT(DISTINCT codigo)    AS codigos,
       MAX(severity)                    AS severidad
FROM logs_eventos
WHERE severity IN ('WARN', 'ERROR')
GROUP BY servicio, evento
ORDER BY ocurrencias DESC;

-- name: cadenas_de_falla
-- Transacciones donde una falla técnica precede al reclamo: causa raíz interna, no del comercio.
SELECT t.id, t.comercio, t.monto_usd, t.estado,
       GROUP_CONCAT(DISTINCT l.evento) AS eventos,
       CASE
         WHEN SUM(l.evento = 'DOUBLE_CHARGE_DETECT') > 0 THEN 'Cargo doble del gateway'
         WHEN SUM(l.evento = 'WEBHOOK_FAILED') > 0 AND SUM(l.evento = 'MERCHANT_NO_RESPONSE') > 0
              THEN 'Comercio "no respondió" pero el webhook había fallado'
         WHEN SUM(l.evento = 'WEBHOOK_FAILED') > 0 THEN 'Webhook al comercio fallido'
         WHEN SUM(l.evento = 'FRAUD_ALERT') > 0 AND SUM(l.evento = 'PAYMENT_COMPLETED') > 0 THEN 'Alerta de fraude ignorada'
         WHEN SUM(l.evento = 'TIMEOUT_RETRY') > 0 THEN 'Timeouts con la red'
       END AS causa_raiz_probable
FROM transacciones t JOIN logs_eventos l ON l.id_transaccion = t.id
GROUP BY t.id
HAVING causa_raiz_probable IS NOT NULL
ORDER BY t.monto_usd DESC;

-- name: inconsistencia_entre_analistas
-- Mismo motivo + misma observación => resoluciones distintas. Mide la falta de criterio común.
SELECT motivo, observaciones,
       COUNT(*)                           AS casos,
       COUNT(DISTINCT resolucion)         AS resoluciones_distintas,
       GROUP_CONCAT(DISTINCT resolucion)  AS resoluciones,
       GROUP_CONCAT(DISTINCT analista)    AS analistas
FROM casos_historicos
GROUP BY motivo, observaciones
HAVING COUNT(DISTINCT resolucion) > 1
ORDER BY resoluciones_distintas DESC, casos DESC;

-- name: exposicion_sla
-- POL-SLA-002/004: casos fuera de SLA y costo de compensación (USD 15 c/u).
SELECT CASE WHEN dias_habiles_resolucion <= 10 THEN '1. <= 10 días hábiles (estándar)'
            WHEN dias_habiles_resolucion <= 15 THEN '2. 11-15 (fuera de estándar)'
            WHEN dias_habiles_resolucion <= 20 THEN '3. 16-20 (debió escalarse, POL-SLA-003)'
            ELSE '4. > 20 (incumple incluso complejo)' END AS tramo,
       COUNT(*) AS casos,
       COUNT(*) * 15 AS compensacion_usd_si_aplica
FROM casos_historicos
GROUP BY tramo ORDER BY tramo;

-- name: calidad_de_datos
-- Problemas de integridad que contaminan cualquier análisis (y al RAG).
SELECT 'Casos abiertos antes de la transacción' AS chequeo, COUNT(*) AS filas FROM casos_historicos WHERE dias_desde_txn < 0
UNION ALL SELECT 'Logs con timestamp anterior a su transacción', COUNT(*)
  FROM logs_eventos l JOIN transacciones t ON t.id = l.id_transaccion WHERE substr(l.ts,1,10) < t.fecha
UNION ALL SELECT 'Transacciones en CB/disputa sin caso registrado', COUNT(*)
  FROM transacciones t WHERE estado IN ('Contracargo iniciado','En disputa')
  AND NOT EXISTS (SELECT 1 FROM casos_historicos c WHERE c.id_transaccion = t.id)
UNION ALL SELECT 'Canal App Móvil/POS con dispositivo desktop', COUNT(*)
  FROM transacciones WHERE canal IN ('App Móvil','POS') AND dispositivo IN ('Desktop/Linux','Chrome/Win','Firefox/Mac')
UNION ALL SELECT 'Transacciones con más de un caso', COUNT(*)
  FROM (SELECT id_transaccion FROM casos_historicos GROUP BY 1 HAVING COUNT(*) > 1)
UNION ALL SELECT 'FRAUD_ALERT "bajo umbral" con score >= 30', COUNT(*)
  FROM logs_eventos WHERE evento = 'FRAUD_ALERT'
  AND CAST(substr(detalle, instr(detalle,'(')+1, instr(detalle,')')-instr(detalle,'(')-1) AS INTEGER) >= 30;

-- name: agente_resumen
-- Cómo está funcionando el agente (por versión de prompt y modo).
SELECT prompt_version, modelo AS modo,
       COUNT(*)                                       AS analisis,
       ROUND(100.0 * SUM(requiere_humano = 0) / COUNT(*), 0) AS pct_auto_sugerido,
       ROUND(AVG(confianza), 2)                       AS confianza_prom,
       ROUND(AVG(juez_score), 2)                      AS juez_prom,
       SUM(alucinaciones)                             AS citas_no_verificables
FROM analisis_agente GROUP BY prompt_version, modelo;

-- name: agente_observabilidad
-- Latencia, costo y errores por tipo de span (tools, LLM, guardrails).
SELECT CASE WHEN nombre LIKE 'tool:%' THEN nombre
            WHEN nombre LIKE 'agente:investigador%' THEN 'agente:investigador'
            WHEN nombre LIKE 'caso:%' THEN 'caso (end-to-end)'
            ELSE nombre END                      AS span,
       COUNT(*)                                  AS llamadas,
       ROUND(AVG(latencia_ms), 1)                AS latencia_prom_ms,
       MAX(latencia_ms)                          AS latencia_max_ms,
       SUM(input_tokens + output_tokens)         AS tokens,
       ROUND(SUM(costo_usd), 4)                  AS costo_usd,
       SUM(estado = 'error')                     AS errores
FROM trazas GROUP BY 1 ORDER BY llamadas DESC;

-- name: feedback_por_version
-- Loop de mejora: aceptación de las sugerencias por los analistas.
SELECT a.prompt_version,
       COUNT(f.id)                                         AS feedbacks,
       ROUND(100.0 * SUM(f.veredicto = 'aceptada') / NULLIF(COUNT(f.id),0), 0)   AS pct_aceptada,
       ROUND(100.0 * SUM(f.veredicto = 'modificada') / NULLIF(COUNT(f.id),0), 0) AS pct_modificada,
       ROUND(100.0 * SUM(f.veredicto = 'rechazada') / NULLIF(COUNT(f.id),0), 0)  AS pct_rechazada
FROM analisis_agente a LEFT JOIN feedback_analista f USING (id_analisis)
GROUP BY a.prompt_version;
