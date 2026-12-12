# E7 · Ventanilla configurada desde los catálogos

Depósitos, retiros y transferencias de ventanilla, junto con el cobro de cuotas en efectivo que
usa el depósito, ya no dependen de variables de entorno. Se eliminaron las ocho variables
`CAJA_DEPOSITO_*` y `CAJA_RETIRO_*` (canal, país, movimiento y procesamiento). Si siguen
definidas en el App Service se ignoran, porque la configuración usa `extra="ignore"`. Pueden
retirarse cuando convenga.

## De dónde sale cada dato

| Dato | Origen | Si falta |
| --- | --- | --- |
| Canal | `Canal.Canal` activo con código `VENT` (`catalogo_operacion.id_canal`) | 503 `CONFIGURACION_INCOMPLETA` |
| País de origen | Agencia de la jornada → `Catalogo.Ciudad` → `Catalogo.Paises` activo (`catalogo_operacion.pais_agencia`) | 503 `CONFIGURACION_INCOMPLETA` |
| Procesamiento, movimiento de caja, prefijo y plantilla | `Transacciones.TipoTransaccionCanal` (VENT y tipo) | 503 `CONFIGURACION_INCOMPLETA` |
| Tipo de movimiento de caja | `Caja.TipoMovimientoCaja` activo | 503 (antes respondía 500) |
| Tipo de transacción | `Transacciones.TipoTransaccion` activo | 503 (antes respondía 500) |
| Denominaciones del desglose | Todas las activas de `Catalogo.Denominacion` | 422 `DENOMINACION_NO_ENCONTRADA` |

Ningún valor tiene un respaldo fijo en el código.

## Migraciones

Ninguna. La fase 1 no cambia el esquema ni carga datos. Las filas de catálogo que ahora se
leen las crean migraciones ya existentes:

- VENT `Deposito` y `Retiro`, con procesamiento, movimiento y plantilla:
  `202612011400_e7401_operaciones_canal` y `202612021100_e7401_metadatos_operacion`;
- Agencia → Ciudad → País: el esquema base, donde `IdCiudad` y `CodigoPais` son NOT NULL y
  tienen clave foránea.

Antes de retirar las variables del App Service, conviene ejecutar en SSMS la sección 10 del
verificador de solo lectura `scripts/sql/verificacion/e703_bloqueos_ventanilla.sql` (canal VENT,
filas `Deposito` y `Retiro`, país de cada agencia activa): debe indicar `LISTO`. Los scripts de
configuración E7-03 y E7-04 remiten a ese verificador en lugar de repetir las consultas.

## Orden de las comprobaciones

El núcleo (`nucleo._canal_habilitado`) sigue el mismo orden en la operación y en la
prevalidación:

1. reloj SQL;
2. bandera `FUNCION_CAJA_DEPOSITO` o `FUNCION_CAJA_RETIRO`: con la función apagada responde 404
   sin leer el catálogo;
3. canal desde el catálogo (`resolver_canal`, punto de extensión del adaptador) y comprobación
   de que su código es `VENT`;
4. idempotencia, bloqueos y validaciones, como antes;
5. el país se resuelve cuando se conoce la agencia de la jornada, al bloquearla.

## Error 500 de la prevalidación

`nucleo.prevalidar` comprobaba `canal <= 0` antes que las dependencias. En un ambiente sin las
variables, el canal valía 0 y se lanzaba `ValueError` (500). Ahora la prevalidación comprueba
las dependencias y las banderas antes que el canal, igual que la operación. El canal ya no
puede valer 0 en ventanilla. Si falta en el catálogo, la respuesta es 503.

## Numeración de exitosas y rechazadas

Antes, un rechazo se numeraba con el procesamiento de la variable de entorno y una operación
exitosa con el del catálogo. Ahora las dos usan la misma fila de `TipoTransaccionCanal`. Para
un rechazo se lee sin exigir `Permitido`, porque la operación puede rechazarse precisamente
porque el canal no la permite.

En transferencias, un envío rechazado intentaba numerar antes de cargar el catálogo y fallaba
con un error interno. Ahora sigue la misma regla.

Invariantes que no cambian:

- atomicidad: una sola transacción, y el rechazo se registra en un commit propio;
- idempotencia por canal y clave;
- asiento contable en la misma transacción, con la misma plantilla (`CAJA_DEPOSITO` o
  `RET_EFECTIVO_CAJA`).

## Pruebas SQL de laboratorio

- **Cobro de crédito en efectivo** (`test_cobro_credito_efectivo_sql_local.py`): se ejecuta sin
  las variables eliminadas. Comprueba que el depósito usa el canal, el procesamiento y el país
  del catálogo y que su asiento está cuadrado. Si el pago falla después, se revierte todo:
  transacciones, movimientos, asientos, enlace de cancelación, numeración, saldo y efectivo.
  El laboratorio E7 no tiene créditos ni `Pago_Credito` en SIS, así que el tramo del crédito
  es una falla controlada. El pago exitoso de punta a punta necesita un laboratorio con
  E9-08 y E9-09.
- **Comisiones:** la semilla `e7_comisiones_semilla_local.sql` desactiva antes las comisiones
  ficticias de retiro VENT de ejecuciones anteriores. CAJ-09 desactiva al final la comisión y
  su asociación. Así la prueba no acumula cobros entre ejecuciones.

## Configuración institucional (propuesta, sin activar)

Los scripts `scripts/sql/e7/configurar_azure_e703_deposito.sql` y `configurar_azure_e704_retiro.sql`
siguen siendo la vía para la carga inicial aprobada. Ya no imprimen variables para el App Service.
Con D10 no escriben las banderas `FUNCION_CAJA_DEPOSITO` ni `FUNCION_CAJA_RETIRO`, que son sensibles y se
cambian por la API con aprobación `PAR-EDITAR`.
Al terminar muestran si el catálogo está listo:

- el canal VENT;
- la fila del tipo;
- el país de cada agencia activa.

| Decisión | Propuesta | Mecanismo |
| --- | --- | --- |
| `CAJ_MONTO_ORIGEN_FONDOS` | La define cumplimiento; no se fija ningún valor en el código | E0-09 (`@MontoOrigenFondos`) |
| `FUNCION_CAJA_DEPOSITO` / `FUNCION_CAJA_RETIRO` | Encenderlas primero en una agencia piloto | E0-09 |
| Denominaciones | Todas las activas del catálogo; no hay lista propia de ventanilla | `Catalogo.Denominacion` |
| `CAJ_SERIES_DENOMINACIONES` | `N'["100.00"]'`: solo el billete de $100 exige registrar la serie | E0-09 (`@SeriesDenominaciones`, exige `@ConfirmarImpactoE909 = 1`) |

Nada de esto se carga ni se activa desde esta rama.

## Impacto en E9-09 (cobro de cuotas en efectivo)

Esta sección es para el responsable de créditos.

La prevalidación de ventanilla devuelve `denominacionesConSerie` para los billetes del
desglose cuya política vigente exige serie. El cobro ordinario y la cancelación en efectivo
envían `piezas` al confirmar. Cada grupo reutiliza el formato de CAJ-10 con
`idDenominacion`, `cantidadDeclarada` y `series`. Se admite un grupo por denominación
requerida y exactamente una serie distinta por billete, hasta `MAX_SERIES_BILLETES` por
denominación. Si faltan grupos o el contenido no coincide con el desglose, el cobro devuelve
409 `SERIES_EFECTIVO_NO_COINCIDEN`.

El depósito, su registro de series mediante `Boveda.usp_RegistrarSeriesBilletes`, el pago SIS
y su vínculo se confirman en la misma transacción. La huella del depósito incluye las series
normalizadas. Un reintento idéntico devuelve el comprobante ya registrado sin volver a grabar
series. Con la misma clave y series distintas, devuelve 409 `REGISTRO_UNICO_REUTILIZADO`.
Los cobros sin series conservan su huella anterior.

Para revertir el cobro se revierte primero el pago por SIS. Después, el reverso del depósito
sigue el circuito de aprobación y egreso físico de E7-08. El registro de las series permanece
asociado al depósito original como evidencia del ingreso.

Desplegar primero backend y luego frontend. El registro depende del procedimiento parametrizado
de CAJ-10 (`202612091800`). La política por agencia se configura por E0-09 y el script conserva
`@ConfirmarImpactoE909` para confirmar su activación.

## Fase 2 (pendiente)

En ATM, créditos (`pais="ECU"` y canal SIS en `pagos_api`) y aportes (`aportes_pago`, país
`ECU`), el canal SIS y el país siguen resueltos en cada módulo. La fase 2 los moverá a
`catalogo_operacion`, después de analizar qué significa el país en cada operación (agencia de
la cuenta, de la jornada o de la terminal).
