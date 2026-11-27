# Políticas — Chargeback

> Fuente: dataset de contracargos (Excel, datos ficticios). Documento indexado por el RAG (1 chunk = 1 política, ver docs/rag.md).

## POL-CB-001 — Plazo de disputa

El cliente tiene hasta 120 días corridos desde la fecha de la transacción para iniciar un reclamo de contracargo. Reclamos fuera de término son rechazados automáticamente.

*Referencia:* Reglamento CB v2.1, Sec. 2.1

## POL-CB-002 — Documentación requerida

Para procesar un CB, el analista debe reunir: (a) comprobante de la transacción, (b) comunicación con el comercio, (c) evidencia del cliente. Sin los tres elementos, el caso no puede avanzar.

*Referencia:* Reglamento CB v2.1, Sec. 2.4

## POL-CB-003 — Respuesta del comercio

El comercio tiene 10 días hábiles para presentar su defensa ante un CB iniciado. Si no responde en ese plazo, el CB se resuelve automáticamente a favor del cliente.

*Referencia:* Reglamento CB v2.1, Sec. 3.1

## POL-CB-004 — Límite de CBs por comercio

Todo comercio que supere el 1% de CBs sobre el total de transacciones en un mes calendario queda sujeto a revisión. Si supera el 2%, se suspende preventivamente.

*Referencia:* Reglamento CB v2.1, Sec. 5.2

## POL-CB-005 — Reincidencia de cliente

Un cliente que presente más de 3 CBs en 6 meses es marcado como de alto riesgo. A partir del cuarto, se requiere aprobación del jefe de área para procesar el reclamo.

*Referencia:* Reglamento CB v2.1, Sec. 6.1
