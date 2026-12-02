# E7-09 Cuadre y cierre de caja

La autorización de una diferencia usa AC-01 y selecciona la versión de la plantilla vigente para la fecha contable del cuadre. La plantilla determina las cuentas de cada partida.

## Cuenta de sobrantes

El comentario de Julián Pinto en #457 documenta que el 2 de diciembre de 2026, con autorización de Hugo, trasladó el movimiento `1308` del asiento `20260910-002-000006`. El crédito de USD 10,00 pasó de `2990` a la hoja imputable `299005`, que utiliza la plantilla vigente `CAJA_SOBRANTE`. [Comentario de Julián](https://github.com/hugo-chicaiza/Banking-Platform/issues/457#issuecomment-7359198991)

E7-09 conserva `299005` como hoja imputable mientras no tenga hijas. Las plantillas vigentes `CAJA_SOBRANTE`, `ATM_SOBRANTE`, `BOV_001_AJUSTESOBRANTE_I` y `BOV_002_AJUSTESOBRANTE_I` mantienen su configuración. El movimiento histórico corregido permanece fuera de la migración de E7-09.

**Texto propuesto para #53, pendiente de aprobación**

> Al autorizar un sobrante, AC-01 genera el asiento `CAJA_SOBRANTE` con débito al efectivo de ventanilla (`11010510`) y crédito a Sobrantes de caja (`299005`), según la plantilla vigente.

La propuesta sustituye la referencia a `29900505` en la descripción de la historia. El criterio de faltante conserva el débito a `19902505` y el crédito a `11010510`. [Historia E7-09](https://github.com/hugo-chicaiza/Banking-Platform/issues/53)

## Migración y comprobación

La migración de CooperativaDB `202612031220_e709_devolucion_parcial` guarda las solicitudes de doble custodia, permite devoluciones previas al cuadre, vincula su asiento y actualiza el disparador de totales. También guarda el borrador progresivo del conteo. El sello `202612031200` de la propuesta inicial coincide con la migración de cierre mensual E4-07 ya incorporada a `develop`.

La reversión de E7-09 restaura la definición anterior del disparador y se bloquea cuando existen devoluciones parciales, solicitudes o borradores. En SQL Server local se aplicó primero E4-07. Después se aplicó, revirtió y reaplicó E7-09 y se comprobó que las definiciones del cierre mensual se conservaron. Los escenarios cubren faltante, sobrante, doble custodia, rollback, conteo posterior al corte y cierre con efectivo cero. [Pruebas SQL](../tests/integration/test_e709_sql_local.py)
