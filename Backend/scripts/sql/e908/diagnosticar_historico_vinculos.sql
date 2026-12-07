-- Solo lectura. Ejecutar primero en CooperativaDB, antes de cualquier bloque
-- de reconstrucción o corrección. También sirve como verificación posterior.
SET NOCOUNT ON;
IF DB_NAME() <> N'CooperativaDB'
    THROW 57720, 'Ejecute el diagnóstico en CooperativaDB.', 1;
IF OBJECT_ID(N'Credito.CreditoDesembolso', N'U') IS NULL
   OR OBJECT_ID(N'Credito.CreditoCuota', N'U') IS NULL
   OR OBJECT_ID(N'Credito.Credito', N'U') IS NULL
    THROW 57721, 'Faltan objetos E9-08; aplique primero el esquema base.', 1;

-- Resultado 1: esquema requerido y restricciones de vínculo.
SELECT DB_NAME() AS BaseActual,
       COL_LENGTH(N'Credito.CreditoDesembolso', N'IdCredito') AS Desembolso_IdCredito,
       COL_LENGTH(N'Credito.CreditoCuota', N'IdCredito') AS Cuota_IdCredito,
       OBJECT_ID(N'Credito.Credito', N'U') AS TablaCredito;
SELECT fk.name AS NombreFK,
       OBJECT_SCHEMA_NAME(fk.parent_object_id) AS EsquemaOrigen,
       OBJECT_NAME(fk.parent_object_id) AS TablaOrigen,
       fk.is_disabled, fk.is_not_trusted
FROM sys.foreign_keys fk
WHERE fk.name IN ('FK_CreditoDesembolso_Credito','FK_CreditoCuota_Credito')
ORDER BY fk.name;

-- Resultado 2: cada desembolso exitoso, incluso si ya existe el vínculo.
-- IdCreditoSolicitud se obtiene por la solicitud; se compara con ambos
-- vínculos físicos para exponer NULL, referencias cruzadas y reconstrucciones.
;WITH Cuotas AS (
    SELECT q.IdSolicitud,
           COUNT_BIG(*) AS CantidadCuotas,
           SUM(q.CapitalOriginal) AS CapitalCuotas,
           SUM(CASE WHEN q.IdCredito IS NULL THEN CONVERT(bigint,1) ELSE 0 END) AS CuotasSinVinculo,
           SUM(CASE WHEN c.IdCredito IS NOT NULL AND q.IdCredito IS NOT NULL
                         AND q.IdCredito <> c.IdCredito THEN CONVERT(bigint,1) ELSE 0 END) AS CuotasConVinculoIncorrecto
    FROM Credito.CreditoCuota q
    LEFT JOIN Credito.Credito c ON c.IdSolicitud=q.IdSolicitud
    GROUP BY q.IdSolicitud
), Desembolsos AS (
    SELECT d.IdDesembolso, d.IdSolicitud, d.Estado AS EstadoDesembolso,
           d.IdCredito AS IdCreditoDesembolso,
           d.IdTransaccionDesembolso, d.MontoDesembolsado,
           SUM(CASE WHEN d.Estado='DESEMBOLSADO' THEN CONVERT(bigint,1) ELSE 0 END)
             OVER (PARTITION BY d.IdSolicitud) AS DesembolsosExitososSolicitud,
           CASE WHEN d.IdTransaccionDesembolso IS NULL THEN CONVERT(bigint,0)
                ELSE COUNT_BIG(*) OVER (PARTITION BY d.IdTransaccionDesembolso) END AS UsosTransaccionOrigen
    FROM Credito.CreditoDesembolso d
    WHERE d.Estado IN ('DESEMBOLSADO','REVERSADO')
)
SELECT d.IdSolicitud, d.IdDesembolso, d.EstadoDesembolso, d.IdCreditoDesembolso,
       c.IdCredito AS IdCreditoSolicitud,
       c_by_id.IdSolicitud AS SolicitudDelCreditoVinculado,
       d.IdTransaccionDesembolso, d.MontoDesembolsado,
       q.CantidadCuotas, q.CapitalCuotas, q.CuotasSinVinculo,
       q.CuotasConVinculoIncorrecto, d.DesembolsosExitososSolicitud,
       d.UsosTransaccionOrigen,
       CASE WHEN c.IdCredito IS NULL THEN 'CREDITO_NO_RECONSTRUIDO'
            WHEN d.IdCreditoDesembolso IS NULL THEN 'DESEMBOLSO_SIN_VINCULO'
            WHEN d.IdCreditoDesembolso <> c.IdCredito THEN 'DESEMBOLSO_VINCULADO_A_OTRO_CREDITO'
            ELSE 'DESEMBOLSO_VINCULADO' END AS EstadoVinculoDesembolso
FROM Desembolsos d
LEFT JOIN Credito.Credito c ON c.IdSolicitud=d.IdSolicitud
LEFT JOIN Credito.Credito c_by_id ON c_by_id.IdCredito=d.IdCreditoDesembolso
LEFT JOIN Cuotas q ON q.IdSolicitud=d.IdSolicitud
ORDER BY d.IdSolicitud, d.IdDesembolso;

-- Resultado 3: créditos sin un desembolso exitoso y duplicados que impedirían
-- una relación inequívoca. No se altera ningún dato.
SELECT c.IdCredito, c.IdSolicitud, c.NumeroCredito,
       COUNT(d.IdDesembolso) AS DesembolsosExitosos
FROM Credito.Credito c
LEFT JOIN Credito.CreditoDesembolso d
  ON d.IdSolicitud=c.IdSolicitud AND d.Estado='DESEMBOLSADO'
GROUP BY c.IdCredito,c.IdSolicitud,c.NumeroCredito
HAVING COUNT(d.IdDesembolso) <> 1
ORDER BY c.IdSolicitud;

SELECT q.IdSolicitud, q.Numero, COUNT_BIG(*) AS CuotasConMismoNumero
FROM Credito.CreditoCuota q
GROUP BY q.IdSolicitud,q.Numero
HAVING COUNT_BIG(*) > 1
ORDER BY q.IdSolicitud,q.Numero;

SELECT q.IdSolicitud,q.IdCredito,q.Numero,q.CapitalOriginal,q.Estado
FROM Credito.CreditoCuota q
LEFT JOIN Credito.Credito c ON c.IdSolicitud=q.IdSolicitud
WHERE c.IdCredito IS NULL
   OR (q.IdCredito IS NOT NULL AND q.IdCredito<>c.IdCredito)
ORDER BY q.IdSolicitud,q.Numero;
