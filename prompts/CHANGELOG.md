# Versionado de prompts

Cada prompt es un archivo con frontmatter (`rol`, `version`, `modelo`). El agente carga la versión
activa desde `CIRI_PROMPT_VERSION` y guarda en cada análisis qué versión lo generó
(`analisis_agente.prompt_version`), así cualquier métrica se puede cortar por versión.

Regla de promoción: una versión nueva solo pasa a activa si en el golden set (`tests/golden_set.json`)
**no empeora** el cumplimiento de restricciones duras (tiene que ser 100%) y mejora o iguala el
score promedio del juez. Ver `docs/mejora_continua.md`.

## v2 — actual

v1 era un prompt mínimo de baseline. Estos son los riesgos que tenía y cómo los ataca v2:

| Riesgo de v1 | Cambio en v2 |
|---|---|
| Citaba políticas "de memoria" (ej. un plazo de 30 días que no existe) | Solo se pueden citar IDs devueltos por tools; se verifica cada cita (detector de alucinaciones) |
| Seguía precedentes aunque contradijeran la política | Instrucción explícita: los precedentes no son verdad, gana la política |
| Confianza siempre 0.85–0.95 | Rúbrica de calibración de confianza |
| No miraba los logs → no detectaba webhooks caídos ni cargos dobles | Orden sugerido de tools que arranca por transacción + logs + reglas |
| Respondía texto libre a veces | Salida con `output_config.format` (JSON schema estricto) |
| Mezclaba triage y resolución en una sola llamada cara | Triage separado con Haiku (barato) y juez separado con Sonnet |
| Ponía el ID del cliente en la respuesta al cliente | Guardrail de PII + IDs enmascarados desde las tools |

## v1 — deprecado

Prompt inicial de una sola sección. Sirvió como baseline.
