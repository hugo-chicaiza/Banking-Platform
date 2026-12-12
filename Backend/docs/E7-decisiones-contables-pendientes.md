# E7 · Decisiones contables pendientes

Estado al 12-12-2026, contra `origin/develop` `f02df858`. Fuentes:
- issues #406, #409, #410 y #411;
- `MATRIZ_MAESTRA_CONTABLE.md` (filas A08, P01, P02 e I01 a I06);
- `INVENTARIO_CONTABLE.md` y `PAQUETE_REGISTRO_CONTABLE.md`;
- `docs/E7-05-comisiones.md`.

Este documento no propone cuentas ni plantillas: solo lista lo que Contabilidad debe confirmar. Ninguna de estas configuraciones existe todavía en los ambientes institucionales; el backend responde `503` o `409` mientras falten.

## Resumen

| # | Tema | Historia | Qué bloquea | Quién decide |
| --- | --- | --- | --- | --- |
| 1 | Envío interbancario: tres asientos | E7-14 #409 | Desarrollo completo de E7-14 | Contabilidad + Tesorería |
| 2 | Recepción interbancaria y tránsito | E7-15 #410 | Desarrollo de E7-15 (depende de E7-14) | Contabilidad + Tesorería |
| 3 | Pago de retención judicial | E7-16 #411 | Desarrollo de E7-16 | Contabilidad + Cumplimiento |
| 4 | D-18 · IVA de comisiones | E7-05 #402 | Encender `FUNCION_COMISION_IMPUESTO` | Contador |
| 5 | Cuenta 3103 y plantillas de certificados | E7-10 #406 | Encender `FUNCION_CAJA_APORTE` y `FUNCION_CAJA_PAGO_REDENCION` | Contabilidad (aprobación E4-03) |
| 6 | Plantillas ARQUEO | E7-17 #64 | Ajustes de arqueo con asiento | Contabilidad + Bóveda |

## 1 · E7-14 · Transferencia interbancaria enviada (#409)

La historia nombra la plantilla `TRF_INTERBANCARIA_ENVIADA` y las cuentas `23020505` y `11030505`. En la matriz, las tres filas (I01 a I03) figuran como **Faltante / Por definir**.

| Evento | Debe (historia) | Haber (historia) | Por confirmar |
| --- | --- | --- | --- |
| I01 · Creación de la orden | CAPITAL de la cuenta origen | `23020505` | Tipo de asiento, concepto y plantilla. Si `23020505` existe como hoja imputable. Cómo se trata la comisión de envío (tarifa e impuesto, ver D-18) |
| I02 · Liquidación confirmada | `23020505` | `11030505` | Si `11030505` es la cuenta bancaria según el convenio. Plantilla propia (`TRF_INTERBANCARIA_LIQUIDADA` en la matriz) o variante |
| I03 · Rechazo o cancelación | `23020505` | CAPITAL de la cuenta origen | Si se devuelve la comisión. Asiento compensatorio vinculado a la orden, sin duplicar el espejo |

Tampoco existe el catálogo de instituciones financieras destino. Es un dato institucional, no contable, pero bloquea igual.

## 2 · E7-15 · Interbancarias recibidas por archivo (#410)

| Evento | Debe | Haber | Por confirmar |
| --- | --- | --- | --- |
| I04 · Línea aplicada a una cuenta | Contrapartida bancaria | CAPITAL de la cuenta destino | Cuál es la contrapartida bancaria. Plantilla `TRF_INTERBANCARIA_RECIBIDA` |
| I05 · Línea sin cuenta elegible (a tránsito) | Sin confirmar | Sin confirmar | La historia cita `11050505` como tránsito, pero **no** se ha validado su lado. La matriz pide no fijarlo sin la dinámica y la evidencia bancaria |
| I06 · Asignación o devolución del tránsito | Tránsito | CAPITAL destino o banco | Asientos separados para asignar y para devolver, con unicidad por etapa |

La verificación nocturna (criterio 4) compara las recibidas en tránsito con el saldo de esa cuenta. Para eso necesita que la cuenta de tránsito sea exclusiva.

## 3 · E7-16 · Ejecutar una retención judicial (#411)

La historia pide el asiento `CUENTAS_RETENCION_PAGO`, que no existe. La retención vigente (A08, `CUENTAS_RETENCION`) mueve CAPITAL → RESTRINGIDO del producto. Por confirmar:
- **Familia y plantilla `CUENTAS_RETENCION_PAGO`:** si el pago sale de RESTRINGIDO y no de CAPITAL, porque el saldo ya está retenido.
- **Contrapartida según el medio.** Por transferencia interna (E7-11), el CAPITAL de la cuenta destino. Por orden interbancaria (E7-14), `23020505`, que depende de la decisión 1.
- **Comisión:** si el pago judicial cobra comisión.

## 4 · D-18 · Impuesto de las comisiones (E7-05 #402)

El mecanismo ya está implementado y **apagado** (`FUNCION_COMISION_IMPUESTO=false`). Si se enciende sin datos, responde `503 IMPUESTO_COMISION_NO_CONFIGURADO`. El contador debe confirmar:
- el tratamiento de cada comisión (`GRAVADA`, `EXENTA` o `NO_SUJETA`), incluidas las de ATM;
- si la tarifa vigente ya incluye el impuesto;
- el porcentaje;
- la cuenta contable del impuesto;
- la fecha de inicio. Conviene que sea un día hábil que siga a otro hábil, porque el ATM opera a toda hora.

La carga inicial se hace con `scripts/sql/e7/configurar_e705_impuesto.sql`, aprobada por acta. Los cambios posteriores, por API y cola E0-08.

## 5 · Cuenta 3103 y plantillas de certificados (E7-10 #406)

La lectura de dev del 26-11 confirmó `3103` como hoja activa e imputable, asignada a `APO001-STD`. Para enquohub1 queda por confirmar:
- **3103 como hoja de aportes en ese ambiente.** También si se abre el auxiliar `31030005` sugerido en #397, y el rol CAPITAL de certificados (`ClaseCuentaProducto`).
- **Aprobación E4-03 de `APORTE_CERTIFICADO`** (debe `11010510`, haber CAPITAL del subproducto, fila P01) y de **`APORTE_REDENCION_CAJA`** (debe CAPITAL, haber `11010510`, fila P02). Ambas pertenecen al paquete AMPLIACION de `preparar_paquete_contable.sql`.
- **Compensación de deudas en la redención.** Hoy el pago se rechaza con `409 COMPENSACION_NO_DISPONIBLE` si la liquidación tiene deudas. Las tres familias aprobables cubren el monto sin compensación.
- **Política de negocio (resuelta el 12-12-2026).** No se reversa un aporte cuya cuenta tiene una liquidación aprobada, pendiente de pago o pagada. Es un control interno de integridad financiera alineado con los Arts. 31 y 49 de la LOEPS y 27 y 106 de su Reglamento. Ver `E7-10-control-reverso-aportes.md` en la rama `feat/e7-10-aporte-ventanilla`.
  - Legal debe confirmar la vigencia de los artículos citados.
  - Una regularización con asiento manual E4-04 corrige los libros, pero no necesariamente el estado operativo de los certificados (`RedencionAportes`, saldo, `PagoRedencion`).
  - Hallazgo aparte para el responsable de E0-08: en operaciones diferidas, un rechazo definitivo deja la solicitud `Aprobada` y la reintenta sin límite. Ver `E0-08-hallazgo-rechazo-definitivo-diferido.md` en la misma rama.

Sin estas aprobaciones, la configuración de E7-10 (`configurar_e710_aportes.sql`) se niega a continuar con `57911` si falta una plantilla.

## 6 · Plantillas ARQUEO (E7-17 #64)

Las reglas `BOV_001_AJUSTEFALTANTE_E`, `BOV_001_AJUSTESOBRANTE_I`, `BOV_002_AJUSTEFALTANTE_E` y `BOV_002_AJUSTESOBRANTE_I` funcionan con el editor actual. Por confirmar:
- ratificar `19902505` (faltante por cobrar) y `299005` (sobrante) dentro del paquete ARQUEO;
- las agencias activas y la ventana de vigencia, acordadas con Bóveda;
- las contrapartidas de provisión y excedente por agencia, y la transición desde las cuatro reglas históricas de traslado (`BOV_*_TRASLADO_E/I`, fuera de los manifiestos);
- conservar `19080505` para despacho y recepción separados, y especificar la regularización autorizada.

El texto de #53 (E7-09) espera la aprobación con `299005`.
