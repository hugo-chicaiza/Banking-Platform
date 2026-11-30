# E9-01 | Configuración de productos de crédito

La pantalla Créditos consulta y programa por modelo comercial las tasas, seguros,
impuestos y condiciones. Los niveles de aprobación, categorías de riesgo, recargos y
bandas admiten alcance general y una versión específica por tipo de crédito.

`PUT /api/v1/creditos/configuracion/{clase}?alcance=...` devuelve 202 con la solicitud.
Las versiones se publican al aplicar la aprobación. Cada conjunto nuevo cierra el
anterior al día previo a su inicio. Una segunda propuesta para el mismo conjunto en
curso se resuelve en la bandeja de aprobaciones. Los parámetros de política se editan
mediante CRE-27 o el mantenimiento de Parámetros y usan la aprobación PAR-EDITAR.
CRE-26 admite consulta por fecha.

La configuración aprobada por modelo rige en CRE-01, CRE-02 y el evaluador, según
corresponda. Para las fechas y modelos anteriores a una configuración propia se
consultan las tasas vinculadas y los rubros del tipo de crédito. Los módulos
consumidores pueden leer las versiones de los catálogos en
`Credito.fn_ConfiguracionVigente(clase, alcance, fecha)`. Las semillas marcadas
`PorConfirmar` son ejemplos pendientes de aprobación institucional.

## Dependencias y orden de despliegue

- E3-01 aporta productos y subproductos. E1-10 aporta parámetros tipados y la cola
  PAR-EDITAR. La fecha operativa se resuelve con el calendario contable.
- En CooperativaDB deben existir la configuración contable de rubros, el catálogo
  de segmentos y la revisión del evaluador de tasas por tramo del 29 de noviembre.
  Aplicar `202611292000_creditos_configuracion` y luego
  `202611292001_creditos_evaluacion`.
- Aplicar `202611292000_creditos_aprobacion` en SeguridadDB antes de habilitar la
  pantalla. ADMIN propone con `prd-condicion` y la aprobación requiere
  `productos:aprobar` para configuración o `parametros:aprobar` para política.
- Confirmar los topes por segmento y los valores de ejemplo desde los parámetros
  y catálogos aprobados. Se conserva el tope anterior por tipo como respaldo
  cuando existe. Los segmentos sin tope con vigencia requieren que se programe uno.

La prueba `test_e901_sql_local.py` aplica las migraciones en una base desechable y
verifica la evaluación histórica y el cambio de tasas al comenzar una vigencia.
