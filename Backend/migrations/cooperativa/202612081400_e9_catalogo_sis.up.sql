/* E9-08 / E9-09 · Desembolso y pago de crédito en el canal SIS.
   Valores acordados: docs/e9-catalogo-sis.md. Las filas nacen con Permitido = 0.

   CodigoTipoAsiento guarda el código que el productor SIS usa como plantilla contable:
   desembolso_sis.py exige CREDITO_DESEMBOLSO_CUENTA (tipo de asiento CREDITO_DESEMBOLSO).
   En el pago, la plantilla y el tipo de asiento se llaman igual: CREDITO_PAGO.

   Repetible: una fila compatible se conserva, incluido su Permitido. Una distinta detiene todo. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57960,N'Confirme la base destino del catálogo SIS de créditos.',1;
IF OBJECT_ID(N'Transacciones.TipoTransaccionCanal',N'U') IS NULL
   OR COL_LENGTH(N'Transacciones.TipoTransaccionCanal',N'PrefijoComprobante') IS NULL
    THROW 57960,N'Faltan las migraciones E7-01 (202612011400 y 202612021100).',1;

BEGIN TRANSACTION;

DECLARE @sis int=(
    SELECT IdCanal FROM Canal.Canal WITH (UPDLOCK,HOLDLOCK)
    WHERE CodigoCanal='SIS' AND Estado='A' AND RequiereJornadaCaja=0
      AND RequiereTarjeta=0 AND RequierePin=0 AND RequiereTerminal=0);
IF @sis IS NULL
    THROW 57960,N'Falta el canal SIS activo y sin requisitos de jornada, tarjeta, PIN o terminal.',1;

DECLARE @esperado TABLE (
    Tipo varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL PRIMARY KEY,
    Naturaleza char(1) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
    Procesamiento varchar(6) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
    Prefijo varchar(3) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
    Plantilla varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
    TipoAsiento varchar(30) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL
);
INSERT @esperado (Tipo,Naturaleza,Procesamiento,Prefijo,Plantilla,TipoAsiento)
VALUES ('Desembolso_Credito','C','280000','DES','CREDITO_DESEMBOLSO_CUENTA','CREDITO_DESEMBOLSO'),
       ('Pago_Credito','D','500000','PCR','CREDITO_PAGO','CREDITO_PAGO');

IF EXISTS (
    SELECT 1 FROM @esperado e
    WHERE NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion t
                      WHERE t.CodigoTipo=e.Tipo AND t.Naturaleza=e.Naturaleza
                        AND t.AfectaSaldo=1 AND t.Estado='A')
)
    THROW 57960,N'Falta un tipo de transacción de crédito o su naturaleza es incompatible.',1;

-- La plantilla debe existir, estar activa y pertenecer a su tipo de asiento. Solo se lee.
IF EXISTS (
    SELECT 1 FROM @esperado e
    WHERE NOT EXISTS (
        SELECT 1 FROM Contabilidad.PlantillaAsiento p
        JOIN Contabilidad.TiposAsiento a ON a.IdTipoAsiento=p.IdTipoAsiento
        WHERE p.CodigoPlantilla=e.Plantilla AND p.Estado=1
          AND a.Codigo=e.TipoAsiento AND a.Estado='A' AND a.EsManual=0)
)
    THROW 57960,N'Falta una plantilla de crédito activa o no corresponde a su tipo de asiento.',1;

IF EXISTS (
    SELECT 1 FROM @esperado e
    JOIN Transacciones.TipoTransaccionCanal t WITH (UPDLOCK,HOLDLOCK)
      ON t.IdCanal=@sis AND t.CodigoTipo=e.Tipo
    WHERE t.CodigoProcesamiento<>e.Procesamiento OR t.CodigoTipoAsiento<>e.Plantilla
       OR t.CodigoMovimientoCaja IS NOT NULL
       OR t.PrefijoComprobante IS NULL OR t.PrefijoComprobante<>e.Prefijo
)
    THROW 57960,N'Ya existe una configuración SIS de crédito distinta de la acordada.',1;

-- Los códigos de procesamiento pueden repetirse; estos prefijos identifican a la operación.
IF EXISTS (
    SELECT 1 FROM @esperado e
    JOIN Transacciones.TipoTransaccionCanal t WITH (UPDLOCK,HOLDLOCK)
      ON t.PrefijoComprobante=e.Prefijo AND t.CodigoTipo<>e.Tipo
)
    THROW 57960,N'Otra operación ya usa el prefijo DES o PCR.',1;

INSERT Transacciones.TipoTransaccionCanal
    (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,CodigoTipoAsiento,CodigoMovimientoCaja,PrefijoComprobante)
SELECT e.Tipo,@sis,0,e.Procesamiento,e.Plantilla,NULL,e.Prefijo
FROM @esperado e
WHERE NOT EXISTS (
    SELECT 1 FROM Transacciones.TipoTransaccionCanal t WITH (UPDLOCK,HOLDLOCK)
    WHERE t.IdCanal=@sis AND t.CodigoTipo=e.Tipo);

COMMIT TRANSACTION;
