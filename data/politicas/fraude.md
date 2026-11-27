# Políticas — Fraude

> Fuente: dataset de contracargos (Excel, datos ficticios). Documento indexado por el RAG (1 chunk = 1 política, ver docs/rag.md).

## POL-FRD-001 — Score mínimo de aprobación

Toda transacción con score antifraude inferior a 30 debe ser rechazada automáticamente o derivada a revisión manual antes de ser procesada.

*Referencia:* Manual de Riesgo v3.2, Sec. 4.1

## POL-FRD-002 — Bloqueo por patrón geográfico

Si el cliente realiza más de 3 transacciones en países distintos en menos de 24h, el sistema debe generar una alerta y bloquear preventivamente.

*Referencia:* Manual de Riesgo v3.2, Sec. 4.3

## POL-FRD-003 — Límite de monto por canal

Las transacciones por IVR no pueden superar USD 500 por operación. Las de App Móvil tienen un límite de USD 3,000 por día por cliente.

*Referencia:* Manual de Riesgo v3.2, Sec. 5.1

## POL-FRD-004 — Tarjetas reportadas

Una vez reportada como robada o extraviada, la tarjeta debe ser bloqueada en un máximo de 15 minutos. Toda transacción posterior a la denuncia es inelegible para reembolso al comercio.

*Referencia:* Manual de Riesgo v3.2, Sec. 6.2
