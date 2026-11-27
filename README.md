# CIRI · Agente Inteligente de Contracargos

Agente multi-agente con RAG híbrido, reglas de negocio, human-in-the-loop y observabilidad · Python + n8n

Un agente que toma un contracargo nuevo, lo investiga contra la base de datos, la documentación
interna y los casos históricos, detecta errores operativos propios, sugiere una resolución con el
razonamiento explicado y decide si puede pasar directo o necesita un analista. Todo queda trazado.

> **Lo que lo distingue:** además de resolver casos nuevos, el agente re-audita los 60 casos históricos
> con el mismo motor de reglas. Resultado: **el 40% (24/60) tiene una resolución que contradice una
> política, sus propios logs o la observación del analista.** Ese número explica buena parte de la
> inconsistencia entre analistas, ahora medida (ver [docs/hallazgos.md](docs/hallazgos.md)).

---

## Cómo correrlo

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m src.main          # ETL → RAG → agente sobre 10 casos → feedback → métricas → HTML
open output/reporte_contracargos.html
```

- **Sin API key** corre en modo `offline-heuristico`: mismo pipeline, mismas tools, RAG, reglas,
  guardrails, juez y HITL; el texto del razonamiento lo arma un generador determinístico. Lo dejé así a
  propósito para que cualquiera pueda reproducir la demo sin credenciales ni costo, y porque es el mismo
  camino que se usa como degradación controlada cuando la API falla.
- **Con `ANTHROPIC_API_KEY`** el mismo comando usa Claude: Haiku 5.5 (triage) → Opus 5.5 (investigador
  con tool calling) → Sonnet 5.5 (juez).
- Tests: `python -m pytest -q` (11 tests: reglas, RAG, guardrails, detector de alucinaciones, inyección, golden set).
- Un caso puntual: `python -m src.agent CB-1004`.
- Producción: importar los 5 JSON de [`n8n/`](n8n) y correr [`sql/01_schema.sql`](sql/01_schema.sql) + [`sql/03_soporte_n8n.sql`](sql/03_soporte_n8n.sql) en Postgres con pgvector.

## Entregables

| Pedido | Dónde |
|---|---|
| Flujo exportado de n8n | [`n8n/`](n8n) — 5 workflows: ingesta+RAG, agente, feedback, reportes/alertas, error handler |
| README con arquitectura | este archivo |
| Diagrama de la solución | [`docs/diagrama_arquitectura.svg`](docs/diagrama_arquitectura.svg) (también en la pestaña *Arquitectura* del HTML) |
| Prompts documentados | [`prompts/`](prompts) (versionados v1 → v2) + [`docs/prompts.md`](docs/prompts.md) |
| Explicación del RAG | [`docs/rag.md`](docs/rag.md) |
| Proceso de mejora continua | [`docs/mejora_continua.md`](docs/mejora_continua.md) |
| HTML con resultados | [`output/reporte_contracargos.html`](output/reporte_contracargos.html) |
| Queries SQL de métricas | [`sql/02_metricas.sql`](sql/02_metricas.sql) (14 queries, todas ejecutadas en el HTML) |
| Dataset | [`data/raw/`](data/raw) + políticas en Markdown en [`data/politicas/`](data/politicas) + 10 casos nuevos en [`data/casos_nuevos/`](data/casos_nuevos) |

## Arquitectura

![Arquitectura](docs/diagrama_arquitectura.svg)

```mermaid
flowchart LR
  subgraph Ingesta
    W[Webhook / API] --> V
    F[Formulario n8n] --> V
    X[Archivo xlsx/md] --> V[Validación + guardrail entrada]
  end
  V --> C{Caché semántico}
  C -- miss --> T[Agente Triage<br/>Haiku 5.5]
  T --> I[Agente Investigador<br/>Opus 5.5 + tools]
  I <--> DB[(Postgres<br/>txn · casos · logs)]
  I <--> R[(RAG híbrido<br/>pgvector + BM25)]
  I <--> M[Motor de reglas<br/>políticas como código]
  C -- hit --> G
  I --> G[Verificación de citas<br/>+ guardrails de salida]
  G --> J[Agente Juez<br/>Sonnet 5.5]
  J --> H{Router HITL}
  H -- auto --> O[Respuesta + HTML]
  H -- humano --> S[Slack: fraude / senior / analista]
  S --> FB[Feedback analista] --> R
  FB --> GS[Golden set → gate de prompts]
```

### Flujo de un caso

1. **Ingesta** (webhook, formulario o batch). Se valida esquema, catálogo de motivos y que la
   transacción exista; se enmascara PII y se marca cualquier intento de prompt injection en la
   descripción del cliente (que después se le pasa al LLM delimitada como *dato*, no como instrucción).
2. **Motor de reglas.** Antes de cualquier LLM, las 17 políticas corren como código. Lo que la política
   define de forma tajante (cripto no es elegible, más de 120 días se rechaza, comercio que no respondió
   pierde) se convierte en una **restricción dura** que el LLM no puede contradecir. También detecta
   errores operativos (score < 30 que se procesó, IVR > USD 500 autorizado), fallas técnicas en logs
   (cargo doble, webhook caído, alerta de fraude ignorada) y problemas de calidad de dato.
3. **Triage** (Haiku, barato): categoría, prioridad P1–P3 y ruta.
4. **Investigador** (Opus, tool calling): 7 tools — transacción, logs, historial de cliente, perfil de
   comercio, búsqueda de políticas (RAG), casos similares (RAG + SQL) y el motor de reglas. Devuelve un
   JSON con esquema estricto: resolución, confianza, razonamiento paso a paso con evidencia citada,
   políticas aplicadas, precedentes, errores operativos, mejoras, próximos pasos y borrador al cliente.
5. **Verificación.** Cada ID citado (POL-…, CB-…, TXN-…) se contrasta contra lo que efectivamente
   devolvieron las tools: lo que no aparece cuenta como alucinación. Se aplican las restricciones duras y
   se limpia PII de la respuesta al cliente.
6. **Juez** (Sonnet, modelo distinto al generador): 5 dimensiones de 1 a 5.
7. **HITL.** Va a humano si confianza < 0.75, monto > USD 3.000, juez < 3.5, alguna cita no
   verificable, alertas de entrada, el agente pide escalar, o la API falló (modo degradado).
8. **Persistencia y traza:** `analisis_agente`, `trazas` (1 caso = 1 trace; cada tool/LLM = 1 span con
   tokens, costo y latencia) y Langfuse en n8n.

### Cómo cubre los 7 ejes

| Eje | Implementación |
|---|---|
| 1. Ingesta | Webhook con header auth, Form Trigger, batch de archivo; validación y normalización únicas para los tres ([n8n 02](n8n/02_agente_contracargos.json), [`agent.validate`](src/agent.py)) |
| 2. RAG | Chunking por unidad semántica, embeddings multilingües, búsqueda híbrida vector + BM25 con RRF, pre-filtro por fuente, casos similares = semántica + atributos SQL, re-indexado incremental por hash ([docs/rag.md](docs/rag.md)) |
| 3. Agente | Multi-agente (triage / investigador / juez), tool calling estricto, memoria por caso (Postgres Chat Memory), prompts versionados con salida estructurada ([docs/prompts.md](docs/prompts.md)) |
| 4. Automatización | Clasificación y derivación por ruta a Slack, reporte diario, alertas por umbral, retries por nodo, rama de error en cada tool, error workflow con backoff y DLQ ([n8n 04](n8n/04_reportes_alertas.json), [n8n 05](n8n/05_error_handler.json)) |
| 5. Fallas | Controles que no actuaron, cadenas de falla en logs → causa raíz, comercios problemáticos, auditoría de casos históricos vs. política, calidad de datos ([docs/hallazgos.md](docs/hallazgos.md)) |
| 6. Auto-mejora | Feedback HITL → chunks de aprendizaje en el RAG; correcciones críticas → golden set; gate de promoción de prompts; detector de alucinaciones ([docs/mejora_continua.md](docs/mejora_continua.md)) |
| 7. Observabilidad | Traces/spans con tokens, costo, latencia y errores; calidad (juez, confianza, alucinaciones) por versión; export a Langfuse ([docs/observabilidad.md](docs/observabilidad.md)) |

Bonus cubiertos: multi-agente, human-in-the-loop, LLM-as-a-Judge, Langfuse, caché semántico, guardrails
de entrada y salida, trazabilidad completa (cada afirmación lleva el ID que la respalda).

## Decisiones de diseño (y por qué)

- **Reglas determinísticas + LLM, no solo LLM.** Una política como "cripto no admite contracargo bajo
  ninguna circunstancia" no tiene nada que razonar; dejarla a criterio del modelo solo agrega riesgo.
  El LLM aporta valor en lo ambiguo (fraude con señales mixtas, precedentes contradictorios, redactar).
  Además las reglas son auditables y testeables, que en Riesgo pesa.
- **Chunking por unidad, no por tokens.** Las políticas y los casos son cortos; partirlos por tamaño
  rompe exactamente la unidad que el LLM tiene que citar. 1 política = 1 chunk con su ID.
- **Casos similares híbridos.** La similitud semántica sola trae casos que "suenan" parecido pero son de
  otro comercio o método de pago. Combino 50% semántica + 50% coincidencia de atributos (motivo,
  comercio, método, canal, banda de score, monto ±30%) y muestro en qué coincide cada precedente.
- **Precedentes ≠ verdad.** El dataset tiene resoluciones contradictorias; si el agente imitara la
  mayoría replicaría el problema. El prompt lo explicita y el razonamiento marca cuando los precedentes
  divergen (y baja la confianza).
- **Tres modelos.** Haiku clasifica por centavos; Opus investiga; Sonnet juzga (un modelo distinto al
  que generó reduce el sesgo de auto-preferencia). Con fallback server-side ante refusals.
- **Degradación controlada.** Si la API falla, el caso no se pierde: se analiza con reglas + heurística y
  va a humano marcado como degradado.
- **Caché por reclamo, no por perfil.** Lo primero que probé fue cachear por "perfil" de caso (motivo +
  comercio + método); el detector de alucinaciones lo frenó porque el análisis cita IDs de la
  transacción original. Ahora el caché solo reutiliza cuando vuelve a entrar el mismo reclamo.

## Resultados de la corrida

10 casos nuevos diseñados para cubrir cada regla (cripto, fuera de plazo, comercio sin respuesta, cargo
doble, webhook caído, fraude con score bajo, IVR + anomalía geográfica, reincidencia, VIP, autorización
declinada):

| Caso | Sugerencia | Por qué |
|---|---|---|
| CB-1001 | Rechazar (no elegible) | Pago en cripto (POL-EXC-003). Además: score 5 e IVR > 500 procesados → error operativo |
| CB-1002 | A favor del cliente | Booking no respondió en plazo (internacional, 15 días hábiles) |
| CB-1003 | Escalar | Cargo doble del gateway, pero la TXN ya tiene 2 casos → posible reapertura |
| CB-1004 | A favor del cliente | Score 4 y se procesó igual: la falla es nuestra, no se debita al comercio |
| CB-1005 | Escalar | Webhook al comercio falló: no se puede computar su plazo de respuesta |
| CB-1006 | Rechazar (no elegible) | Reclamo a 166 días (POL-CB-001) |
| CB-1007 | Escalar | IVR por USD 4.169 + anomalía geográfica → equipo de fraude |
| CB-1008 | Solicitar documentación | Falta comunicación con el comercio (POL-CB-002) |
| CB-1009 | Escalar | Platinum sin documentación; precedentes sin resolución |
| CB-1010 | Escalar | La red declinó la autorización y la TXN figura en disputa |

- 0 citas no verificables · 100% de restricciones duras respetadas · 21 errores operativos detectados.
- El golden set da 100% en modo offline, pero ojo: lo armé yo con criterio de política y las reglas
  del modo offline son las mismas, así que **ese 100% no prueba nada sobre el LLM**. Su valor es como
  test de regresión y como gate cuando se corre con Claude o se cambia un prompt.

## Estructura

```
├── data/            raw/ (xlsx) · politicas/ (.md generados) · casos_nuevos/ (input de demo)
├── docs/            rag.md · prompts.md · mejora_continua.md · observabilidad.md · hallazgos.md · diagrama
├── n8n/             5 workflows exportados
├── prompts/         v1/ v2/ + CHANGELOG
├── sql/             01_schema (Postgres+pgvector) · 02_metricas · 03_soporte_n8n
├── src/             etl · rag · rules · tools · agent · observability · feedback · metrics · report · main
├── tests/           test_pipeline.py · golden_set.json
└── output/          reporte_contracargos.html · casos/*.json · trazas.jsonl · auditoría · evaluación
```

## Limitaciones y qué haría con más tiempo

- **Embeddings locales.** En la demo uso LSA (TF-IDF + SVD) para no depender de API keys; en prod va
  Cohere multilingual sobre pgvector (ya está en n8n). Con datos reales sumaría un reranker.
- **El dataset es una muestra de 100 transacciones**, así que umbrales como el 1%/2% de POL-CB-004 se
  superan en todos los comercios; lo útil ahí es el ranking, no el estado.
- **Fechas inconsistentes en el dataset** (casos abiertos antes de su transacción, logs de enero para
  transacciones de diciembre). Las reglas lo detectan y lo reportan como calidad de dato en vez de
  asumir; con datos reales es lo primero que arreglaría en origen.
- **No probé los JSON de n8n contra una instancia levantada.** Usé tipos y versiones de nodo actuales y
  validé la estructura (todas las conexiones apuntan a nodos existentes), pero al importar seguramente
  haya que reasignar credenciales y ajustar algún parámetro de versión.
- Próximos pasos: correr el golden set con Claude y calibrar umbrales de HITL con datos de aceptación
  reales; A/B de prompts sobre tráfico en sombra; dashboard en Langfuse/Metabase en lugar del HTML estático.
