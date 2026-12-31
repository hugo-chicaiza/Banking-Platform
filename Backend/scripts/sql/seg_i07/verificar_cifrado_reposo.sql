/* SEG-I07.1: evidencia del cifrado en reposo. SOLO LECTURA (SELECT).
   Ejecutar en SSMS conectado a CooperativaDB y repetir en SeguridadDB.
   Requiere VIEW DATABASE STATE (Azure SQL). Guardar los resultados con fecha y autor. */
SET NOCOUNT ON;

-- 1. Estado declarado de la base
SELECT DB_NAME() AS Base, d.is_encrypted AS Cifrada, SYSUTCDATETIME() AS ConsultadoUTC,
       CONVERT(int, SERVERPROPERTY('EngineEdition')) AS Motor
FROM sys.databases d
WHERE d.database_id = DB_ID();

-- 2. Estado real del cifrado y quien custodia la clave que protege a la clave de datos.
--    Sin filas: la base no esta cifrada con TDE.
SELECT DB_NAME(k.database_id) AS Base,
       CASE k.encryption_state WHEN 3 THEN 'CIFRADA' WHEN 2 THEN 'CIFRADO EN CURSO'
            WHEN 4 THEN 'CAMBIO DE CLAVE EN CURSO' WHEN 5 THEN 'DESCIFRADO EN CURSO'
            ELSE 'NO CIFRADA' END AS Estado,
       k.key_algorithm AS Algoritmo, k.key_length AS Bits,
       k.encryptor_type AS TipoProtector,
       CASE WHEN k.encryptor_type = 'ASYMMETRIC KEY' THEN 'Cliente (gestor externo)'
            ELSE 'Plataforma o certificado del servidor' END AS Custodia,
       k.create_date AS Creada, k.regenerate_date AS Regenerada
FROM sys.dm_database_encryption_keys k
WHERE k.database_id = DB_ID();

-- 3. Cifrado en transito de las conexiones actuales
SELECT c.encrypt_option AS ConexionCifrada, COUNT(*) AS Conexiones
FROM sys.dm_exec_connections c
GROUP BY c.encrypt_option;

-- 4. Versiones de clave en uso por el PAN ficticio (solo existe en SeguridadDB; cuenta, sin datos).
--    Bajo RLS solo cuenta la entidad del contexto de la sesion.
IF OBJECT_ID(N'Tarjetas.TarjetaNumeroCifrado', N'U') IS NOT NULL
    EXEC sys.sp_executesql N'
        SELECT ReferenciaClave, VersionClave, COUNT_BIG(*) AS Tarjetas
        FROM Tarjetas.TarjetaNumeroCifrado
        GROUP BY ReferenciaClave, VersionClave
        ORDER BY ReferenciaClave, VersionClave;';
