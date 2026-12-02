/* Sin reversión propia: varchar(3) con CK_SecuenciaComprobante_Agencia guarda exactamente los
   mismos valores que char(3), con la misma intercalación y la misma clave primaria. Para retirar
   E7, 202612011000.down.sql elimina la tabla (y se niega si la secuencia ya se usó). */
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57451, 'Confirme la base destino de la reversión.', 1;
