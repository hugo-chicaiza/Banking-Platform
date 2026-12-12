# Habilitación del depósito y el retiro en ventanilla (SSMS, después del PR #700)

Paquete para quien ejecuta en SSMS la configuración institucional de CooperativaDB. Desde el
PR #700, el backend ya no usa las variables `CAJA_DEPOSITO_*` ni `CAJA_RETIRO_*` del App
Service. Todo sale del catálogo y de los parámetros E0-09:

- el canal VENT;
- la fila de la operación en `Transacciones.TipoTransaccionCanal`;
- el país de la agencia (Agencia → Ciudad → País);
- las banderas `FUNCION_CAJA_DEPOSITO` y `FUNCION_CAJA_RETIRO`.

Este paquete no es una migración. Ningún paso se ejecuta solo, y los scripts de
configuración se niegan a correr mientras no se completen sus decisiones y se fije
`@Confirmar = 1`.

**D10:** `FUNCION_CAJA_DEPOSITO` y `FUNCION_CAJA_RETIRO` son parámetros sensibles. Ningún
script de este paquete las enciende ni las apaga, y SSMS no es la vía para hacerlo: se
cambian por la API de parámetros (`POST /api/v1/parametros/{clave}/valores`, operación
`PAR-EDITAR`) y otra persona con `parametros:aprobar` lo aprueba en la bandeja E0-08. Si se
les pide escribirlas, los scripts se detienen con el error 57807.

## Contenido

| Script | Tipo | Para qué |
|---|---|---|
| `semaforo_habilitacion.sql` (esta carpeta) | Solo lectura | Una fila por requisito: `LISTO`, `REVISAR` (bloquea), `DECISION` (falta una decisión institucional) o `INFO`. Revisa las plantillas que usa el backend: `CAJA_DEPOSITO` y, para el retiro, la familia `RET_EFECTIVO_CAJA`. |
| `verificar_agencia_piloto.sql` (esta carpeta) | Solo lectura | Requisitos de la agencia piloto: país, cajas, bóveda con saldo, banderas que rigen y si admiten agencia, y el día contable que recibe las operaciones (con la regla de `fn_IdFechaContable`: en fin de semana o después del corte, el siguiente día hábil). La parte 2 (SeguridadDB) lista las personas asignadas. |
| `../../verificacion/e7_esquema_ventanilla.sql` | Solo lectura | Migraciones E7 aplicadas, objeto por objeto. |
| `../../verificacion/e703_bloqueos_ventanilla.sql` | Solo lectura | Detalle de cada requisito: parámetros, denominaciones, límites, catálogo VENT (sección 10), comisiones y series. |
| `../configurar_azure_e705_cobro_sis.sql` | Escribe | Cobro de comisiones por SIS. Solo hace falta si el semáforo lo marca `REVISAR`. |
| `../configurar_azure_e703_deposito.sql` | Escribe | `CAJ_MONTO_ORIGEN_FONDOS` y, de forma opcional, `CAJ_SERIES_DENOMINACIONES`. Con D10 no escribe `FUNCION_CAJA_DEPOSITO`. |
| `../configurar_azure_e704_retiro.sql` | Sin uso con D10 | Solo escribía `FUNCION_CAJA_RETIRO`; con D10 se detiene (57807). |

El paquete reutiliza los scripts que ya están versionados en lugar de copiarlos, así una
corrección no tiene que hacerse dos veces.

## Orden

1. **Diagnóstico** (solo lectura): ejecute `e7_esquema_ventanilla.sql`, luego
   `semaforo_habilitacion.sql` y, si habrá agencia piloto, `verificar_agencia_piloto.sql`.
   Para el piloto, confirme que el verificador devuelve solo `LISTO` o `INFO` y que su
   segunda parte muestra al menos un CAJERO asignado. No continúe mientras alguna fila
   diga `REVISAR`:
   - **Migraciones, canal, fila de la operación o plantilla contable:** son migraciones o
     catálogos pendientes. Resuélvalos antes con el responsable de cada uno.
   - **País de la agencia:** corrija `Organizacion.Agencia.IdCiudad` o el catálogo de países.
   - **Denominaciones:** el billete de $100 debe estar activo en `Catalogo.Denominacion`.
2. **Decisiones institucionales**: complete la tabla de decisiones de abajo y
   consérvela como respaldo de la aprobación.
3. **Cobro por SIS**: solo si la fila "Cobro de comisiones por SIS" dice `REVISAR`,
   complete y ejecute `configurar_azure_e705_cobro_sis.sql`.
4. **Depósito**: complete el bloque `DECISIONES` de `configurar_azure_e703_deposito.sql`
   (deje `@HabilitarDeposito` y `@AgenciaDeposito` en `NULL`) y ejecútelo.
5. **Banderas (D10)**: pida por la API de parámetros `FUNCION_CAJA_DEPOSITO` y
   `FUNCION_CAJA_RETIRO` en `true` para la agencia piloto, desde la fecha decidida. Otra
   persona con `parametros:aprobar` aprueba cada solicitud. No use SSMS ni
   `configurar_azure_e704_retiro.sql`.
6. **Verificación**: vuelva a ejecutar `semaforo_habilitacion.sql`. Las banderas deben
   indicar "Habilitada" en el alcance decidido y ninguna fila debe decir `REVISAR`. Revise
   también la sección 10 de `e703_bloqueos_ventanilla.sql`.

## Decisiones (no se asumen valores por defecto)

| Decisión | Variable | Propuesta | Quién decide |
|---|---|---|---|
| Responsable (sujeto WorkOS `user_...`) | `@Responsable` | — | Quien aprueba la habilitación |
| Fecha desde la que rige | `@VigenciaDesde` | — | Operaciones |
| Monto de declaración de origen de fondos | `@MontoOrigenFondos` | — | Cumplimiento |
| Habilitar el depósito (global o una agencia piloto) | Solicitud `PAR-EDITAR` por la API (D10), no una variable | Una agencia piloto | Operaciones; aprueba otra persona con `parametros:aprobar` |
| Habilitar el retiro (global o una agencia piloto) | Solicitud `PAR-EDITAR` por la API (D10), no una variable | La misma agencia piloto | Operaciones; aprueba otra persona con `parametros:aprobar` |
| Billetes con serie obligatoria | `@SeriesDenominaciones` | `N'["100.00"]'` | Operaciones y cumplimiento |
| Impacto en E9-09 aceptado | `@ConfirmarImpactoE909` | Solo después de coordinarlo con el responsable de créditos | Créditos |

Mientras E9-09 no reciba las series en el cobro de cuotas en efectivo, un cobro con billetes
de $100 se rechaza (409 `CANCELACION_EFECTIVO_NO_CONFIRMABLE`). Por eso las series exigen
`@ConfirmarImpactoE909 = 1`. Hasta tener esa confirmación, deje `@SeriesDenominaciones = NULL`.

## Notas

- **Variables del App Service:** las variables `CAJA_DEPOSITO_*` y `CAJA_RETIRO_*` ya no
  se leen. Si siguen definidas no causan daño (la configuración ignora variables
  desconocidas) y pueden retirarse.
- **Cómo revertir:** pida por la API un valor `false` desde una fecha nueva (`PAR-EDITAR`),
  o cancele un valor futuro que todavía no rige (`DELETE`, que con D10 responde 202 y crea
  una solicitud `PAR-CANCELAR`). En los dos casos aprueba otra persona. E0-09 cierra el
  valor anterior; no se borra el historial.
- **Valores ya programados:** un valor programado para la misma fecha o una posterior se
  cancela antes desde la administración de parámetros (E0-09; si el parámetro es sensible,
  con aprobación `PAR-CANCELAR`). El script se detiene con el error 57805 si lo encuentra.
- **Límite de efectivo por caja y mínimo de apertura:** no forman parte de este paquete.
  Llegan en un cambio independiente y se administran por la API con aprobación.
