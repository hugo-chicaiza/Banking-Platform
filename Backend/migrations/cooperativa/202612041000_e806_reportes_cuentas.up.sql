/* E8-06 · Parámetros de inmovilización y reportes CTA-01 y CTA-02 (CooperativaDB). Aditiva; requiere E8-03.
   CTA-01 usa los mismos roles que hoy consultan movimientos de cuentas; CTA-02 usa los de contabilidad/supervisión. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57910,'Falta confirmar la base destino de E8-06.',1;
IF DB_NAME()<>N'CooperativaDB' THROW 57910,'La migracion requiere CooperativaDB.',1;
BEGIN TRANSACTION;
 INSERT Parametros.Parametro(Clave,Modulo,Descripcion,TipoDato,Unidad,ValorMinimo,EsSensible)
 SELECT s.Clave,'Cuentas',s.Descripcion,s.TipoDato,s.Unidad,s.ValorMinimo,1
 FROM (VALUES
  ('CTA_INMOVILIZADA_ANIOS_BAJO',N'Años sin movimientos de cliente para considerar inmovilizado un saldo bajo','Entero','años',1),
  ('CTA_INMOVILIZADA_ANIOS_ALTO',N'Años sin movimientos de cliente para considerar inmovilizado un saldo alto','Entero','años',1),
  ('CTA_INMOVILIZADA_PORCENTAJE_SBU',N'Porcentaje del SBU que delimita el tramo bajo de saldos inmovilizados','Decimal','porcentaje',1),
  ('SBU_VALOR',N'Salario Básico Unificado vigente para cálculo de umbrales','Decimal','USD',1)
 ) AS s(Clave,Descripcion,TipoDato,Unidad,ValorMinimo)
 WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro p WITH (UPDLOCK,HOLDLOCK) WHERE p.Clave=s.Clave);

 INSERT Parametros.ParametroValor(IdParametro,Valor,VigenciaDesde,CreadoPor)
 SELECT p.IdParametro,s.Valor,'20260101',NULL
 FROM (VALUES
  ('CTA_INMOVILIZADA_ANIOS_BAJO','5'),
  ('CTA_INMOVILIZADA_ANIOS_ALTO','10'),
  ('CTA_INMOVILIZADA_PORCENTAJE_SBU','25'),
  ('SBU_VALOR','500')
 ) AS s(Clave,Valor)
 JOIN Parametros.Parametro p ON p.Clave=s.Clave
 WHERE NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WITH (UPDLOCK,HOLDLOCK) WHERE v.IdParametro=p.IdParametro);

 INSERT Reportes.Definicion(Codigo,Nombre,Modulo,Roles,RangoMaximoDias,FilasMaximas,Formatos)
 SELECT s.Codigo,s.Nombre,'cuentas',s.Roles,s.Dias,s.Filas,'CSV,PDF'
 FROM (VALUES
  ('CTA-01',N'Estado de cuenta','ASESOR,CAJERO,SUPERVISOR,ADMIN,CUMPLIMIENTO',366,50000),
  ('CTA-02',N'Saldos inmovilizados','CONTADOR,AUDITOR,ADMIN,SUPERVISOR',366,50000)
 ) AS s(Codigo,Nombre,Roles,Dias,Filas)
 WHERE NOT EXISTS (SELECT 1 FROM Reportes.Definicion d WITH (UPDLOCK,HOLDLOCK) WHERE d.Codigo=s.Codigo);
COMMIT TRANSACTION;
