# PAR-I03 · Feriados por ciudad, reglas de calendario y series de índices

PAR-I03 (#865): datos (#866) y cálculo (#867). El cierre va en #868 y las pantallas en #869.

**Aplicarla no cambia ningún cálculo.** Sin reglas cargadas, cada subproducto sigue como hoy:
360 días, meses completos y fechas sin mover. Los créditos ya otorgados no se tocan.

## Tablas

| Tabla | Guarda | Única por entidad y |
|---|---|---|
| `Contabilidad.Feriado` (existente) | Feriados nacionales (sin ciudad) o locales (con ciudad) | nombre, fecha inicial y ciudad |
| `ProductosFinancieros.SubProductoCalendario` | Regla de calendario de un subproducto desde una fecha | subproducto, `VigenciaDesde` y revisión |
| `Parametros.SerieIndice` | Definición de la serie: código, nombre, unidad, periodicidad y fuente | código |
| `Parametros.SerieIndiceValor` | Valor de la serie en una fecha | serie, fecha y revisión |

Las tres nuevas son `Propia`: cada entidad ve y carga lo suyo. Lo que vale para todas va en tablas
`Común`:

| Tabla | Guarda | Única por |
|---|---|---|
| `Contabilidad.FeriadoNacional` | El feriado nacional; cada entidad tiene su copia en `Feriado`, con `IdFeriadoNacional` | nombre y fecha inicial |
| `Parametros.SerieOficial` | Definición de un índice oficial, por ejemplo el IPC del INEC | código |
| `Parametros.SerieOficialValor` | Valor del índice oficial en una fecha | serie, fecha y revisión |

Las escribe solo un administrador de plataforma. Los feriados se detallan en
[E1-11](E1-11-feriados.md).

**Regla del subproducto.** Vale la última con `VigenciaDesde` igual o anterior a la fecha; las
anteriores quedan como historial. No se modifica: para corregir la regla de una fecha se agrega
otra con `Revision` mayor, y vale la más alta.

| Columna | Valores | Sin regla |
|---|---|---|
| `Desplazamiento` | `NINGUNO`, `SIGUIENTE`, `ANTERIOR` | `NINGUNO` |
| `BaseDias` | `360`, `365` | `360` |
| `ConteoMeses` | `COMPLETOS`, `REALES` | `COMPLETOS` |

En créditos la aplicación bloquea la base 365 hasta confirmar la norma que pide 360 (#1586). La
base de datos la admite porque la tabla también sirve a las cuentas.

**Valor de un índice.** No se modifica. Corregirlo agrega otra revisión de la misma fecha con
`Revision` mayor: vale la más alta y las anteriores quedan como historial.

**Feriado local.** Se asocia a la ciudad (`IdCiudad`) y rige para las agencias de esa ciudad
(`Organizacion.Agencia.IdCiudad`). El mismo feriado puede registrarse en varias ciudades. No
marca `FechaContable`, que es una sola por entidad (E4-06).

## Cálculo

`parametros/calendario.py` es el único cálculo de días, vencimientos e intereses de créditos y
cuentas. No lee la base de datos: recibe la regla y los feriados.

| Caso | Resultado |
|---|---|
| USD 1.000 al 10 % por 30 días, base 360 | 8,33 |
| USD 1.000 al 10 % por 30 días, base 365 | 8,22 |

- **Día no hábil:** sábado, domingo, feriado nacional o feriado de la ciudad de la agencia.
- **Mover un vencimiento:** con `SIGUIENTE` o `ANTERIOR`, la cuota que cae en un día no hábil pasa
  al hábil más cercano en ese sentido. Cada cuota se mueve desde su fecha contractual, sin
  arrastrar a las siguientes. No cambian su valor ni los días de interés, y la mora cuenta desde
  la fecha movida.
- **Contar meses:** `COMPLETOS` cuenta 30 días por mes. `REALES` cuenta los días entre fechas
  contractuales.

**Créditos.** La simulación usa la regla vigente del subproducto y los feriados de la agencia de la
sesión. El plan guarda la regla en `reglaCalendario` y la fecha original de cada cuota movida en
`vencimientoOriginal`; los dos campos faltan si rige la regla de siempre. El desembolso y el abono
a capital usan la regla guardada, no la vigente. Con días reales, si la fecha del desembolso cambia
los días de un período, los intereses se recalculan con la misma tasa y el mismo plazo.

| Código | Cuándo |
|---|---|
| 422 `PRIMER_VENCIMIENTO_INVALIDO` | El primer vencimiento no es posterior a la fecha del crédito |
| 422 `PLAN_NO_AMORTIZA` | El interés del primer período supera el valor de la cuota |

**Cuentas.** El devengo diario de ahorros usa la base vigente del subproducto en la fecha de corte.

## Rutas

### Regla del subproducto

| Ruta | Éxito | Qué hace |
|---|---|---|
| `GET /api/v1/productos/subproductos/{id}/regla-calendario` | 200 | Regla vigente, opciones del tipo de producto, historial y solicitud pendiente |
| `PUT /api/v1/productos/subproductos/{id}/regla-calendario` | 202 `idSolicitud` | Pide el cambio; rige cuando otra persona lo aprueba |

**Cuerpo:** `vigenciaDesde`, `desplazamiento`, `baseDias` y `conteoMeses`.

| Producto | Desplazamiento | Base | Meses |
|---|---|---|---|
| Crédito | los tres | 360 | los dos |
| Cuenta | `NINGUNO` | 360 o 365 | `COMPLETOS` |
| Tarjeta e inversión | sin regla por ahora | | |

| Código | Cuándo |
|---|---|
| 422 `PRODUCTO_SIN_CALENDARIO` | El tipo de producto no usa regla |
| 422 `BASE_NO_PERMITIDA` | Base 365 en un crédito |
| 422 `REGLA_NO_APLICA` | Una cuenta con vencimientos movidos o meses reales |
| 422 `VIGENCIA_PASADA` | Empieza antes de hoy o de la fecha contable vigente |
| 422 `SIN_CAMBIOS` | Es la regla que ya rige en esa fecha |
| 503 `REGLAS_CALENDARIO_NO_DISPONIBLES` | Falta la migración |

La fecha y la regla se vuelven a comprobar al aplicar la solicitud. Un producto con reglas
registradas no se borra, solo se desactiva (409 `PRODUCTO_EN_USO`).

### Series de tasas e índices

Leen ADMIN, SUPERVISOR y ASESOR. Escribe ADMIN desde la agencia matriz.

| Ruta | Éxito | Qué hace |
|---|---|---|
| `GET /api/v1/parametros/series-indices` | 200 | Series con su último valor |
| `POST /api/v1/parametros/series-indices` | 201 | Crea una serie |
| `GET /api/v1/parametros/series-indices/{codigo}/valores` | 200 | Valores por página, del más reciente al más antiguo. `historial=true` incluye los corregidos |
| `POST /api/v1/parametros/series-indices/{codigo}/valores` | 200 | Carga de 1 a 400 valores: todos o ninguno |

- Repetir una carga no cambia nada: los valores iguales vuelven en `sinCambios`.
- Si una fecha ya tiene otro valor, la carga se rechaza. Con `corregir: true` se agrega otra
  revisión de esa fecha.
- No se aceptan fechas futuras: un valor registrado se corrige, pero no se retira.
- **Series oficiales:** se crean con `oficial: true`, exigen un administrador de plataforma, también
  para cargar valores, y las leen todas las entidades. La lista trae las oficiales y las propias.
- Un código es de una serie oficial o de series propias, nunca de las dos: el alta se rechaza si ya
  lo usa la otra clase, y en una oficial el mensaje nombra a la cooperativa que lo tiene.

| Código | Cuándo |
|---|---|
| 409 `SERIE_DUPLICADA` | Ya hay una serie con ese código |
| 409 `OTRA_COOPERATIVA_LO_IMPIDE` | El código de la oficial lo usa una serie propia de otra cooperativa; el mensaje la nombra |
| 409 `VALOR_YA_REGISTRADO` | Una fecha ya tiene otro valor y no se pidió corregir |
| 404 `SERIE_NO_ENCONTRADA` | La serie no existe en la entidad |
| 422 `FECHA_REPETIDA` | Dos valores para la misma fecha |
| 422 `FECHA_FUERA_DE_RANGO` | Antes de 1900 o después de hoy |
| 422 `INDICE_NO_POSITIVO` | Un índice en cero o negativo; una tasa sí puede ser negativa |
| 422 `RANGO_INVALIDO` | La consulta termina antes de empezar |
| 403 `SIN_PERMISO` | Escribir una serie oficial sin ser administrador de plataforma |
| 503 `SERIES_NO_DISPONIBLES` | Falta la migración |
| 503 `COOPERATIVAS_NO_DISPONIBLES` | No se pudo leer el registro de cooperativas |

Los feriados locales usan las rutas de [E1-11](E1-11-feriados.md).

**Orden de despliegue.** El código puede llegar antes que la migración: sin las tablas rige la regla
de siempre, la lista de series sale vacía y las escrituras responden 503.

**Auditoría.** Las series registran `PAR_VALOR_REGISTRADO` con los valores de antes y después. La
regla registra `PRD_CONDICION_PROGRAMADA` al aplicarse.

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
- `202612301500_par_i03_marca_feriados` pasa la marca `par_i03_ampliada` de esa unicidad a la tabla:
  el generador de la fase 3 no admite propiedades extendidas en claves ni índices de tablas propias.
  Para volver atrás se revierte antes que `202612281800`.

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

## Migración `202612292000_par_i03_datos_comunes`

- **Va después de desplegar esta versión.** La anterior no conoce el enlace: con la migración
  aplicada no podría registrar un nacional, y al editar o eliminar uno cambiaría solo la copia de su
  cooperativa. El código nuevo sí funciona sin la migración.
- Exige la `202612281800`. Se puede repetir.
- Crea las tres tablas `Común` y el enlace `Feriado.IdFeriadoNacional`. Copia a `FeriadoNacional` los
  nacionales ya cargados y enlaza la copia de cada entidad. No mueve ningún día del calendario.
- Si dos entidades tienen un nacional que se cruza y no coincide, se detiene sin cambiar nada.
- Mientras corre retira el filtro y el bloqueo de `Feriado`, y los repone en la misma transacción,
  igual que la anterior.
- El rol `multientidad_aplicacion` puede leer y agregar en las series, y además modificar y borrar
  en `FeriadoNacional`.
- **Reversión:** quita el enlace y las tablas; los feriados de cada entidad quedan. Se niega si hay
  series oficiales o un nacional sin copia.

**Después de aplicarla:** `scripts/sql/multientidad/verificar_par_i03_comunes.sql`, de solo lectura.
La tercera consulta debe salir vacía: lista los nacionales sin copia, o con una copia distinta, en la
entidad de la sesión.

| Código | Motivo |
|---|---|
| 58071 | No se confirmó la base destino |
| 58072 | Falta la migración anterior o el aislamiento de `Feriado` |
| 58073 | Dos entidades tienen un nacional que se cruza con datos distintos |
| 58074 | La estructura quedó incompleta |
| 58075 | La reversión eliminaría datos |

## Siembra

Los nacionales se copian enlazados. Las series oficiales no se copian: son las mismas para todas.

Una entidad nueva copia de la plantilla las reglas, las series y sus valores. Si la migración o
sus permisos faltan, la siembra omite las tres tablas, lo anota y sigue.

## Prueba en SQL Server

`tests/integration/test_par_i03_migracion_sql.py` (estructura), `test_par_i03_calculo_sql.py`
(regla, feriado de la ciudad y series, con el rol de la aplicación) y `test_par_i03_comunes_sql.py`
(datos comunes con dos entidades) crean y borran su propia base en un SQL Server desechable de
`127.0.0.1`. Variables: `PAR_I03_SQL_LOCAL=1`, `PAR_I03_SQL_PASSWORD` y, si no es
11435, `PAR_I03_SQL_PORT`.
