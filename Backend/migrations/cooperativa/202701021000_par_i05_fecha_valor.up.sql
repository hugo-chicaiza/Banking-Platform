-- multientidad: una-vez
/* PAR-I05 (#876): fecha valor de los reversos y correccion del interes de ahorros desde
   ese dia. Los dias ya devengados (Cuentas.InteresDevengado) no se modifican: la
   diferencia queda aparte, con su asiento en la fecha contable del reverso. Repetible.
   Reversion: .down.sql. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'') <> DB_NAME()
    THROW 58730, N'Confirme CooperativaDB como destino.', 1;
IF (SELECT COUNT(*) FROM sys.security_policies
    WHERE object_id IN (OBJECT_ID(N'Aislamiento.Entidad_Transacciones'),
                        OBJECT_ID(N'Aislamiento.Entidad_Cuentas')) AND is_enabled=1)<>2
    THROW 58731, N'Se requieren las politicas de aislamiento activas de Transacciones y Cuentas.', 1;

BEGIN TRY
BEGIN TRANSACTION;

-- Solo los reversos con una fecha valor anterior a su fecha contable.
IF OBJECT_ID(N'Transacciones.ReversoFechaValor',N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.ReversoFechaValor (
        IdEntidad smallint NOT NULL CONSTRAINT DF_ReversoFechaValor_IdEntidad
            DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        IdTransaccion bigint NOT NULL,
        FechaValor date NOT NULL,
        CONSTRAINT PK_ReversoFechaValor PRIMARY KEY (IdEntidad,IdTransaccion),
        CONSTRAINT FK_ReversoFechaValor_Transaccion FOREIGN KEY (IdEntidad,IdTransaccion)
            REFERENCES Transacciones.Transaccion(IdEntidad,IdTransaccion)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Transacciones',
        @level1type=N'TABLE', @level1name=N'ReversoFechaValor';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Transacciones
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Transacciones.ReversoFechaValor,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Transacciones.ReversoFechaValor;');
END;

-- Diferencia total por reverso, cuenta y auxiliar. Fecha es el ultimo dia corregido.
IF OBJECT_ID(N'Cuentas.InteresAjuste',N'U') IS NULL
BEGIN
    CREATE TABLE Cuentas.InteresAjuste (
        IdEntidad smallint NOT NULL CONSTRAINT DF_InteresAjuste_IdEntidad
            DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        IdTransaccion bigint NOT NULL,
        IdCuenta int NOT NULL,
        IdPasivo int NOT NULL,
        Fecha date NOT NULL,
        Interes decimal(24,6) NOT NULL,
        Contabilizado decimal(18,2) NOT NULL,
        IdAsiento int NULL,
        CONSTRAINT PK_InteresAjuste PRIMARY KEY (IdEntidad,IdTransaccion,IdCuenta,IdPasivo),
        CONSTRAINT FK_InteresAjuste_Reverso FOREIGN KEY (IdEntidad,IdTransaccion)
            REFERENCES Transacciones.ReversoFechaValor(IdEntidad,IdTransaccion),
        CONSTRAINT FK_InteresAjuste_Cuenta FOREIGN KEY (IdEntidad,IdCuenta)
            REFERENCES Cuentas.Cuenta(IdEntidad,IdCuenta),
        CONSTRAINT FK_InteresAjuste_Pasivo FOREIGN KEY (IdEntidad,IdPasivo)
            REFERENCES Contabilidad.CuentasContables(IdEntidad,IdCuentaContable),
        CONSTRAINT FK_InteresAjuste_Asiento FOREIGN KEY (IdEntidad,IdAsiento)
            REFERENCES Contabilidad.AsientoContable(IdEntidad,IdAsientoContable),
        CONSTRAINT CK_InteresAjuste_Asiento CHECK (Contabilizado=0 OR IdAsiento IS NOT NULL)
    );
    CREATE INDEX IX_InteresAjuste_Cuenta ON Cuentas.InteresAjuste(IdEntidad,IdCuenta,Fecha)
        INCLUDE (Interes,Contabilizado);
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Cuentas',
        @level1type=N'TABLE', @level1name=N'InteresAjuste';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Cuentas
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Cuentas.InteresAjuste,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Cuentas.InteresAjuste;');
END;

-- Con que saldo y tasa se recalculo cada dia.
IF OBJECT_ID(N'Cuentas.InteresAjusteDia',N'U') IS NULL
BEGIN
    CREATE TABLE Cuentas.InteresAjusteDia (
        IdEntidad smallint NOT NULL CONSTRAINT DF_InteresAjusteDia_IdEntidad
            DEFAULT (CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
        IdTransaccion bigint NOT NULL,
        IdCuenta int NOT NULL,
        Fecha date NOT NULL,
        IdPasivo int NOT NULL,
        SaldoBase decimal(18,2) NOT NULL,
        Tasa decimal(7,4) NOT NULL,
        InteresAnterior decimal(24,6) NOT NULL,
        InteresCorregido decimal(24,6) NOT NULL,
        CONSTRAINT PK_InteresAjusteDia PRIMARY KEY (IdEntidad,IdCuenta,Fecha,IdTransaccion),
        CONSTRAINT FK_InteresAjusteDia_Ajuste FOREIGN KEY (IdEntidad,IdTransaccion,IdCuenta,IdPasivo)
            REFERENCES Cuentas.InteresAjuste(IdEntidad,IdTransaccion,IdCuenta,IdPasivo),
        CONSTRAINT FK_InteresAjusteDia_Dia FOREIGN KEY (IdEntidad,Fecha)
            REFERENCES Cuentas.InteresDia(IdEntidad,Fecha),
        CONSTRAINT CK_InteresAjusteDia_Valores CHECK
            (SaldoBase>=0 AND Tasa>0 AND Tasa<=100 AND InteresAnterior>=0 AND InteresCorregido>=0)
    );
    EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
        @level0type=N'SCHEMA', @level0name=N'Cuentas',
        @level1type=N'TABLE', @level1name=N'InteresAjusteDia';
    EXEC(N'ALTER SECURITY POLICY Aislamiento.Entidad_Cuentas
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Cuentas.InteresAjusteDia,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Cuentas.InteresAjusteDia;');
END;

IF (SELECT COUNT(*) FROM sys.security_predicates
    WHERE operation IS NULL AND predicate_type_desc IN ('FILTER','BLOCK')
      AND target_object_id IN (OBJECT_ID(N'Transacciones.ReversoFechaValor'),
          OBJECT_ID(N'Cuentas.InteresAjuste'),OBJECT_ID(N'Cuentas.InteresAjusteDia')))<>6
    THROW 58732, N'Falta el aislamiento de los reversos con fecha valor.', 1;

IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NOT NULL
BEGIN
    -- Son evidencia: se agregan y se consultan, no se editan ni se borran.
    GRANT SELECT, INSERT ON OBJECT::Transacciones.ReversoFechaValor TO multientidad_aplicacion;
    GRANT SELECT, INSERT ON OBJECT::Cuentas.InteresAjuste TO multientidad_aplicacion;
    GRANT SELECT, INSERT ON OBJECT::Cuentas.InteresAjusteDia TO multientidad_aplicacion;
END;
COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
