-- Completa los vínculos que omitió 202612031740_e908_reconstruccion_historica.
-- No crea créditos ni asientos; solo enlaza filas por la solicitud inequívoca.
SET XACT_ABORT ON;
SET NOCOUNT ON;

IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57722, 'Confirme CooperativaDB para vincular créditos históricos.', 1;
IF DB_NAME() <> N'CooperativaDB'
    THROW 57722, 'Ejecute esta migración únicamente en CooperativaDB.', 1;
IF OBJECT_ID(N'Credito.Credito', N'U') IS NULL
   OR OBJECT_ID(N'Credito.CreditoDesembolso', N'U') IS NULL
   OR OBJECT_ID(N'Credito.CreditoCuota', N'U') IS NULL
   OR COL_LENGTH(N'Credito.CreditoDesembolso', N'IdCredito') IS NULL
   OR COL_LENGTH(N'Credito.CreditoCuota', N'IdCredito') IS NULL
    THROW 57723, 'Falta el esquema base y la reconstrucción histórica E9-08.', 1;

SET TRANSACTION ISOLATION LEVEL SERIALIZABLE;
BEGIN TRY
    BEGIN TRANSACTION;

    -- Los siguientes casos requieren revisión, no una asignación automática.
    IF EXISTS (
        SELECT 1
        FROM Credito.CreditoDesembolso d WITH (UPDLOCK,HOLDLOCK)
        JOIN Credito.Credito c WITH (UPDLOCK,HOLDLOCK) ON c.IdSolicitud=d.IdSolicitud
        WHERE d.Estado='DESEMBOLSADO'
          AND d.IdCredito IS NOT NULL
          AND d.IdCredito<>c.IdCredito
    )
        THROW 57724, 'Existe un IdCredito de desembolso que no corresponde a su solicitud.', 1;

    IF EXISTS (
        SELECT 1
        FROM Credito.CreditoDesembolso d WITH (UPDLOCK,HOLDLOCK)
        LEFT JOIN Credito.Credito c WITH (UPDLOCK,HOLDLOCK) ON c.IdSolicitud=d.IdSolicitud
        WHERE d.Estado='DESEMBOLSADO' AND c.IdCredito IS NULL
    )
        THROW 57725, 'Hay desembolsos exitosos sin Credito.Credito; revise prevalidación y ejecute primero la reconstrucción.', 1;

    IF EXISTS (
        SELECT 1
        FROM Credito.CreditoDesembolso d WITH (UPDLOCK,HOLDLOCK)
        WHERE d.Estado='DESEMBOLSADO'
        GROUP BY d.IdSolicitud
        HAVING COUNT_BIG(*)<>1
    )
        THROW 57726, 'Una solicitud tiene más de un desembolso exitoso; no se puede asignar IdCredito inequívocamente.', 1;

    IF EXISTS (
        SELECT 1
        FROM Credito.Credito c WITH (UPDLOCK,HOLDLOCK)
        LEFT JOIN Credito.CreditoDesembolso d WITH (UPDLOCK,HOLDLOCK)
          ON d.IdSolicitud=c.IdSolicitud AND d.Estado='DESEMBOLSADO'
        GROUP BY c.IdCredito,c.IdSolicitud
        HAVING COUNT_BIG(d.IdDesembolso)<>1
    )
        THROW 57727, 'Existe un crédito sin exactamente un desembolso exitoso.', 1;

    IF EXISTS (
        SELECT 1
        FROM Credito.CreditoDesembolso d WITH (UPDLOCK,HOLDLOCK)
        JOIN Credito.Credito c WITH (UPDLOCK,HOLDLOCK) ON c.IdSolicitud=d.IdSolicitud
        OUTER APPLY (
            SELECT COUNT_BIG(*) AS CantidadCuotas,
                   SUM(q.CapitalOriginal) AS CapitalCuotas
            FROM Credito.CreditoCuota q WITH (UPDLOCK,HOLDLOCK)
            WHERE q.IdSolicitud=d.IdSolicitud
        ) q
        WHERE d.Estado='DESEMBOLSADO'
          AND (c.MontoOriginal<>d.MontoDesembolsado
               OR q.CantidadCuotas=0
               OR q.CapitalCuotas<>d.MontoDesembolsado)
    )
        THROW 57733, 'El principal del crédito, desembolso y cuotas no cuadra; no se vincularán datos inconsistentes.', 1;

    IF EXISTS (
        SELECT 1
        FROM Credito.CreditoCuota q WITH (UPDLOCK,HOLDLOCK)
        JOIN Credito.Credito c WITH (UPDLOCK,HOLDLOCK) ON c.IdSolicitud=q.IdSolicitud
        WHERE q.IdCredito IS NOT NULL AND q.IdCredito<>c.IdCredito
    )
        THROW 57728, 'Existe una cuota vinculada a un crédito distinto al de su solicitud.', 1;

    IF EXISTS (
        SELECT 1
        FROM Credito.CreditoCuota q WITH (UPDLOCK,HOLDLOCK)
        LEFT JOIN Credito.Credito c WITH (UPDLOCK,HOLDLOCK) ON c.IdSolicitud=q.IdSolicitud
        WHERE c.IdCredito IS NULL
    )
        THROW 57731, 'Hay cuotas sin crédito por IdSolicitud; revíselas antes de vincular.', 1;

    IF EXISTS (
        SELECT 1
        FROM Credito.CreditoCuota q WITH (UPDLOCK,HOLDLOCK)
        JOIN Credito.Credito c WITH (UPDLOCK,HOLDLOCK) ON c.IdSolicitud=q.IdSolicitud
        GROUP BY c.IdCredito,q.Numero
        HAVING COUNT_BIG(*)>1
    )
        THROW 57729, 'Hay números de cuota duplicados para un IdCredito; no se modificarán referencias.', 1;

    DECLARE @DesembolsosVinculados int=0, @CuotasVinculadas int=0;

    UPDATE d WITH (UPDLOCK,HOLDLOCK)
       SET IdCredito=c.IdCredito
    FROM Credito.CreditoDesembolso d
    JOIN Credito.Credito c ON c.IdSolicitud=d.IdSolicitud
    WHERE d.Estado='DESEMBOLSADO' AND d.IdCredito IS NULL;
    SET @DesembolsosVinculados=@@ROWCOUNT;

    UPDATE q WITH (UPDLOCK,HOLDLOCK)
       SET IdCredito=c.IdCredito
    FROM Credito.CreditoCuota q
    JOIN Credito.Credito c ON c.IdSolicitud=q.IdSolicitud
    WHERE q.IdCredito IS NULL;
    SET @CuotasVinculadas=@@ROWCOUNT;

    IF EXISTS (
        SELECT 1
        FROM Credito.CreditoDesembolso d
        JOIN Credito.Credito c ON c.IdSolicitud=d.IdSolicitud
        WHERE d.Estado='DESEMBOLSADO'
          AND (d.IdCredito IS NULL OR d.IdCredito<>c.IdCredito)
    ) OR EXISTS (
        SELECT 1
        FROM Credito.CreditoCuota q
        JOIN Credito.Credito c ON c.IdSolicitud=q.IdSolicitud
        WHERE q.IdCredito<>c.IdCredito OR q.IdCredito IS NULL
    )
        THROW 57730, 'La verificación posterior encontró referencias incompletas o cruzadas.', 1;

    COMMIT TRANSACTION;
    SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
    SELECT @DesembolsosVinculados AS DesembolsosActualizados,
           @CuotasVinculadas AS CuotasActualizadas,
           CONVERT(bit,1) AS VinculosVerificados;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
    THROW;
END CATCH;
