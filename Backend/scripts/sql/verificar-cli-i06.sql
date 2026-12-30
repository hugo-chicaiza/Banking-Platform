/* Solo lectura. Seleccionar CooperativaDB o SeguridadDB en SSMS. */
IF DB_NAME() = N'SeguridadDB'
BEGIN
    SELECT CodigoEvento, Modulo, Severidad, EnTransaccion, Estado
    FROM Auditoria.TipoEvento
    WHERE CodigoEvento IN ('CLI_CONSENTIMIENTO_OTORGADO', 'CLI_CONSENTIMIENTO_REVOCADO',
                           'CLI_CONSULTA_SIMULADA');
    IF (SELECT COUNT(*) FROM Auditoria.TipoEvento
        WHERE CodigoEvento IN ('CLI_CONSENTIMIENTO_OTORGADO', 'CLI_CONSENTIMIENTO_REVOCADO',
                               'CLI_CONSULTA_SIMULADA')
          AND Modulo='clientes' AND Severidad='Sensible' AND EnTransaccion=1 AND Estado='A')<>3
        THROW 57950, N'Faltan los tres eventos activos o su definición es incompatible.', 1;
END
ELSE IF DB_NAME() = N'CooperativaDB'
BEGIN
    IF OBJECT_ID(N'Clientes.FinalidadConsentimiento', N'U') IS NULL
       OR OBJECT_ID(N'Clientes.ConsentimientoFinalidad', N'U') IS NULL
       OR OBJECT_ID(N'Clientes.ConsultaExterna', N'U') IS NULL
        THROW 57950, N'Faltan las tablas de consultas y consentimiento.', 1;
    SELECT Codigo, VersionAviso, BaseLegal FROM Clientes.FinalidadConsentimiento
    WHERE Vigente=1 AND Codigo IN ('CONSULTA_IDENTIDAD','CONSULTA_SRI');
    IF (SELECT COUNT(*) FROM Clientes.FinalidadConsentimiento
        WHERE Vigente=1 AND Codigo IN ('CONSULTA_IDENTIDAD','CONSULTA_SRI')
          AND BaseLegal='CONSENTIMIENTO')<>2
        THROW 57950, N'Faltan las dos finalidades vigentes.', 1;
    SELECT OBJECT_NAME(d.parent_object_id) AS Tabla, d.definition AS EntidadPredeterminada
    FROM sys.default_constraints d JOIN sys.columns c
      ON c.object_id=d.parent_object_id AND c.column_id=d.parent_column_id
    WHERE c.name=N'IdEntidad' AND c.is_nullable=0
      AND d.parent_object_id IN (OBJECT_ID(N'Clientes.ConsentimientoFinalidad'),
                                 OBJECT_ID(N'Clientes.ConsultaExterna'));
    IF @@ROWCOUNT<>2
        THROW 57950, N'Falta la entidad predeterminada de alguna tabla propia.', 1;
    SELECT OBJECT_NAME(d.target_object_id) AS Tabla, p.name AS Politica,
           d.predicate_type_desc AS Predicado, p.is_enabled AS Activa
    FROM sys.security_predicates d JOIN sys.security_policies p ON p.object_id=d.object_id
    WHERE d.target_object_id IN (OBJECT_ID(N'Clientes.ConsentimientoFinalidad'),
                                 OBJECT_ID(N'Clientes.ConsultaExterna'));
    IF (SELECT COUNT(*) FROM sys.security_predicates d
        JOIN sys.security_policies p ON p.object_id=d.object_id
        WHERE p.object_id=OBJECT_ID(N'Aislamiento.Entidad_Clientes') AND p.is_enabled=1
          AND d.target_object_id IN (OBJECT_ID(N'Clientes.ConsentimientoFinalidad'),
                                     OBJECT_ID(N'Clientes.ConsultaExterna'))
          AND d.operation IS NULL AND d.predicate_type_desc IN ('FILTER','BLOCK'))<>4
        THROW 57950, N'Falta aislamiento FILTER y BLOCK de las tablas propias.', 1;
END
ELSE
    THROW 57950, N'Seleccione CooperativaDB o SeguridadDB en SSMS.', 1;
