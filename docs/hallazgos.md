# Hallazgos del análisis (capacidad analítica)

Todo lo de esta página sale de [`sql/02_metricas.sql`](../sql/02_metricas.sql) y de la auditoría
histórica ([`src/metrics.py`](../src/metrics.py) → `output/auditoria_historica.json`). Los números son
de esta corrida y se pueden reproducir con `python -m src.main`.

## 1. El 40% de los casos históricos contradice una política, sus logs o su propia observación

Corrí el mismo motor de reglas del agente sobre los 60 casos cerrados. **24 casos (40%)** tienen al
menos una contradicción grave:

| Tipo | Casos | Ejemplo |
|---|---|---|
| Violación de política | 15 | Abierto a 152 días y no rechazado (POL-CB-001); CB sobre cripto resuelto a favor del cliente (POL-EXC-003) |
| Contradicción interna | 11 | Observación "cliente desistió" y resolución "A favor del cliente"; "reembolso del 50%" con otra resolución |
| Contradicción con logs | 5 | Los logs registran `MERCHANT_NO_RESPONSE` y el caso se resolvió a favor del comercio (POL-CB-003) |

Por política: POL-CB-003 (9), POL-CB-001 (7), POL-EXC-003 (3), POL-CB-002 (1). Más 11 casos fuera de
SLA de resolución (POL-SLA-002).

**Por analista** (casos afectados / casos): Carla Soto 7/14 (50%), Fernanda López 5/10, Diego Ruiz 2/4,
Martín Cruz 5/12, Andrés Vidal 4/13, Laura Méndez 1/7. Ojo con leerlo como ranking de desempeño:
Carla es además la más rápida (17 días promedio, 100% dentro de 20 días hábiles). El patrón sugiere un
trade-off velocidad/criterio, que es justo lo que un agente como primera opinión ayuda a equilibrar.

La query `inconsistencia_entre_analistas` lo muestra desde otro ángulo: hay 9 combinaciones de
**mismo motivo + misma observación** que terminaron con resoluciones distintas.

## 2. Los controles antifraude no están actuando

| Control | Transacciones | USD expuestos |
|---|---|---|
| POL-FRD-001: score < 30 y no rechazada | 21 | 46.585 |
| POL-FRD-003: IVR > USD 500 autorizada | 16 | 43.519 |
| POL-EXC-003: CB abierto sobre pago cripto | 5 | 9.782 |
| POL-CB-001: caso > 120 días no rechazado | 7 | 13.075 |

18 de las 21 transacciones con score < 30 hoy están en contracargo o en disputa. En los logs aparecen además
`FRAUD_CHECK … Score calculado: 22. Resultado: APROBADO` y 6 `FRAUD_ALERT` que bloquean "por debajo del
umbral mínimo" con scores de 54 a 93: el umbral del FraudEngine parece mal parametrizado (genera falsos
positivos y deja pasar los negativos reales).

**Acción:** aplicar POL-FRD-001 y POL-FRD-003 en el autorizador, antes de liquidar. Es el mayor
generador de contracargos evitables del dataset.

## 3. Cadenas de falla: la causa raíz es interna

`cadenas_de_falla` encuentra 14 transacciones donde una falla técnica precede al reclamo:

- **Cargo doble del gateway** (TXN-00025, 00031, 00040, 00069): `TIMEOUT_RETRY 3/3` →
  `DOUBLE_CHARGE_DETECT`. Solución de causa raíz: idempotency keys por intento de pago.
- **Webhook fallido + "comercio no respondió"** (TXN-00031, 00051): el caso se resolvió contra el
  comercio por no responder… cuando nunca le llegó la notificación. Solución: DLQ + reintentos +
  re-notificación antes de computar el plazo de POL-CB-003.
- **Alerta de fraude ignorada:** `FRAUD_ALERT` con bloqueo y la transacción igual figura liquidada.

## 4. SLA

- Solo el **28%** de los casos se resolvió dentro de los 10 días hábiles del SLA estándar; 82% dentro de 20.
- 27 casos pasaron los 15 días hábiles (debían escalarse automáticamente, POL-SLA-003).
- Compensación potencial por POL-SLA-004: USD 15 × casos fuera de SLA.

## 5. Comercios y clientes

- Por USD en disputa: Netflix (USD 13.287), Booking (USD 10.842) y TiendaNube (USD 10.123) encabezan.
  Con una muestra de 100 transacciones todos superan el 2% de POL-CB-004; lo accionable es el ranking.
- 3 clientes (CLI-0006, CLI-0020, CLI-0032) llegaron a 4 CBs en 6 meses → POL-CB-005 exige aprobación
  del jefe de área desde el cuarto. Hoy nada lo marca automáticamente; el agente sí.

## 6. Calidad de datos (lo primero que arreglaría)

| Chequeo | Filas |
|---|---|
| Casos abiertos **antes** de su transacción | 33 de 60 |
| Logs con timestamp anterior a su transacción | 148 de 150 (todos los logs son del 1 al 3 de enero de 2024) |
| Transacciones en CB/disputa sin caso registrado | 23 |
| App Móvil / POS con dispositivo desktop | 17 |
| Transacciones con más de un caso | 10 |
| FRAUD_ALERT "bajo umbral" con score ≥ 30 | 6 |

Entiendo que el dataset es sintético y parte de esto viene de la generación aleatoria. Igual lo trato
como lo trataría con datos reales: las reglas lo detectan, lo reportan como `calidad_dato` y **no**
asumen; si el dato es contradictorio, el caso va a humano. Es preferible a un agente que razona con
confianza sobre datos rotos.
