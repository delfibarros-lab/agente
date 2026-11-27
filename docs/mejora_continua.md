# Proceso de mejora continua

La idea central: **cada vez que un analista corrige al agente, el sistema aprende sin que nadie toque
código**, y cada vez que alguien sí toca un prompt, hay un control que impide que empeore.

```
             ┌──────────────── online (cada caso) ────────────────┐
caso → agente → HITL → analista decide ──► feedback_analista
                                            │
                     aceptada ──────────────┤ (métrica de aceptación)
                     modificada/rechazada ──┼──► chunk "feedback" en el RAG  → próximo caso parecido lo ve
                     + etiqueta crítica ────┴──► golden_set                  → test de regresión
             └─────────────────────────────────────────────────────┘
             ┌──────────────── offline (semanal) ─────────────────┐
golden set + métricas por versión ──► gate ──► ¿promover prompt candidato?
             └─────────────────────────────────────────────────────┘
```

## 1. Captura de feedback

- En el HTML, cada caso tiene **Aceptar / Guardar con cambios / Rechazar**, resolución final y comentario.
  En producción esos botones hacen POST a `/ciri/feedback` (workflow [n8n 03](../n8n/03_feedback_mejora_continua.json)).
- El analista puede etiquetar el error: `cita_incorrecta`, `politica_mal_aplicada`,
  `precedente_irrelevante`, `falto_log`, `confianza_mal_calibrada`, `respuesta_cliente`.
  Las etiquetas dicen *qué* arreglar, no solo que algo estuvo mal.
- Se guarda en `feedback_analista` ligado al `id_analisis` (y por ende a la versión de prompt y modelo).

En la demo registro 3 feedbacks **simulados** para mostrar el circuito (CB-1009 modificado a "A favor
del cliente" porque el mail de baja de un cliente Platinum alcanza como evidencia). Ese chunk queda
indexado y aparece en el contador del header del reporte (`1 feedback`).

## 2. Actualización del RAG

Las correcciones (modificada / rechazada) se convierten en un chunk de fuente `feedback`:

> "Corrección de analista sobre CB-1009: la resolución correcta fue 'A favor del cliente'. Motivo: …"

Se indexa con el mismo pipeline que el resto. El próximo caso parecido lo recupera como precedente,
con más peso implícito que un caso histórico porque es explícitamente una corrección. En prod el upsert
es incremental (por `content_hash`); en la demo se re-indexa todo porque son 156 chunks.

Además, la ingesta diaria (n8n 01) re-indexa políticas que cambiaron: si Riesgo actualiza una política
en su Markdown, al día siguiente el agente ya la usa, y la versión queda registrada.

## 3. Detección de alucinaciones

Tres capas, de más barata a más cara:

1. **Verificación de citas (determinística).** Todo ID citado debe haber salido de una tool. Costo cero,
   corre en cada caso. Una cita no verificable manda el caso a humano y no se cachea.
2. **Restricciones duras.** Si la resolución contradice lo que la política fija, se corrige y se marca.
3. **LLM-as-a-Judge.** Groundedness y cumplimiento evaluados contra la evidencia que vio el agente.

El conteo de alucinaciones por versión de prompt es una métrica de primer nivel en
`agente_resumen` y en el gate de promoción.

## 4. Versionado y promoción de prompts

- Prompts en archivos versionados (`prompts/v1`, `prompts/v2`) + `CHANGELOG.md` con el porqué de cada cambio.
- En Postgres, `prompt_versions` guarda contenido, hash, si está activo y su score de evaluación.
- **Gate de promoción** (semanal en n8n 03, o `python -m src.feedback evaluar`):
  - 100% de restricciones duras respetadas en el golden set — no negociable;
  - 0 citas no verificables;
  - accuracy ≥ 80% contra resoluciones aceptables;
  - score del juez ≥ al de la versión activa.
  Si pasa, se activa; si no, queda registrada con su score y no se toca producción.
- El golden set arranca con los 10 casos de `tests/golden_set.json` (cada uno con resoluciones
  aceptables y la nota de por qué) y crece solo con las correcciones etiquetadas como críticas.

Aclaración honesta: en modo offline el golden set da 100% porque lo armé con el mismo criterio que las
reglas. El valor real aparece al correrlo con el LLM y cuando un cambio de prompt lo rompe.

## 5. Qué miro cada semana

| Señal | Fuente | Acción típica |
|---|---|---|
| Tasa de aceptación por versión | `feedback_por_version` | Si baja, revisar las etiquetas más frecuentes |
| Etiqueta dominante (ej. `precedente_irrelevante`) | `feedback_analista.etiquetas` | Ajustar pesos de similitud o el prompt |
| Casos derivados por "confianza baja" que el analista aceptó tal cual | cruce análisis × feedback | El umbral HITL está muy conservador → bajarlo |
| Citas no verificables > 0 | `agente_resumen` | Bloquea promoción; revisar el caso |
| Hallazgos nuevos de la auditoría histórica | `auditoria_historica.json` | Llevar a Riesgo/Operaciones como mejora de proceso |

La última fila es la mejora continua del *proceso*, no del agente: los errores operativos que detecta
(controles que no actuaron, webhooks caídos) se convierten en tickets para que dejen de generar
contracargos.
