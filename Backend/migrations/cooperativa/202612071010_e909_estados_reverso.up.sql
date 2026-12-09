SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57750, 'Confirme CooperativaDB para los estados de reverso E9-09.', 1;
IF OBJECT_ID(N'Credito.CreditoCuotaPagoReverso', N'U') IS NULL
    THROW 57750, 'Aplique primero 202612031800_e909_pagos.', 1;

BEGIN TRANSACTION;
IF COL_LENGTH(N'Credito.CreditoCuotaPago', N'EstadoCuotaAnterior') IS NULL
    ALTER TABLE Credito.CreditoCuotaPago ADD EstadoCuotaAnterior varchar(12) NULL;
IF COL_LENGTH(N'Credito.CreditoCuotaPago', N'EstadoCreditoAnterior') IS NULL
    ALTER TABLE Credito.CreditoCuotaPago ADD EstadoCreditoAnterior varchar(12) NULL;
COMMIT TRANSACTION;
