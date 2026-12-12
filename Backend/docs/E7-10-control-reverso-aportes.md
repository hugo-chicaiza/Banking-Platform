# Control interno · Reverso de aportes con liquidación de haberes aprobada

Decisión de negocio confirmada el 12-12-2026. Es un **control interno de integridad financiera** de la cooperativa, alineado con la normativa ecuatoriana de la economía popular y solidaria. **No** es una prohibición textual de la SEPS: ninguna de las normas citadas menciona el reverso de transacciones. El control protege la coherencia entre el saldo de aportes y la liquidación de haberes que esas normas regulan.

## Fundamento normativo

**LOEPS**, Registro Oficial 444 del 10-V-2011, última reforma R.O. 311-S del 16-V-2023 (texto tomado de la edición publicada por la SEPS):

> **Art. 31.- Reembolso de haberes.-** Los socios que hayan dejado de tener esa calidad, por cualquier causa y los herederos, tendrán derecho al reembolso de sus haberes, previa liquidación de los mismos, en la que se incluirán las aportaciones para el capital, los ahorros de cualquier naturaleza, la alícuota de excedentes y otros valores que les correspondan y se deducirán las deudas del socio a favor de la cooperativa.
> La cooperativa reembolsará los haberes a los ex socios o a sus herederos, en la forma y tiempo que se determine en el Reglamento de la presente Ley y el Código Civil.

> **Art. 49.- Capital social.-** El capital social de las cooperativas será variable e ilimitado, estará constituido por las aportaciones pagadas por sus socios, en numerario, bienes o trabajo debidamente avaluados por el Consejo de Administración.
> Las aportaciones de los socios estarán representadas por certificados de aportación, nominativos y transferibles entre socios o a favor de la cooperativa.
> Cada socio podrá tener aportaciones de hasta el equivalente al cinco por ciento (5%) del capital social en las cooperativas de ahorro y crédito y hasta el diez por ciento (10%) en los otros grupos.

**Reglamento General de la LOEPS**, Decreto 1061, R.O.-S 648 del 27-II-2012 (texto tomado del documento publicado en gob.ec):

> **Art. 27.- Componentes de la liquidación.-** En la liquidación de haberes, se considerará el monto de los certificados de aportación que posea el socio, los ahorros y depósitos de cualquier naturaleza, con excepción de los aportes para gastos de administración; y, los que por su naturaleza tengan el carácter de no reembolsables. […]

> **Art. 106.- Redención de certificados de aportación.-** En caso de pérdida de la calidad de socia, por cualquier causa, el valor correspondiente a los certificados de aportación y la liquidación de haberes se efectuará dentro de los treinta días posteriores a la aprobación de los balances anuales por parte de la asamblea general y siempre dentro del límite de redención del 5% previsto en la ley.

Antes de usar este documento en una auditoría, Legal debe confirmar la vigencia de estos textos. La página de gob.ec advierte que su información «puede encontrarse desactualizada», y el Reglamento tiene reformas posteriores (por ejemplo, el Decreto Ejecutivo 1113 de 2020).

**Relación con el control.** La liquidación de haberes fija el monto de los certificados de aportación que tiene el socio (Art. 31 LOEPS y Art. 27 del Reglamento). Ese monto forma parte del capital social, que solo se integra con aportaciones pagadas (Art. 49 LOEPS). La redención se paga después, dentro de los plazos y límites del Art. 106 del Reglamento.

Si se reversara un aporte después de aprobada la liquidación, el saldo de aportes quedaría por debajo del monto liquidado. La cooperativa reconocería entonces un haber que ya no está respaldado por una aportación pagada, y la liquidación aprobada dejaría de corresponder a los registros contables.

## Regla de negocio

| Situación de la cuenta de certificados | Reverso del aporte | Fundamento del control |
| --- | --- | --- |
| Sin liquidación aprobada | Permitido, con las autorizaciones y validaciones de E7-08 | El saldo todavía no se ha liquidado |
| Redención aprobada y pendiente de pago (total o parcial) | Se impide el reverso directo: `409 REVERSO_NO_SOPORTADO` | El monto de aportes ya quedó fijado en la liquidación |
| Redención pagada | Se impide el reverso ordinario. Cualquier corrección se hace con un procedimiento formal de regularización contable | El pago ya salió de la caja con base en esa liquidación |

Además:
- El reverso **nunca** modifica una liquidación aprobada ni elimina registros históricos.
- El pago de la redención (`Redencion_Certificado`) tampoco es reversible por E7-08, conforme a #405.

## Implementación existente (E6-09 y E7-08)

No hizo falta código nuevo para esta decisión.

- **Liquidación (E6-09):**
  - Se crea con la operación de aprobación E0-08 `CTA-LIQUIDAR-APORTES`.
  - Guarda `Cuentas.RedencionAportes` con `MontoAportes` igual al saldo de la cuenta en ese momento.
  - Admite una sola liquidación por cuenta (`UQ_RedencionAportes_Cuenta`).
  - Después solo se modifica `MontoPagado`, al confirmar un pago (`confirmar_pago`). No hay ninguna ruta que borre o reescriba una liquidación.
- **Reverso (E7-08):** `reversos._validar_reverso` rechaza el `Aporte_Certificado` si existe una fila de `RedencionAportes` para la cuenta. La consulta usa `UPDLOCK, HOLDLOCK`.
  - Como existe la fila desde la aprobación hasta después del pago total, el mismo control cubre la redención pendiente y la pagada.
  - Antes de la aprobación no hay fila, así que se aplican las validaciones comunes del reverso: segunda persona, jornada, piezas y saldo.
- **Regularización contable formal:** se usa el mecanismo que ya existe, sin crear otro procedimiento: el asiento manual de E4-04 (`CON-ASIENTO-MANUAL`), que aprueba en E0-08 otra persona con `con-plantilla-aprobar`, con evidencia y auditoría. Contabilidad decide la regularización caso por caso. El sistema no la automatiza.
  - **Límite:** un asiento manual corrige los libros, pero **no necesariamente regulariza el estado operativo de los certificados de aportación**. E4-04 no modifica `Cuentas.RedencionAportes` (`MontoAportes`, `MontoPagado`), el saldo ni el estado de la cuenta de certificados, `PagoRedencion` ni el estado de las transacciones originales.
  - Tras un asiento manual, el estado operativo puede no coincidir con el contable. Hoy no existe un procedimiento operativo soportado para corregir esos registros. Si un caso lo requiere, debe definirse con Contabilidad y el responsable de E6-09, dejando la diferencia documentada; no se resuelve editando datos directamente.

## Concurrencia (aprobación de la liquidación frente a ejecución del reverso)

Las dos operaciones se serializan por bloqueos de SQL Server:
- La liquidación bloquea el cliente y la cuenta (`UPDLOCK, HOLDLOCK`) e inserta la liquidación.
- El reverso lee `RedencionAportes` con `UPDLOCK, HOLDLOCK`. Como hay un índice único por `IdCuenta`, esa lectura toma un bloqueo de rango sobre la cuenta, aunque la fila todavía no exista. Después bloquea la cuenta.

| Orden | Resultado verificado |
| --- | --- |
| La liquidación toma primero la cuenta | El reverso espera hasta que la liquidación confirma, encuentra la fila y no se aplica. La liquidación queda intacta |
| El reverso va primero | La liquidación espera el bloqueo de la cuenta y luego lee el saldo ya reversado. Nunca fija `MontoAportes` con un aporte que se está deshaciendo |

Si los bloqueos llegaran a cruzarse, SQL Server elige una víctima de interbloqueo y revierte su transacción completa. No quedan estados parciales.

El reverso de ventanilla se aplica de forma diferida en E0-08. Cuando el rechazo ocurre en la ejecución, la solicitud queda «Aprobada», con `503 APROBACION_PENDIENTE_RECUPERACION`, sin aplicar nada. Cada reintento de `APR_RECUPERACION` vuelve a evaluar el control bajo bloqueo, así que el reverso no llega a ejecutarse.

**Limitación conocida (E0-08):** ese estado no tiene salida. La solicitud sigue `Aprobada` y se reintenta cada minuto sin límite. Guarda `APROBACION_PENDIENTE_RECUPERACION` en vez de `REVERSO_NO_SOPORTADO`, y bloquea nuevas solicitudes sobre la misma transacción. No existe una resolución administrativa para cerrarla. Esto no afecta la integridad financiera, pero sí la operación. Corresponde a E0-08 y se documenta aparte en [E0-08-hallazgo-rechazo-definitivo-diferido.md](E0-08-hallazgo-rechazo-definitivo-diferido.md). E7-10 no modifica E0-08.

## Evidencia

- **Unitarias:** `tests/unit/test_e710_reversos.py` (bloqueo con liquidación, redención no reversable, catálogo) y `tests/unit/test_trx03.py::test_reverso_de_aporte_sigue_el_camino_del_deposito`.
- **SQL local**, en `tests/integration/test_e710_sql_local.py`, sobre copias desechables de CooperativaDB y SeguridadDB:
  - `test_reverso_de_aporte_restaura_apertura_asiento_espejo_y_cuadre`: reverso sin liquidación; rechazo del aporte de una cuenta liquidada y pagada; rechazo del pago de redención.
  - `test_liquidacion_y_reverso_concurrentes_no_dejan_estados_incoherentes[liquidacion|reverso]`: los dos órdenes de concurrencia, con los bloqueos reales de E6-09 y la cola E0-08 real, incluida la recuperación. Estable en tres corridas consecutivas.
