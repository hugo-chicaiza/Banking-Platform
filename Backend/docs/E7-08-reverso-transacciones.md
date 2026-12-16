# E7-08 · Reverso aprobado de transacciones

El endpoint `POST /api/v1/transacciones/{idTransaccion}/reverso` recibe `{"motivo":"Operación registrada en la cuenta incorrecta"}`. Cuando esté habilitado devuelve `202` con `idSolicitud`, `estado: "Pendiente"` y `requiereAprobacion: true`. Solicitan cajeros y supervisores con `trx-reversar`. Otra identidad institucional con `trx-aprobar-reverso` decide en E0-08. Se vuelve a verificar la identidad y el alcance de ambas personas al ejecutar. El motivo y la identidad quedan en la solicitud congelada.

El pago de crédito (`Pago_Credito`, E9-09) comparte el endpoint y conserva su comportamiento: solo SUPERVISOR, reverso inmediato por el canal SIS, motivo de hasta 500 caracteres, sin desglose y respuesta `201` con la transacción. Los módulos de crédito siguen usando `service.reversar` con `ReversoOrigen`; E7-08 no los modifica. El contrato documenta las dos respuestas.

La bandera de ventanilla se crea apagada. La ruta y el ejecutor comprueban la instalación del esquema de inventario. La solicitud y la aprobación comprueban que la jornada esté trazada y que el desglose corresponda al importe físico. La solicitud conserva las piezas que se reciben o se entregan efectivamente. Un reverso con egreso reserva disponibilidad mediante el bloqueo de jornada durante la aprobación.

## Criterios de #405

| Criterio | Implementación | Evidencia local | Pendiente |
| --- | --- | --- | --- |
| 1 · Depósito del día, aprueba otra persona | Solicitud E0-08, espejo MTI 0400, asiento espejo, saldo y egreso en la jornada del solicitante | SQL con fallo contable inyectado, sin efectos parciales | Certificación operativa |
| 2 · Día cerrado | El espejo usa la fecha y la jornada vigentes | SQL con cierre E4-06 real del 04-12 y reverso el 07-12. El día cerrado conserva asientos y totales | Certificación operativa |
| 3 · Segundo reverso | `409 YA_REVERSADA`, índice `UX_Transaccion_UnReverso` y solicitud única | SQL con solicitudes y aprobaciones concurrentes, y reejecución idempotente | Recorrido con el frontend |
| 4 · Saldo insuficiente | `409 SALDO_INSUFICIENTE_REVERSO`, considera retenidos | SQL | Certificación operativa |
| 5 · Comisión en el mismo commit | Espejo por cada cobro enlazado. Se rechaza un cobro sin enlace | SQL de depósito y de transferencia, con rollback completo cuando falla el principal | Catálogo SIS institucional |
| 6 · Sin jornada vigente | `409 JORNADA_REQUERIDA` | SQL y HTTP | — |

La ficha de la solicitud (`GET /api/v1/aprobaciones/{idSolicitud}`) muestra al aprobador, en `despues`: `estado`, `jornadaSolicitante`, `motivo`, `tipoTransaccion`, `numeroComprobante` y `monto` de la original (texto con dos decimales), y `desglose` (`idDenominacion`, `valor`, `cantidad`) o `null` si no hay piezas, como en una transferencia. No incluye cuenta, nombres ni documento del cliente. Las solicitudes creadas antes de este cambio conservan solo `estado` y `jornadaSolicitante`.

El comprobante de reverso se imprime en `GET /transacciones/{id}/comprobante` usando el id del espejo. Su título es «Comprobante de reverso» y muestra el comprobante reversado y la comisión devuelta, tomada de la original. Puede imprimirlo el cajero dueño de la jornada del solicitante. El ensayo de frontend y el QA independiente de #405 quedan fuera de esta entrega.

## Dependencias y configuración

- **E7-11 #407.** Integrada. El reverso reutiliza el tipo del productor, sus movimientos y sus cobros. Se puede reversar una transferencia registrada aunque VENT esté deshabilitado.
- **Aportes · E7-10 #406.** El `Aporte_Certificado` de ventanilla se reversa como un depósito: se crea el espejo, se invierte el asiento, se registra el egreso `REVERSO_DEPOSITO` y, si era el primer aporte, la cuenta vuelve a `PendienteDeposito`. Hay dos casos que no se reversan; ambos responden `409 REVERSO_NO_SOPORTADO`:
  - el `Redencion_Certificado`, que #405 excluye;
  - el aporte de una cuenta con liquidación aprobada, pendiente de pago o pagada, porque E6-09 fijó su `MontoAportes`. Es un control interno confirmado por negocio; ver [E7-10-control-reverso-aportes.md](E7-10-control-reverso-aportes.md).

  El camino TRX-03 de `service.reversar` sigue limitado a Deposito y Retiro.
- **E7-05.** Se requiere `IdTransaccionCobro` para devolver una comisión positiva. Una exoneración no crea un abono. Con `FUNCION_COMISION_IMPUESTO` activa, el espejo devuelve el cobro original con su impuesto e invierte también la línea de impuesto del asiento. No recalcula aunque cambie el porcentaje.
- **E7-12.** El detalle de la transacción enlaza el reverso y su aprobación. Una solicitud de reverso en curso aparece como pendiente en el fin de día.
- **E7-09.** Se usa la jornada del solicitante, sin reabrir cuadres anteriores. El saldo esperado coincide con el valor de las piezas después del reverso.
- **E8-09 #420.** La regla `REVERSOS_CAJERO_DIA` vigila `REVERSAR_TRANSACCION`. El ejecutor lo conserva a nombre del solicitante, junto a `TRX_REVERSO_APLICADO`, que identifica al aprobador.
- **E1-12 / E0-08.** Hay que asignar `trx-reversar` y `trx-aprobar-reverso` mediante el mecanismo institucional.
- **`EsReversible`.** El valor 0 en `TipoTransaccion` prohíbe el reverso. NULL aplica el alcance de #405. El motivo se guarda en `Transaccion.MotivoReverso`, con máximo de 300 caracteres.

## Orden de despliegue

Las cuatro migraciones se aplican **antes** de desplegar el código, aunque la bandera siga apagada. Los depósitos, los retiros con desglose, la dotación inicial, el cuadre y el cierre consultan las tablas nuevas. La bandera solo controla el reverso.

Las jornadas cuya dotación inicial se confirme con esta versión quedan trazadas. En ellas el retiro exige desglose (`422 DESGLOSE_REQUERIDO`) y piezas disponibles (`409 PIEZAS_INSUFICIENTES`). El frontend debe enviarlo.

## Migraciones y verificación

- CooperativaDB · `202612031610_e708_reverso_ventanilla`. Verificar `REVERSO_DEPOSITO/E`, `REVERSO_RETIRO/I`, bandera apagada e índices existentes `UX_Transaccion_UnReverso` y `UX_E706_TransaccionSolicitud`. La ampliación autorizada de `CK_CuentaEvento_Tipo` conserva la expresión anterior y admite `ReversoActivacion`. La reversión protege la evidencia registrada y los cambios posteriores de la restricción.
- SeguridadDB · `202612031330_e708_aprobacion_reverso`. Verificar el registro `TRX-REVERSAR` y los tipos de evento `TRX_REVERSO_SOLICITADO` y `TRX_REVERSO_APLICADO`. Los permisos deben asignarse mediante el mecanismo institucional. El rollback protege solicitudes y evidencia registrada.

## Inventario físico por jornada

Bóveda registra por separado la existencia en `Boveda.BovedaDenominacion` y el detalle del hecho en `Boveda.MovimientoBovedaDenominacion`. El repositorio actualiza las piezas en orden de denominación y el saldo de cabecera en la misma transacción. El servicio serializa por cabecera mediante `UPDLOCK, HOLDLOCK`, valida disponibilidad, y registra el asiento y la relación con el movimiento. Las transferencias y solicitudes bloquean las bóvedas en orden y reservan piezas y cupo hasta aplicar o cancelar. Los triggers de reserva protegen las existencias también frente a escritores SQL. El arqueo conserva el conteo observado y registra ajustes aprobados con su propia evidencia.

Caja comparte `Catalogo.Denominacion`. Las tablas `DotacionCajaDenominacion` y `DevolucionCajaDenominacion` ya conservan detalles de los traspasos con Bóveda. Las operaciones de ventanilla requieren persistir por separado las piezas aceptadas o entregadas. El retiro en jornadas no trazadas admite omitir el desglose. El conteo de cierre y el saldo monetario esperado no acreditan la composición física previa de una jornada.

La migración `202612031630_e708_movimiento_caja_denominacion` y el escritor de movimientos de Caja guardan el desglose declarado en depósitos y retiros. El SQL verifica la suma, vincula cada fila con el movimiento y con el catálogo, y rechaza modificaciones posteriores. El `down` se permite mientras no haya evidencia registrada. La migración se aplica antes de desplegar el escritor.

`202612031650_e708_inventario_jornada` ancla el seguimiento a la primera dotación confirmada, con detalle verificable y sin movimientos anteriores. El servicio calcula existencias usando los detalles persistidos de dotaciones, operaciones y devoluciones, bajo el bloqueo de jornada. Los retiros y las devoluciones parciales de una jornada trazada deben tener piezas disponibles. En el arqueo se conserva el conteo por denominación al confirmar. La devolución final y el cierre exigen devolver exactamente esas piezas y conservan la autorización vigente de diferencias monetarias. Las jornadas anteriores conservan su estado histórico.

El reverso de la transferencia VENT comprueba los dos movimientos del principal y el vínculo de cada comisión. Invierte el asiento y aplica los reintegros por cuenta. La solicitud de transferencia carece de desglose y el reverso conserva el efectivo intacto. La prueba conjunta pasa por la aprobación E0-08.

El ensayo de día cerrado usa `E708_CIERRE_FORMAL_LOCAL=1` sobre copias desechables `CooperativaDB_E708_Cierre_Lab_*` y `SeguridadDB_E708_Cierre_Lab_*`, indicadas en `E708_CIERRE_COOPERATIVA_LOCAL` y `E708_CIERRE_SEGURIDAD_LOCAL`. Invoca el servicio E4-06 y compara el cierre registrado antes y después del reverso.

Para SSMS, aplicar `202612031330_e708_aprobacion_reverso` en SeguridadDB. En CooperativaDB, aplicar en orden `202612031610_e708_reverso_ventanilla`, `202612031630_e708_movimiento_caja_denominacion` y `202612031650_e708_inventario_jornada`. La dependencia de devolución parcial E7-09 debe estar instalada. Verificar con `Backend/scripts/sql/verificacion/e708_cooperativa.sql` y `e708_seguridad.sql`. La bandera permanece apagada hasta verificar los productores, sus permisos y las jornadas con inventario trazable.

Consultas de verificación en CooperativaDB:

```sql
SELECT Codigo,Naturaleza,Estado
FROM Caja.TipoMovimientoCaja
WHERE Codigo IN ('REVERSO_DEPOSITO','REVERSO_RETIRO');

SELECT p.Clave,v.Valor,v.VigenciaDesde,v.VigenciaHasta
FROM Parametros.Parametro p
JOIN Parametros.ParametroValor v ON v.IdParametro=p.IdParametro
WHERE p.Clave='FUNCION_TRANSACCION_REVERSO';

SELECT name,is_unique,is_disabled,filter_definition
FROM sys.indexes
WHERE object_id=OBJECT_ID('Transacciones.Transaccion')
  AND name IN ('UX_Transaccion_UnReverso','UX_E706_TransaccionSolicitud');

SELECT name,definition,is_not_trusted
FROM sys.check_constraints
WHERE parent_object_id=OBJECT_ID('Cuentas.CuentaEvento')
  AND name='CK_CuentaEvento_Tipo';
```

Consultas de verificación en SeguridadDB:

```sql
SELECT CodigoTransaccion,Estado,BaseObjetivo,RolesEjecucion,PermisoAprobacion
FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='TRX-REVERSAR';

SELECT CodigoEvento,Modulo,Severidad,EnTransaccion
FROM Auditoria.TipoEvento
WHERE CodigoEvento IN ('TRX_REVERSO_SOLICITADO','TRX_REVERSO_APLICADO');
```

Fuentes: [E7-08 #405](https://github.com/hugo-chicaiza/Banking-Platform/issues/405), [TRX-03 #158](https://github.com/hugo-chicaiza/Banking-Platform/issues/158) y [#628](https://github.com/hugo-chicaiza/Banking-Platform/issues/628).

## Ensayo de SQL Server

Sobre `CooperativaDB_E7_Actual_Lab` y `SeguridadDB_E7_Actual_Lab`, con las cuatro migraciones aplicadas y días contables abiertos en el calendario:

- `E708_SQL_LOCAL=1` ejecuta `test_e708_sql_local.py` y `test_e708_denominaciones_sql_local.py`.
- `E711_SQL_LOCAL=1`, `E711_HTTP_SQL_LOCAL=1` y `E711_REVERSO_SQL_LOCAL=1` ejecutan `test_e711_sql_local.py` con el reverso de transferencias, sobre una copia desechable restaurada desde `CooperativaDB_E7_Actual_Lab` o el laboratorio local indicado en `E711_HTTP_BASE`.
- `E708_IMPUESTO_SQL_LOCAL=1` ejecuta `test_e708_impuesto_sql_local.py`: retiro con comisión gravada, reverso aprobado y consulta E7-12. Requiere copias desechables `CooperativaDB_*Limpio*_Lab` y `SeguridadDB_*Limpio*_Lab` con las migraciones de E7-05 y E7-08, indicadas en `E708_IMPUESTO_COOPERATIVA_LOCAL` y `E708_IMPUESTO_SEGURIDAD_LOCAL`.

## Borrador y recuento del cuadre

| Situación del cuadre | Borrador y conteo |
| --- | --- |
| Sin conteo, o contado sin autorizar | Permitidos |
| Autorizado, sin movimientos posteriores | `409 BORRADOR_CONTEO_NO_EDITABLE` / `CUADRE_YA_CERRADO` |
| Autorizado, con movimientos posteriores al conteo | Permitidos. El recuento invalida la autorización |
| Devolución final solicitada | `409 DEVOLUCIONES_PENDIENTES`. El cajero puede cancelar la solicitud |
| Devolución final registrada | `409 CUADRE_YA_DEVUELTO` |
| Jornada cerrada o cancelada | Rechazados. El cuadre y sus asientos no cambian |

Con un cuadre generado, el único movimiento posible es la dotación adicional. Al confirmarla, el cuadre vuelve a `PENDIENTE`, se retira la autorización y se reversa el asiento de faltante o sobrante con su espejo. La siguiente autorización usa la clave `DIFERENCIA_CUADRE_CAJA:{id}:2`, `:3`…, y por eso no reutiliza un asiento reversado ni lo duplica. Después de la devolución final, la dotación responde `409 CUADRE_YA_DEVUELTO`.

En una jornada con inventario, un borrador que no coincide con el total responde `422 DESGLOSE_REQUERIDO`. El cliente guarda el desglose actual y repite el conteo. En una jornada sin inventario se conserva `422 CONTEO_NO_COINCIDE_CON_BORRADOR`. El conteo en cero ignora el borrador.

La auditoría de `REGISTRAR_CONTEO` guarda el conteo, la diferencia y las piezas anteriores. La de `REGISTRAR_DOTACION` guarda el conteo invalidado, quién lo había autorizado y los asientos original y espejo.

### Migración `202612081600_e708_diferencia_sin_autorizar`

`CK_CuadreCaja_AutorizadorDiferencia`, instalada en la base y ausente del repositorio, exige autorizador desde el conteo. Todo conteo con faltante o sobrante fallaba con el error 547, antes de que el supervisor pudiera autorizarlo. La migración la retira y traslada la regla al cierre de la jornada con `trg_JornadasCaja_DiferenciaAutorizada` (error 57963). No modifica filas. Se verifica con `scripts/sql/verificacion/e708_diferencia_sin_autorizar.sql`.

Prueba: `tests/integration/test_e708_recuento_sql_local.py`, con `E708_RECUENTO_SQL_LOCAL=1` y `E708_RECUENTO_BASE_LOCAL` apuntando a una copia desechable `CooperativaDB_*Limpio*_Lab`.
