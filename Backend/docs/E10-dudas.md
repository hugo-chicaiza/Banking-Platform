# E10 — Dudas y decisiones tomadas por defecto

Respóndelas con calma: cada una trae la decisión que ya apliqué para no detenerme. Si tu
respuesta difiere, solo se cambia lo señalado en "Impacto".

## Críticas (verificar antes de aplicar nada a un ambiente)

| ID | Duda | Decisión por defecto | Impacto si difiere |
|----|------|----------------------|--------------------|
| D-01 | El DDL real de `ATM.GavetaMovimiento`, `ATM.CuadreATM` y `ATM.ATM` no está versionado en el repo. ¿Cuáles son las columnas reales? | RESUELTA parcialmente: los issues #152/#154 ya listan `ATM.GavetaMovimiento` y `ATM.CuadreATM` como existentes, así que la migración ya no las crea; solo agrega `IdSolicitud` e `IdAsientoContable` (nulas) a GavetaMovimiento, la tabla nueva `ATM.SolicitudEfectivoATM` y columnas descriptivas/CHECK de `ATM.ATM`. Los nombres de columna que el código asume son: GavetaMovimiento(IdGaveta, IdTransaccion, TipoMovimiento, Cantidad, CantidadAnterior, CantidadPosterior, FechaMovimiento, IdAsientoContable, IdSolicitud); CuadreATM(IdATM, FechaContable, SaldoInicial, TotalDepositos, TotalRetiros, SaldoFinalTeorico, SaldoFinalFisico, Diferencia, EstadoCuadre, IdResponsable, IdAutorizadoPor, Observaciones, FechaCierre, IdAsientoContable). | Ajustar nombres en `retiros_repository.py`, `reversos_repository.py` y la migración. |
| D-02 | Vocabulario de `TipoMovimiento` de gaveta. | `Retiro`, `Reverso`, `Abastecimiento`, `Descarga` (constantes `MOV_*`). | Cambiar constantes. |
| D-03 | Ninguna ruta SQL nueva se ejecutó contra SQL Server (no hay BD local). Solo se probó con simulaciones. | — | Hace falta una corrida en un ambiente de pruebas antes de habilitar las funciones. |

## Reglas de negocio

| ID | Duda | Decisión por defecto |
|----|------|----------------------|
| D-04 | Código 61 del autorizador (excede límite): no distingue por operación o diario. | Se traduce a `CUPO_DIARIO_EXCEDIDO`. |
| D-05 | ¿Retiro por cajero requiere segunda aprobación (como ventanilla)? | No: se responde 409. El cajero no tiene segunda persona. |
| D-06 | Ventana para reverso iniciado por el terminal. | 30 min (`VENTANA_MINUTOS`). |
| D-07 | Reverso con efectivo ya entregado parcialmente o billetes retenidos. | `FALLA_DISPENSADOR`/`TIMEOUT` reponen gavetas; `CLIENTE_NO_RETIRO_EFECTIVO`/`OTRO` acreditan la cuenta pero no tocan gavetas (se regulariza en el cuadre). |
| D-08 | Idempotencia del reverso. | La clave es la transacción original (la petición no trae registro único). |
| D-09 | Comisión en reverso. | Se devuelve con su propio espejo y asiento. |
| D-10 | Estados de terminal: el issue usa otro vocabulario. | A activo, I fuera de servicio, M mantenimiento, R retirado (final, exige gavetas vacías). |
| D-11 | Permisos: el issue nombra `ORG-AGENCIA-EDITAR`; usé roles existentes. | SUPERVISOR/ADMIN consulta y estado; ADMIN alta, edición y gavetas. |
| D-12 | Transferencia desde el ATM (ATM-05). | RESUELTA: solo transacciones internas, hacia cuentas de la organización (no otras entidades). Comisión y topes pendientes de confirmar. |
| D-13 (confirmada) | Abastecimiento/descarga: doble custodia. | Solicitud por una persona y confirmación por otra (distinta, comprobado también por CHECK en BD); no se acepta `autorizadoPor` en el cuerpo. Usa la bóveda (`movimiento_efectivo_atm`) y asientos `DOT_ATM`/`DEV_ATM`. Depende de que existan esas plantillas (¿E7-13?). |
| D-14 | Cuadre: `saldoInicial` ¿lo informa el cliente? | Se calcula (cierre anterior + movimientos), nunca se acepta del cliente. |
| D-15 | Faltante/sobrante del cuadre. | Asiento `ATM_FALTANTE`/`ATM_SOBRANTE` con clave estable por cuadre. |
| D-16 | Enmascarado del PAN. | Solo últimos 4 en respuestas/logs; PIN y PAN completos nunca se guardan. |

## Normativa (a verificar por cumplimiento; no las cité como hechos)

COMYF, resoluciones JPRF, SEPS segmento 3, LOPDP, PCI DSS 4.0 / PCI PIN, ASVS. En
`docs/E10-plan-y-brechas.md` figuran como "a verificar".

## Decisiones tuyas pendientes

1. ¿Subo la rama y abro PR a `develop`? **No he hecho push ni PR** (solo commits locales).
2. ¿Edito los issues de GitHub con las historias nuevas del plan? Solo hay borradores; no los toqué.
3. Frontend (listado/formulario de terminales y gavetas): pendiente, iría en PR aparte enlazado.


## Actualización tras consultar el esquema real (CooperativaDB, solo lectura)

- D-01/D-02 resueltas: `TipoMovimiento` real = RETIRO, ABASTECIMIENTO, DESCARGA, RETRACT, AJUSTE_NEGATIVO,
  AJUSTE_POSITIVO. `ATM.ATM.Estado` real = A, I, M (se eliminó el estado R). `GavetaMovimiento` exige
  `IdFechaContable`, y `IdMovimientoBoveda` en ABASTECIMIENTO/DESCARGA.
- El reverso NO repone gavetas: no existe tipo de movimiento para ello; la regularización va por
  AJUSTE_* con doble custodia ligado a un cuadre (pendiente con E10-03 cuadre).
- Transferencia ATM (D-12): solo cuentas internas activas, mismo cupo que el retiro según canal ATM,
  comisión según catálogo. Falta fila `Transferencia` en `Transacciones.TipoTransaccionCanal` (IdCanal 2).
- Cuadre: el asiento de faltante/sobrante sale al cerrar el arqueo. Tabla real `CuadreATM` usa
  IdFechaContable, IdUsuarioResponsable, FechaHoraCuadre, ConteoMaquina y CHECK de doble custodia/fórmula.


## Cierre de la segunda ronda (decisiones del usuario)

- Migración aplicada sin bitácora (`202612061600`, `202612070900` en CooperativaDB y `202612061610` en SeguridadDB),
  con el login de la aplicación y tras un ensayo con rollback.
- ATM-05: solo entre cuentas del mismo propietario (mismo `IdCliente`), cuenta activa. Destino inexistente,
  ajeno o no operable responden el mismo 404 `CUENTA_DESTINO_NO_ENCONTRADA`; origen = destino es 422.
  Tope parametrizable en `Parametros.LimiteOperacion` (`Transferencia_Enviada`, canal ATM): 500 por operación y
  1000 diario. NO es un dato de mercado: es un valor inicial conservador; el cupo del canal
  (`ProductoCanalCupo`: 300 por operación / 500 diario en el subproducto más bajo) sigue aplicando y manda el más
  estricto. Se ajusta por la cola de límites E1-11.
- Dos transacciones en un solo commit (decisión del usuario, 2026-12-16): `Transferencia_Enviada` (débito del origen y asiento `CUENTAS_TRANSFERENCIA_INTERNA`) y `Transferencia_Recibida` (crédito del destino, enlazada por `IdTransaccionRelacionada`, clave `<registroUnico>-R`, sin asiento propio). Un solo comprobante para el cliente. El reverso ATM espeja el par. Sin comisión de transferencia en el catálogo ATM (0).
- Cuadre (ATM-15): `TotalDepositos` = abastecimientos del día; `TotalRetiros` = retiros completados y no reversados
  + descargas. Saldo inicial: se acepta el enviado pero debe coincidir con el físico del cuadre anterior.
  El arqueo exige una persona distinta de quien abrió el cuadre (CHECK real de la tabla). El asiento
  ATM_FALTANTE/ATM_SOBRANTE sale al cerrar el arqueo.
- Pendientes de decidir: habilitar `FUNCION_ATM_RETIRO/REVERSO/TRANSFERENCIA` en el ambiente; si el conteo físico
  incluye la bandeja de rechazo (RETRACT); regularización de piezas de un reverso (AJUSTE_* aún sin endpoint).
