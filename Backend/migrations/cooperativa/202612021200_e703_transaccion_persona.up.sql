/* E7-03 / E7-04 · Persona presente en ventanilla.
   Una fila por transacción completada de ventanilla que identifica a quien trae (depósito) o
   recibe (retiro) el efectivo. El catálogo de documentos se indexa por Codigo, no por un Id.
   - Titular / Autorizado: IdCliente obligatorio; el número de documento no se copia (ya está
     en Clientes.Cliente), solo el tipo que el cajero revisó.
   - Tercero: nombre, tipo y número de documento obligatorios (solo depósitos).
   - DeclaraOrigenFondos: obligatoria por encima de CAJ_MONTO_ORIGEN_FONDOS (la exige el servicio).
   CAJ_MONTO_ORIGEN_FONDOS se define SIN valor: el monto lo fija cumplimiento (issue #60 sugiere
   10.000 USD "a confirmar") con E0-09 o con scripts/sql/e7/configurar_azure_e7.sql.
   Mientras no tenga valor vigente, el depósito falla cerrado (503 CONFIGURACION_INCOMPLETA). */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57703, 'Confirme la base destino de E7-03.', 1;

BEGIN TRANSACTION;
IF OBJECT_ID(N'Transacciones.TransaccionPersona', N'U') IS NULL
BEGIN
    CREATE TABLE Transacciones.TransaccionPersona (
        IdTransaccion bigint NOT NULL
            CONSTRAINT PK_TransaccionPersona PRIMARY KEY
            CONSTRAINT FK_TransaccionPersona_Transaccion
                REFERENCES Transacciones.Transaccion (IdTransaccion),
        Rol varchar(12) NOT NULL,
        IdCliente int NULL
            CONSTRAINT FK_TransaccionPersona_Cliente REFERENCES Clientes.Cliente (IdCliente),
        CodigoTipoDocumento varchar(10) NULL,
        NumeroDocumento varchar(20) NULL,
        Nombre nvarchar(150) NULL,
        DocumentoVerificado bit NOT NULL,
        DeclaraOrigenFondos nvarchar(250) NULL,
        CONSTRAINT CK_TransaccionPersona_Rol CHECK (Rol IN ('Titular', 'Autorizado', 'Tercero')),
        CONSTRAINT CK_TransaccionPersona_Cliente CHECK (
            (Rol = 'Tercero' AND IdCliente IS NULL
                AND NumeroDocumento IS NOT NULL AND Nombre IS NOT NULL
                AND CodigoTipoDocumento IS NOT NULL)
            OR (Rol <> 'Tercero' AND IdCliente IS NOT NULL AND NumeroDocumento IS NULL)
        )
    );
END;

IF NOT EXISTS (SELECT 1 FROM Parametros.Parametro WITH (UPDLOCK, HOLDLOCK)
               WHERE Clave = 'CAJ_MONTO_ORIGEN_FONDOS')
    INSERT Parametros.Parametro (Clave, Modulo, Descripcion, TipoDato, Unidad, ValorMinimo, EsSensible)
    VALUES ('CAJ_MONTO_ORIGEN_FONDOS', 'Caja',
            N'Depósito desde el cual se exige la declaración de origen de fondos',
            'Decimal', 'USD', 0.01, 0);

COMMIT;
