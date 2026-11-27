# Observabilidad

## Modelo de trazas

Cada caso es un **trace**; cada paso es un **span** hijo:

```
caso:CB-1004 (trace 7f3a…)                      latencia total, costo total
├── agente:triage           claude-haiku-5-5    tokens in/out, costo, ms
├── agente:investigador#0   claude-opus-5-5     …
├── tool:get_transaction                         ms, ok/error
├── tool:get_event_logs
├── tool:run_policy_checks
├── tool:search_policies
├── tool:find_similar_cases
├── agente:investigador#1   claude-opus-5-5
├── verificacion+guardrails
└── agente:juez             claude-sonnet-5-5
```

Campos: `trace_id, span_id, parent_id, nombre, modelo, input_tokens, output_tokens, costo_usd,
latencia_ms, estado, error, started_at`. Es el mismo modelo de datos de Langfuse y OpenTelemetry, así
que exportar es mapear campos. Implementación: [`src/observability.py`](../src/observability.py);
en n8n el nodo *Langfuse · traza* manda el trace y el score del juez a `/api/public/ingestion`.

El costo se calcula con la tabla de precios de [`src/config.py`](../src/config.py) por modelo.

## Qué se mide

| Dimensión | Métrica | Dónde |
|---|---|---|
| **Errores** | tasa de spans con error, por tool / modelo; fallos de API → modo degradado | `agente_observabilidad`, workflow 05 |
| **Costo** | USD por caso, por agente, por día | `trazas.costo_usd`, alerta diaria (n8n 04) |
| **Tiempos** | latencia end-to-end y por span; p95 en Postgres | `agente_observabilidad`, `Salud del agente 24h` |
| **Calidad** | score del juez, confianza media, citas no verificables, % HITL, % aceptación del analista | `agente_resumen`, `feedback_por_version` |
| **Negocio** | SLA, casos por ruta, USD en disputa, comercios en alerta | `02_metricas.sql` |

## Alertas (n8n 04 y 05)

- Tasa de error del agente > 5% en 24h.
- Cualquier cita no verificable.
- Picos de `WEBHOOK_FAILED` / `MERCHANT_NO_RESPONSE` (≥ 5 en 24h).
- Comercios sobre el umbral de POL-CB-004.
- Casos que llegan al día 8 hábil sin decisión.
- Errores de workflow: clasificados (rate limit, timeout, refusal, base de datos, salida inválida);
  los reintentables esperan backoff y se reintentan, el resto va a una DLQ y a on-call.

## Manejo de errores en el flujo

| Punto | Estrategia |
|---|---|
| Entrada inválida | 422 con la lista de errores, no llega al LLM |
| Base de datos | retry 3× con espera; si sigue fallando, 503 al cliente de la API |
| Tools | el error vuelve al modelo como `tool_result` con `is_error`, para que pueda reintentar o seguir |
| LLM (rate limit / 5xx) | retries del SDK/n8n; si persiste → modo degradado (reglas + heurística) y a humano |
| Refusal del modelo | fallback server-side a otro modelo; si igual falla → degradado |
| Agente que no converge | tope de 8 iteraciones → degradado |
| Juez caído | se usa la evaluación determinística y el caso va a humano |
| Cualquier fallo de workflow | error workflow 05: clasifica, reintenta o DLQ + Slack |

Principio: **un caso nunca se pierde y nunca sale una sugerencia sin pasar por los controles**. Si algo
falla, el resultado es peor pero seguro (más casos a humano), nunca silencioso.
