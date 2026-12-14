SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 58210, N'Confirme la base destino interbancaria.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Catalogo.InstitucionFinanciera', N'U') IS NOT NULL
    IF EXISTS (SELECT 1 FROM Catalogo.InstitucionFinanciera WITH (TABLOCKX, HOLDLOCK))
        THROW 58213, N'El esquema interbancario contiene datos que deben preservarse.', 1;
IF OBJECT_ID(N'Transacciones.LoteInterbancario', N'U') IS NOT NULL
    IF EXISTS (SELECT 1 FROM Transacciones.LoteInterbancario WITH (TABLOCKX, HOLDLOCK))
        THROW 58213, N'El esquema interbancario contiene datos que deben preservarse.', 1;
IF OBJECT_ID(N'Transacciones.OrdenInterbancaria', N'U') IS NOT NULL
    IF EXISTS (SELECT 1 FROM Transacciones.OrdenInterbancaria WITH (TABLOCKX, HOLDLOCK))
        THROW 58213, N'El esquema interbancario contiene datos que deben preservarse.', 1;
IF OBJECT_ID(N'Transacciones.TransferenciaRecibida', N'U') IS NOT NULL
    IF EXISTS (SELECT 1 FROM Transacciones.TransferenciaRecibida WITH (TABLOCKX, HOLDLOCK))
        THROW 58213, N'El esquema interbancario contiene datos que deben preservarse.', 1;
IF OBJECT_ID(N'Transacciones.InterbancariaEvento', N'U') IS NOT NULL
    IF EXISTS (SELECT 1 FROM Transacciones.InterbancariaEvento WITH (TABLOCKX, HOLDLOCK))
        THROW 58213, N'El esquema interbancario contiene datos que deben preservarse.', 1;
IF OBJECT_ID(N'Transacciones.InterbancariaEfecto', N'U') IS NOT NULL
    IF EXISTS (SELECT 1 FROM Transacciones.InterbancariaEfecto WITH (TABLOCKX, HOLDLOCK))
        THROW 58213, N'El esquema interbancario contiene datos que deben preservarse.', 1;
IF OBJECT_ID(N'Transacciones.InterbancariaTrabajo', N'U') IS NOT NULL
    IF EXISTS (SELECT 1 FROM Transacciones.InterbancariaTrabajo WITH (TABLOCKX, HOLDLOCK))
        THROW 58213, N'El esquema interbancario contiene datos que deben preservarse.', 1;
IF OBJECT_ID(N'Transacciones.InterbancariaConfiguracion', N'U') IS NOT NULL
    IF EXISTS (SELECT 1 FROM Transacciones.InterbancariaConfiguracion WITH (TABLOCKX, HOLDLOCK))
        THROW 58213, N'El esquema interbancario contiene datos que deben preservarse.', 1;
DROP TABLE IF EXISTS Transacciones.InterbancariaConfiguracion;
DROP TABLE IF EXISTS Transacciones.InterbancariaTrabajo;
DROP TABLE IF EXISTS Transacciones.InterbancariaEfecto;
DROP TABLE IF EXISTS Transacciones.InterbancariaEvento;
DROP TABLE IF EXISTS Transacciones.TransferenciaRecibida;
DROP TABLE IF EXISTS Transacciones.OrdenInterbancaria;
DROP TABLE IF EXISTS Transacciones.LoteInterbancario;
DROP TABLE IF EXISTS Catalogo.InstitucionFinanciera;
COMMIT TRANSACTION;
