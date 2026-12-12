/* E7-10 · Aporte a certificados y pago de su redención en ventanilla.
   - FUNCION_CAJA_APORTE y FUNCION_CAJA_PAGO_REDENCION se crean APAGADAS ('false'), como
     FUNCION_CAJA_DEPOSITO: crear la bandera no habilita la ruta. Encenderlas exige las filas
     VENT (scripts/sql/e7/configurar_e710_aportes.sql), las plantillas APORTE_CERTIFICADO y
     APORTE_REDENCION_CAJA aprobadas (E4-03) y el subproducto APO001-STD; ver
     docs/E7-10-aporte-ventanilla.md.
   - Caja.trg_CuadreCaja_Totales cuenta el efectivo del aporte (Aporte_Certificado) con los
     depósitos y el de la redención pagada en caja (Redencion_Certificado) con los retiros,
     igual que caja.repository.calcular_totales. Se reemplaza solo el fragmento esperado
     de la versión E7-09; si el disparador difiere, la migración se detiene.
   Idempotente. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57910, N'Confirme la base destino del aporte en ventanilla E7-10.', 1;

IF NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion
               WHERE CodigoTipo = 'Aporte_Certificado' AND Naturaleza = 'C')
   OR NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion
                  WHERE CodigoTipo = 'Redencion_Certificado' AND Naturaleza = 'D')
    THROW 57910, N'Faltan los tipos de E6-09 (202612081200_e609_aportes).', 1;

BEGIN TRANSACTION;
INSERT Parametros.Parametro (Clave, Modulo, Descripcion, TipoDato, EsSensible, AdmiteAgencia)
SELECT b.Clave, 'Caja', b.Descripcion, 'Booleano', 0, 1
FROM (VALUES
    ('FUNCION_CAJA_APORTE', N'Aporte a certificados en ventanilla (E7-10)'),
    ('FUNCION_CAJA_PAGO_REDENCION', N'Pago de redención de certificados en ventanilla (E7-10)')
) AS b (Clave, Descripcion)
WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro p WITH (UPDLOCK, HOLDLOCK)
                  WHERE p.Clave = b.Clave);
INSERT Parametros.ParametroValor (IdParametro, Valor, VigenciaDesde, CreadoPor)
SELECT p.IdParametro, 'false', '20260101', NULL
FROM Parametros.Parametro p
WHERE p.Clave IN ('FUNCION_CAJA_APORTE', 'FUNCION_CAJA_PAGO_REDENCION')
  AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v WITH (UPDLOCK, HOLDLOCK)
                  WHERE v.IdParametro = p.IdParametro);

DECLARE @disparador nvarchar(max) = OBJECT_DEFINITION(OBJECT_ID(N'Caja.trg_CuadreCaja_Totales', N'TR'));
DECLARE @cabecera int = CHARINDEX(N'TRIGGER Caja.trg_CuadreCaja_Totales', @disparador);
DECLARE @depAntes nvarchar(200) = N'WHEN t.TipoTransaccion = ''Deposito''';
DECLARE @depDespues nvarchar(200) = N'WHEN t.TipoTransaccion IN (''Deposito'', ''Aporte_Certificado'')';
DECLARE @retAntes nvarchar(200) = N'WHEN t.TipoTransaccion = ''Retiro''';
DECLARE @retDespues nvarchar(200) = N'WHEN t.TipoTransaccion IN (''Retiro'', ''Redencion_Certificado'')';

IF CHARINDEX(@depDespues, @disparador) > 0 AND CHARINDEX(@retDespues, @disparador) > 0
BEGIN
    COMMIT;
    RETURN;
END;
IF @disparador IS NULL OR @cabecera = 0
   OR CHARINDEX(@depAntes, @disparador) = 0 OR CHARINDEX(@retAntes, @disparador) = 0
   OR CHARINDEX(@depAntes, @disparador, CHARINDEX(@depAntes, @disparador) + LEN(@depAntes)) > 0
   OR CHARINDEX(@retAntes, @disparador, CHARINDEX(@retAntes, @disparador) + LEN(@retAntes)) > 0
    THROW 57910, N'El disparador del cuadre no coincide con la versión esperada de E7-09.', 1;

SET @disparador = REPLACE(REPLACE(@disparador, @depAntes, @depDespues), @retAntes, @retDespues);
SET @disparador = N'CREATE OR ALTER ' + SUBSTRING(@disparador, @cabecera, LEN(@disparador));
EXEC sys.sp_executesql @disparador;
COMMIT;
