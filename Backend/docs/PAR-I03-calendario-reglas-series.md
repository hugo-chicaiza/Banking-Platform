# PAR-I03 · Feriados por ciudad, reglas de calendario y series de índices

Estructura de datos de PAR-I03 (#865), parte 1 (#866). El cálculo va en #867, el cierre en
#868 y las pantallas en #869.

**Aplicarla no cambia ningún cálculo.** Sin reglas cargadas, cada subproducto sigue como hoy:
360 días, meses completos y fechas sin mover. Los créditos ya otorgados no se tocan.

## Tablas

| Tabla | Guarda | Única por entidad y |
|---|---|---|
| `Contabilidad.Feriado` (existente) | Feriados nacionales (sin ciudad) o locales (con ciudad) | nombre, fecha inicial y ciudad |
| `ProductosFinancieros.SubProductoCalendario` | Regla de calendario de un subproducto desde una fecha | subproducto, `VigenciaDesde` y revisión |
| `Parametros.SerieIndice` | Definición de la serie: código, nombre, unidad, periodicidad y fuente | código |
| `Parametros.SerieIndiceValor` | Valor de la serie en una fecha | serie, fecha y revisión |

Las tres nuevas son `Propia`: cada entidad ve y carga lo suyo.

**Regla del subproducto.** Vale la última con `VigenciaDesde` igual o anterior a la fecha; las
anteriores quedan como historial. No se modifica: para corregir la regla de una fecha se agrega
otra con `Revision` mayor, y vale la más alta.

| Columna | Valores | Sin regla |
|---|---|---|
| `Desplazamiento` | `NINGUNO`, `SIGUIENTE`, `ANTERIOR` | `NINGUNO` |
| `BaseDias` | `360`, `365` | `360` |
| `ConteoMeses` | `COMPLETOS`, `REALES` | `COMPLETOS` |

La base 365 en créditos se bloqueará en la aplicación (#867) hasta confirmar la norma que pide
360 (#1586). La base de datos la admite porque la tabla también sirve a las cuentas.

**Valor de un índice.** No se modifica. Corregirlo agrega otra revisión de la misma fecha con
`Revision` mayor: vale la más alta y las anteriores quedan como historial.

**Feriado local.** Se asocia a la ciudad (`IdCiudad`) y rige para las agencias de esa ciudad
(`Organizacion.Agencia.IdCiudad`). El mismo feriado puede registrarse en varias ciudades. No
marca `FechaContable`, que es una sola por entidad (E4-06).

## Migración `202612281800_par_i03_calendario_reglas_series`

- Exige el aislamiento activo en `Contabilidad`, `Parametros` y `ProductosFinancieros`, y la clave
  `(IdSubProducto, IdEntidad)` en `SubProducto`. Se puede repetir.
- `UQ_Feriado_Nombre_Desde` suma `IdCiudad`. Si no la encuentra con sus columnas de siempre, se
  detiene.
- `CK_Feriado_Ambito` queda como «nacional sin ciudad, o local con ciudad». La definición anterior
  se guarda en la propiedad `par_i03_anterior` de la restricción. Si algún feriado no cumple, se
  detiene sin cambiar nada.
- Para revisar los feriados de todas las entidades retira el filtro de `Feriado` y lo repone en la
  misma transacción. Entre tanto la tabla queda bloqueada: ninguna otra sesión puede leerla.
- El rol `multientidad_aplicacion`, si existe, recibe `SELECT` e `INSERT` en las tres tablas. No
  puede modificar ni borrar el historial.
- **Reversión:** devuelve las dos restricciones de `Feriado` y quita las tablas. Se niega si hay
  reglas, series o feriados que la estructura anterior no admite.

**Antes y después de aplicarla:** `scripts/sql/multientidad/verificar_par_i03.sql`, de solo lectura.
La segunda consulta muestra las dos restricciones de `Feriado`, cuya definición no está en el
repositorio.

## Errores de la migración

| Código | Motivo |
|---|---|
| 57971 | No se confirmó la base destino |
| 57972 | Falta el aislamiento activo en un esquema o el filtro de `Feriado` |
| 57973 | `SubProducto` no tiene la clave con `IdEntidad` |
| 57974 | Una restricción de `Feriado` falta o no es la esperada |
| 57975 | Hay feriados que no son ni nacionales ni locales |
| 57976 | La estructura quedó incompleta o sin aislamiento |
| 57977 | La reversión eliminaría datos |

## Siembra

Una entidad nueva copia de la plantilla las reglas, las series y sus valores. Si la migración o
sus permisos faltan, la siembra omite las tres tablas, lo anota y sigue.

## Prueba en SQL Server

`tests/integration/test_par_i03_migracion_sql.py` crea y borra su propia base en un SQL Server
desechable de `127.0.0.1`. Variables: `PAR_I03_SQL_LOCAL=1`, `PAR_I03_SQL_PASSWORD` y, si no es
11435, `PAR_I03_SQL_PORT`.
