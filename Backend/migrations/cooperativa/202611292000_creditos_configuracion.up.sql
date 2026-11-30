SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57531, 'Falta confirmar la base destino de E9-01.', 1;

BEGIN TRANSACTION;

CREATE TABLE Credito.Configuracion (
    IdConfiguracion int IDENTITY(1,1) NOT NULL CONSTRAINT PK_CreditoConfiguracion PRIMARY KEY,
    Clase varchar(15) NOT NULL CONSTRAINT CK_CreditoConfiguracion_Clase
        CHECK (Clase IN ('tasas','seguros','impuestos','condiciones','niveles','categorias','recargos','bandas')),
    Alcance int NOT NULL,
    VigenciaDesde date NOT NULL,
    VigenciaHasta date NULL,
    Filas nvarchar(max) NOT NULL CONSTRAINT CK_CreditoConfiguracion_Filas CHECK (ISJSON(Filas, ARRAY)=1),
    PorConfirmar bit NOT NULL,
    IdSolicitud bigint NULL,
    CreadoPor varchar(64) NULL,
    FechaCreacion datetime2 NOT NULL CONSTRAINT DF_CreditoConfiguracion_Creacion DEFAULT SYSUTCDATETIME(),
    CONSTRAINT UQ_CreditoConfiguracion_Alcance UNIQUE (Clase, Alcance, VigenciaDesde),
    CONSTRAINT CK_CreditoConfiguracion_Alcance
        CHECK (Alcance >= 0 AND (Alcance > 0 OR Clase NOT IN ('tasas','seguros','impuestos','condiciones'))),
    CONSTRAINT CK_CreditoConfiguracion_Fechas CHECK (VigenciaHasta >= VigenciaDesde)
);
CREATE UNIQUE INDEX UX_CreditoConfiguracion_Solicitud ON Credito.Configuracion (IdSolicitud)
    WHERE IdSolicitud IS NOT NULL;

-- Referencias de trabajo. Los porcentajes y cortes de ejemplo requieren aprobación institucional.
INSERT Credito.Configuracion (Clase, Alcance, VigenciaDesde, Filas, PorConfirmar)
VALUES
    ('niveles',0,'20000101',N'[{"montoDesde":"0","montoHasta":"10000","nivelJerarquiaMinimo":1,"aprobacionesRequeridas":1},{"montoDesde":"10000.01","montoHasta":null,"nivelJerarquiaMinimo":2,"aprobacionesRequeridas":2}]',1),
    ('categorias',0,'20000101',N'[{"diasDesde":0,"diasHasta":30,"categoria":"A","porcentajeProvision":"1"},{"diasDesde":31,"diasHasta":null,"categoria":"B","porcentajeProvision":"5"}]',1),
    ('recargos',0,'20000101',N'[{"diasDesde":1,"diasHasta":null,"recargoSobreTasa":"0"}]',1),
    ('bandas',0,'20000101',N'[{"estadoCartera":"PorVencer","diasDesde":1,"diasHasta":30,"nombre":"De 1 a 30 días"},{"estadoCartera":"PorVencer","diasDesde":31,"diasHasta":90,"nombre":"De 31 a 90 días"},{"estadoCartera":"PorVencer","diasDesde":91,"diasHasta":180,"nombre":"De 91 a 180 días"},{"estadoCartera":"PorVencer","diasDesde":181,"diasHasta":360,"nombre":"De 181 a 360 días"},{"estadoCartera":"PorVencer","diasDesde":361,"diasHasta":null,"nombre":"Más de 360 días"},{"estadoCartera":"NoDevenga","diasDesde":1,"diasHasta":null,"nombre":"Cartera que no devenga"},{"estadoCartera":"Vencida","diasDesde":1,"diasHasta":180,"nombre":"De 1 a 180 días"},{"estadoCartera":"Vencida","diasDesde":181,"diasHasta":270,"nombre":"De 181 a 270 días"},{"estadoCartera":"Vencida","diasDesde":271,"diasHasta":null,"nombre":"Más de 270 días"}]',1);
GO
CREATE FUNCTION Credito.fn_ConfiguracionVigente(@Clase varchar(15), @Alcance int, @Fecha date)
RETURNS TABLE AS RETURN (
    SELECT TOP (1) IdConfiguracion, Clase, Alcance, VigenciaDesde, VigenciaHasta,
                   Filas, PorConfirmar, IdSolicitud
    FROM Credito.Configuracion
    WHERE Clase=@Clase AND Alcance IN (@Alcance,0)
      AND VigenciaDesde<=@Fecha AND (VigenciaHasta IS NULL OR VigenciaHasta>=@Fecha)
    ORDER BY Alcance DESC, VigenciaDesde DESC
);
GO
CREATE FUNCTION Credito.fn_TasasConfiguradas(@IdSubProducto int, @Fecha date)
RETURNS TABLE AS RETURN (
    SELECT t.MontoMinimo, t.MontoMaximo, t.PlazoMinimoMeses, t.PlazoMaximoMeses, t.TasaNominalAnual
    FROM Credito.fn_ConfiguracionVigente('tasas', @IdSubProducto, @Fecha) c
    CROSS APPLY OPENJSON(c.Filas) WITH (
        MontoMinimo decimal(18,2) '$.montoMinimo',
        MontoMaximo decimal(18,2) '$.montoMaximo',
        PlazoMinimoMeses smallint '$.plazoMinimoMeses',
        PlazoMaximoMeses smallint '$.plazoMaximoMeses',
        TasaNominalAnual decimal(6,4) '$.tasaNominalAnual'
    ) t
);
GO
CREATE FUNCTION Credito.fn_PoliticaVigente(@Fecha date)
RETURNS TABLE AS RETURN (
    SELECT SUBSTRING(p.Clave,5,60) AS Clave, TRY_CONVERT(decimal(18,6),v.Valor) AS Valor
    FROM Parametros.Parametro p
    JOIN Parametros.ParametroValor v ON v.IdParametro=p.IdParametro
    WHERE p.Modulo='Creditos' AND p.Estado='A' AND v.Estado='A' AND v.IdAgencia IS NULL
      AND v.VigenciaDesde<=@Fecha AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta>=@Fecha)
);
GO
-- El sistema de parámetros usa cierre inclusivo; el evaluador anterior usaba fin exclusivo.
-- La última fila iniciada gana en cada fecha, incluso cuando hay históricos solapados.
DECLARE @Origen TABLE (
    Clave varchar(60) COLLATE Latin1_General_100_BIN2 NOT NULL,
    Unidad varchar(15) NOT NULL,
    Descripcion nvarchar(250) NOT NULL,
    Valor decimal(18,6) NOT NULL,
    Desde date NOT NULL,
    Hasta date NULL,
    Id int NOT NULL
);
INSERT @Origen (Clave,Unidad,Descripcion,Valor,Desde,Hasta,Id)
SELECT 'CRE_'+Clave, Unidad, COALESCE(NULLIF(Descripcion,''),Clave), Valor,
       VigenciaDesde,VigenciaHasta,IdParametro
FROM Credito.ParametroPolitica
WHERE Estado='Activo' AND (VigenciaHasta IS NULL OR VigenciaDesde<VigenciaHasta);

INSERT Parametros.Parametro (Clave,Modulo,Descripcion,TipoDato,Unidad,ValorMinimo,ValorMaximo,EsSensible)
SELECT Clave,'Creditos',MAX(Descripcion),
       CASE WHEN MAX(Unidad) IN ('Score','Dias','Anios','Meses')
                 AND MAX(ABS(Valor-FLOOR(Valor)))=0 THEN 'Entero' ELSE 'Decimal' END,
       MAX(Unidad),0,
       CASE WHEN MAX(Unidad)='Porcentaje' OR Clave LIKE 'CRE[_]TASA[_]MAXIMA[_]%' THEN 100 END,1
FROM @Origen o
WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro p WHERE p.Clave=o.Clave)
GROUP BY Clave;

IF EXISTS (
    SELECT 1 FROM @Origen o JOIN Parametros.Parametro p ON p.Clave=o.Clave
    WHERE p.Modulo<>'Creditos' OR p.EsSensible=0 OR p.AdmiteAgencia=1
)
    THROW 57531, 'Hay claves de política de crédito incompatibles en Parametros.', 1;

-- Reconstruir la política por fechas de cambio, incluidos los retornos a una fila
-- anterior cuando vence una excepción con fin explícito.
WITH cortes AS (
    SELECT Clave, Desde AS Dia FROM @Origen
    UNION SELECT Clave, Hasta FROM @Origen WHERE Hasta IS NOT NULL
), periodos AS (
    SELECT Clave,Dia,LEAD(Dia) OVER (PARTITION BY Clave ORDER BY Dia) AS Siguiente
    FROM cortes
)
INSERT Parametros.ParametroValor (IdParametro,Valor,VigenciaDesde,VigenciaHasta)
SELECT p.IdParametro,
       CASE WHEN p.TipoDato='Entero' THEN CONVERT(varchar(50),CONVERT(bigint,o.Valor))
            ELSE CONVERT(varchar(50),o.Valor) END,
       d.Dia, DATEADD(day,-1,d.Siguiente)
FROM periodos d
JOIN Parametros.Parametro p ON p.Clave=d.Clave
CROSS APPLY (
    SELECT TOP (1) Valor FROM @Origen o
    WHERE o.Clave=d.Clave AND o.Desde<=d.Dia AND (o.Hasta IS NULL OR o.Hasta>d.Dia)
    ORDER BY o.Desde DESC,o.Id DESC
) o
WHERE NOT EXISTS (
    SELECT 1 FROM Parametros.ParametroValor v WHERE v.IdParametro=p.IdParametro
        AND v.IdAgencia IS NULL AND v.VigenciaDesde=d.Dia
);

INSERT Parametros.Parametro (Clave,Modulo,Descripcion,TipoDato,Unidad,ValorMinimo,ValorMaximo,EsSensible)
SELECT p.Clave,'Creditos',p.Descripcion,p.Tipo,p.Unidad,0,p.Maximo,1
FROM (VALUES
    ('CRE_EDAD_MINIMA',N'Edad mínima para crédito','Entero','Anios',125),
    ('CRE_SCORE_MINIMO',N'Puntaje mínimo de buró','Entero','Score',NULL),
    ('CRE_CUOTA_INGRESO_MAX',N'Porcentaje máximo de la capacidad de pago','Decimal','Porcentaje',100),
    ('CRE_MONTO_REVISION_MANUAL',N'Monto desde el que se requiere revisión manual','Decimal','Monto',NULL),
    ('CRE_VIGENCIA_APROBACION',N'Vigencia de una solicitud aprobada','Entero','Dias',NULL)
) p (Clave,Descripcion,Tipo,Unidad,Maximo)
WHERE NOT EXISTS (SELECT 1 FROM Parametros.Parametro v WHERE v.Clave=p.Clave COLLATE Latin1_General_100_BIN2);

INSERT Parametros.Parametro (Clave,Modulo,Descripcion,TipoDato,Unidad,ValorMinimo,ValorMaximo,EsSensible)
SELECT 'CRE_TASA_MAXIMA_'+s.Codigo,'Creditos',N'Tasa máxima del segmento '+s.Nombre,
       'Decimal','Porcentaje',0,100,1
FROM Credito.SegmentoCredito s
WHERE NOT EXISTS (
    SELECT 1 FROM Parametros.Parametro p
    WHERE p.Clave=('CRE_TASA_MAXIMA_'+s.Codigo) COLLATE Latin1_General_100_BIN2
);
GO
CREATE TRIGGER Credito.trg_ParametroPolitica_SoloLectura ON Credito.ParametroPolitica
AFTER INSERT, UPDATE, DELETE AS
BEGIN
    SET NOCOUNT ON;
    THROW 57531, 'La política de crédito se mantiene en Parametros.', 1;
END;
GO
COMMIT TRANSACTION;
