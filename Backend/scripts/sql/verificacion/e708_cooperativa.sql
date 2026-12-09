/* CooperativaDB · verificar inventario y reversos antes de activar la bandera. */
SELECT OBJECT_ID(N'Caja.InventarioJornada',N'U') AS InventarioJornada,
       OBJECT_ID(N'Caja.MovimientoCajaDenominacion',N'U') AS MovimientoCajaDenominacion;

SELECT Codigo,Naturaleza,Estado
FROM Caja.TipoMovimientoCaja
WHERE Codigo IN ('REVERSO_DEPOSITO','REVERSO_RETIRO');

SELECT p.Clave,v.Valor,v.VigenciaDesde,v.VigenciaHasta
FROM Parametros.Parametro AS p
JOIN Parametros.ParametroValor AS v ON v.IdParametro=p.IdParametro
WHERE p.Clave='FUNCION_TRANSACCION_REVERSO';

SELECT name,is_unique,is_disabled,filter_definition
FROM sys.indexes
WHERE object_id=OBJECT_ID(N'Transacciones.Transaccion')
  AND name IN ('UX_Transaccion_UnReverso','UX_E706_TransaccionSolicitud');

SELECT name,definition,is_not_trusted
FROM sys.check_constraints
WHERE parent_object_id=OBJECT_ID(N'Cuentas.CuentaEvento')
  AND name='CK_CuentaEvento_Tipo';
