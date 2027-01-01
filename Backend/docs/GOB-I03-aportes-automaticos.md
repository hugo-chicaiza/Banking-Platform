# GOB-I03 · Aporte automático y requisitos de aportes

## Autorización

Una persona la registra con el documento firmado (`AUTORIZACION_DEBITO` en los archivos del cliente) y otra la verifica. Dura dos años como máximo, no se renueva sola y se suspende al instante. Hay una sola en curso por cuenta de certificados.

| Modalidad | Cuándo se cobra |
|---|---|
| `DIA_FIJO` | Desde el día elegido (1 a 28) hasta fin de mes |
| `CON_CUOTA` | Desde el vencimiento de la cuota del mes y solo si el crédito no tiene cuotas vencidas sin pagar |

## Cobro

La tarea `CTA_APORTE_AUTOMATICO` (01:05) corre después de `CRE_DEBITO_AUTOMATICO`. El débito en ahorros, el crédito en certificados, el asiento `APORTE_DESDE_AHORRO` y el certificado van en una transacción.

| Situación | Cobro del período | Al día siguiente |
|---|---|---|
| Cobrado | `COBRADO` | No se repite |
| Fondos insuficientes, cuota pendiente u otro rechazo | `PENDIENTE` con el motivo | Se reintenta hasta fin de mes |
| Supera el tope individual | `OMITIDO` con el motivo | No se reintenta |
| Reversado | `REVERSADO` | No se repite |

- El período es el mes de la fecha contable. La clave única es por cuenta y período: cambiar la autorización a mitad de mes no cobra dos veces.
- Nunca se cobra una parte. El disponible descuenta retenciones y el saldo mínimo del producto.
- Un error de configuración (5xx) no se anota como motivo: la ejecución termina `Parcial`.
- La cuenta de certificados debe estar activa. El primer aporte se hace en ventanilla.

El reverso es la operación `CTA-REVERSAR-APORTE` de la cola de aprobaciones: devuelve el dinero a ahorros y anula el certificado.

## Requisitos por producto

`APORTE_MINIMO` (monto) y `ANTIGUEDAD_APORTES_DIAS` (días) son tipos de `ProductoRestriccion`: se programan y aprueban como los demás. Se exigen al abrir una cuenta y al registrar una solicitud de crédito (422 `REQUISITO_APORTES_NO_CUMPLIDO`, con el detalle en `bloqueos`). La antigüedad se cuenta desde la primera cuenta de certificados que siga abierta.

## Requisito por cargo

`GOB_APORTE_MINIMO_CARGOS` (parámetro sensible, en USD) es el aporte que debe tener quien sea representante o vocal, principal o suplente. Es el mismo para todos y nace sin valor: no se exige hasta que la entidad programe el suyo.

- Se comprueba con los aportes de hoy al dar de alta y otra vez al anotar el registro. Si no alcanza, responde 422 `REQUISITO_APORTES_NO_CUMPLIDO` con el detalle en `bloqueos`.
- No se exige a gerentes ni al secretario que no es vocal, ni a un período anterior.
- El suplente que asume por un cese no se vuelve a comprobar, y retirar aportes no quita el cargo.
- La antigüedad de los cargos la comprueba GOB-I01.

## Despliegue

Va después de GOB-I02. Aplique las migraciones antes que el código:

1. `cooperativa/202612311600_gob_i03_aportes_automaticos`
2. `cooperativa/202612311601_gob_i03_requisitos_aportes`
3. `cooperativa/202612311603_gob_i03_aporte_minimo_cargos`
4. `seguridad/202612311602_gob_i03_tarea_eventos`

La tarea nace inactiva. Para encenderla, apruebe antes la plantilla `APORTE_DESDE_AHORRO` en cada entidad y ponga `Sistema.Tarea.Estado = 'A'`.
