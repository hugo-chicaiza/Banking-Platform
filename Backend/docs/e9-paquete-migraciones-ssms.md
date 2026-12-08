# Paquete consolidado E9-07/E9-08/E9-09/E9-11 para SSMS

> **ESTADO ACTUAL: NO REEJECUTAR.** El operador confirmo la ejecucion manual de los 15 bloques del paquete actualizado. Esta guia es una copia historica (solo 13 bloques) y no es la fuente actual de estado. Ver [registro del operador](e9-migraciones-confirmadas-operador-2026-12-07.md) y [paquete de 15 bloques](e9-migraciones-pendientes-ssms.md). No hay verificacion independiente de Azure registrada.


**Estado:** preparado para ejecuciÃ³n manual; no ejecutado en Azure. Base SQL ensayada Ãºnicamente en `127.0.0.1:11433` (laboratorio local aislado). No copiar datos personales al laboratorio.

## QuÃ© cubre y quÃ© no repetir

Este paquete conserva las ocho migraciones E9-07/E9-08 y las dos migraciones E9-09; agrega las tareas E9-11 inactivas y el indice unico para la idempotencia de mora diaria. No incluye los ocho bloques E9-06/E9-07/E9-11 que el operador ya confirmÃ³ aplicados el 1 de diciembre de 2026. No los vuelva a ejecutar.

Orden de ejecuciÃ³n:

| Orden | Base | MigraciÃ³n | Dependencia inmediata |
|---|---|---|---|
| 1 | CooperativaDB | `202612031700_e908_credito` | Esquema vigente de E9-01 y cuenta de crÃ©dito |
| 2 | CooperativaDB | `202612031710_e908_plan_estructurado` | `Credito.CreditoPlanDocumento` |
| 3 | CooperativaDB | `202612031720_e907_validacion_evidencia` | Evidencias de desembolso de E9-07 |
| 4 | CooperativaDB | `202612031730_e908_reverso` | `Credito.CreditoCuota` |
| 5 | SeguridadDB | `202612031731_e908_reverso` | CatÃ¡logo institucional de operaciones transaccionales |
| 6 | CooperativaDB | `202612031740_e908_reconstruccion_historica` | Migraciones 1â€“4 y prevalidaciÃ³n histÃ³rica sin inconsistencias |
| 7 | CooperativaDB | `202612031750_e907_consentimiento_seguro` | `Credito.CreditoSolicitud` |
| 8 | CooperativaDB | `202612031751_e907_consentimiento_plan` | Migraciones 2 y 7; PK compuesta del plan guardado |
| 9 | CooperativaDB | `202612031800_e909_pagos` | E9-08 credito/cuotas y E9-11 mora; plantilla de asiento compatible |
| 10 | SeguridadDB | `202612031801_e909_pagos` | Catalogo `Auditoria.TipoEvento` institucional |
| 11 | SeguridadDB | `202612041000_e911_cuotas_vencidas` | Registra inactivas CRE_CUOTAS_VENCIDAS/CRE_MORA y CRE_CUOTA_VENCIDA |
| 12 | CooperativaDB | `202612041001_e911_mora_idempotencia` | Indice unico por cuota/fecha para devengo diario idempotente |
| 13 | CooperativaDB | `202612071000_e908_historico_vinculos` | Después del bloque 6; completa IdCredito en desembolsos y cuotas sin referencias cruzadas |

Para los diagnósticos previos/posteriores, las salidas esperadas y el tratamiento de excepciones contables, use `Backend/docs/e908-reconstruccion-historica-ssms.md`. El SQL de bloque 13, listo para ejecutar, está íntegro al final de este documento y como migración individual.

EjecÃºtelas en sesiones SSMS separadas por base; mantenga una misma sesiÃ³n por base para que `SESSION_CONTEXT` persista. Seleccione la base exacta antes de establecer el contexto. Cada archivo valida `DB_NAME()`/`SESSION_CONTEXT` y envuelve sus cambios en transacciÃ³n.

### PreparaciÃ³n por base

En una pestaÃ±a SSMS conectada a la base institucional de Cooperativa:

```sql
USE [CooperativaDB];
IF DB_NAME() <> N'CooperativaDB' THROW 57680, 'Confirme CooperativaDB.', 1;
EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'CooperativaDB';
SELECT DB_NAME() AS BaseConfirmada,
       CONVERT(sysname, SESSION_CONTEXT(N'migration_database')) AS Contexto;
```

Ambas columnas deben mostrar `CooperativaDB`. Ejecute alli los bloques 1-4, 6-9, 12 y 13 en el orden indicado. El bloque 13 se ejecuta solo después del bloque 6 y de revisar los diagnósticos; es idempotente y aborta ante asignaciones ambiguas.

En otra pestaÃ±a conectada a Seguridad:

```sql
USE [SeguridadDB];
IF DB_NAME() <> N'SeguridadDB' THROW 57681, 'Confirme SeguridadDB.', 1;
EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'SeguridadDB';
SELECT DB_NAME() AS BaseConfirmada,
       CONVERT(sysname, SESSION_CONTEXT(N'migration_database')) AS Contexto;
```

Ambas columnas deben mostrar `SeguridadDB`. Ejecute alli los bloques 5, 10 y 11. El bloque 11 registra `CRE_CUOTAS_VENCIDAS` y `CRE_MORA` como inactivas (`Estado='I'`), no admite ejecucion manual y agrega `CRE_CUOTA_VENCIDA` al catalogo de auditoria.

## PrevalidaciÃ³n histÃ³rica (solo lectura)

Ejecute el archivo `Backend/scripts/sql/e908/prevalidar_historico.sql` en CooperativaDB antes del bloque 6. No continÃºe si hay solicitudes con desembolsos mÃºltiples, montos/principal inconsistentes, cuotas faltantes o estados distintos de `DESEMBOLSADA`. La consulta debe clasificar cada fila como `VERIFICAR_AUXILIARES`; eso todavÃ­a requiere revisar el asiento por transacciÃ³n de origen con el bloque de conciliaciÃ³n de solo lectura incluido despuÃ©s de las migraciones. No infiera cuentas ni reparta saldos por diferencia global.

## ValidaciÃ³n posterior

DespuÃ©s de los bloques 1â€“4 y 6â€“8, en CooperativaDB:

```sql
SELECT OBJECT_ID(N'Credito.Credito', N'U') AS Credito,
       OBJECT_ID(N'Credito.CreditoEvento', N'U') AS Historial,
       OBJECT_ID(N'Credito.ConsentimientoSeguroSolicitud', N'U') AS ConsentimientoSolicitud,
       OBJECT_ID(N'Credito.ConsentimientoSeguroPlan', N'U') AS ConsentimientoPlan,
       COL_LENGTH(N'Credito.CreditoPlanDocumento', N'PlanEstructurado') AS PlanEstructurado,
       COL_LENGTH(N'Credito.CreditoEvidenciaDesembolso', N'ValidadoPor') AS EvidenciaValidada;
SELECT name,is_disabled,is_not_trusted
FROM sys.foreign_keys
WHERE name IN ('FK_CreditoCuota_Credito','FK_CreditoDesembolso_Credito',
               'FK_ConsentimientoSeguroPlan_Version');
SELECT name,is_disabled,is_not_trusted
FROM sys.check_constraints
WHERE name IN ('CK_E908_PlanEstructurado','CK_E908_ValidacionEvidencia',
               'CK_E908_CreditoCuota_Estado','CK_ConsentimientoSeguroPlan_Origen');
```

Se esperan objetos/columnas con valores no nulos y restricciones/FK con `is_disabled=0`, `is_not_trusted=0`. Revise ademÃ¡s la salida de la migraciÃ³n 1740: solo inserciones de crÃ©ditos faltantes, en correspondencia uno-a-uno con solicitudes desembolsadas vÃ¡lidas. Un segundo ensayo controlado debe insertar cero filas. En SeguridadDB, despuÃ©s del bloque 5:

```sql
SELECT CodigoTransaccion,Estado,BaseObjetivo,PermisoAprobacion,EsSensible
FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='CRE-REVERSO';
```

Debe existir una sola operaciÃ³n activa de reverso, con permiso `cre-desembolsar:reversar`.

Para E9-07, confirme PK/FK de consentimiento:

```sql
SELECT t.name AS Tabla, c.name AS Columna, TYPE_NAME(c.user_type_id) AS Tipo, c.is_nullable
FROM sys.tables t JOIN sys.columns c ON c.object_id=t.object_id
WHERE t.object_id IN (OBJECT_ID(N'Credito.ConsentimientoSeguroSolicitud'),
                      OBJECT_ID(N'Credito.ConsentimientoSeguroPlan'))
ORDER BY t.name,c.column_id;
```

`ConsentimientoSeguroSolicitud` debe tener PK por `IdSolicitud`; `ConsentimientoSeguroPlan`, PK `(IdSolicitud,VersionPlan)` y FK confiable a la misma versiÃ³n de `CreditoPlanDocumento`.

## ConciliaciÃ³n histÃ³rica (solo lectura)

DespuÃ©s de reconstruir crÃ©ditos, ejecute `Backend/scripts/sql/e908/conciliar_auxiliares_historicos.sql`. Vincula por `IdTransaccionDesembolso` y distingue un asiento no localizado, un principal sin cubrir y un mapeo de bandas pendiente. No actualiza ni duplica asientos. No acepte `ASIENTO_LEGADO_NO_LOCALIZADO`, `PRINCIPAL_NO_CUBIERTO` ni `REVISAR_PAGOS_Y_MAPEO_DE_BANDAS` como conciliado. La ejecuciÃ³n local actual devolviÃ³ cero filas porque no tenÃ­a filas legadas candidatas; el ensayo sintÃ©tico de reconstrucciÃ³n creÃ³ cuatro desembolsos sin libro contable y la consulta los clasificÃ³ como `ASIENTO_LEGADO_NO_LOCALIZADO` (4). Esto confirma detecciÃ³n fail-closed, no certifica los auxiliares institucionales. La reclasificaciÃ³n/conciliaciÃ³n final requiere el mayor institucional y el mecanismo aprobado de E2-01; no se improvisa DML.

## Riesgos y reversiÃ³n

Los scripts 1700 y 1740 crean/vinculan entidades de crÃ©dito; 1740 es una migraciÃ³n de datos. 1710, 1720, 1730, 1731, 1750 y 1751 alteran restricciones, esquema o catÃ¡logo transaccional. Puede haber bloqueos de esquema/FK. Tome respaldo y ventana autorizada antes de ejecuciÃ³n. Si un bloque falla, detÃ©ngase; su transacciÃ³n se revierte. Verifique el estado de objetos antes de reintentar.

No hay scripts `down` para estos ocho bloques. No aplique `DROP` genÃ©rico ni revierta datos con crÃ©ditos, evidencias, planes, consentimientos, auditorÃ­a o transacciones creados. DespuÃ©s del uso, corrija hacia adelante. Solo un DBA, con copia de seguridad y prueba de dependencias, puede autorizar una reversiÃ³n estructural cuando se demuestre que las tablas/columnas estÃ¡n vacÃ­as y no fueron usadas. La migraciÃ³n 1740 preserva solicitudes, desembolsos, transacciones y cuotas existentes; verifique el conteo y las claves Ãºnicas antes y despuÃ©s.

## Scripts de migraciÃ³n completos

Los bloques siguientes son copias exactas de los archivos versionados. Ejecute cada bloque en la base indicada, en el orden anterior, en la pestaÃ±a que ya confirmÃ³ `SESSION_CONTEXT`.

### 1. CooperativaDB â€” 202612031700_e908_credito

```sql
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57680, 'Confirme la base destino de E9-08.', 1;
IF OBJECT_ID(N'Credito.CreditoDesembolso', N'U') IS NULL
   OR OBJECT_ID(N'Credito.CreditoCuota', N'U') IS NULL
    THROW 57680, 'Faltan los objetos de credito preexistentes.', 1;
BEGIN TRANSACTION;
GO
IF OBJECT_ID(N'Credito.Credito', N'U') IS NULL
CREATE TABLE Credito.Credito (
    IdCredito            bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_Credito PRIMARY KEY,
    NumeroCredito        varchar(20)   NOT NULL CONSTRAINT UQ_Credito_Numero UNIQUE,
    IdSolicitud          bigint        NOT NULL CONSTRAINT UQ_Credito_Solicitud UNIQUE
                                       CONSTRAINT FK_Credito_Solicitud REFERENCES Credito.CreditoSolicitud (IdSolicitud),
    IdCliente            int           NOT NULL CONSTRAINT FK_Credito_Cliente REFERENCES Clientes.Cliente (IdCliente),
    IdSubProducto        int           NOT NULL CONSTRAINT FK_Credito_SubProducto REFERENCES ProductosFinancieros.SubProducto (IdSubProducto),
    IdAgencia            char(3)       NOT NULL CONSTRAINT FK_Credito_Agencia REFERENCES Organizacion.Agencia (IdAgencia),
    IdCuentaDesembolso   int           NOT NULL CONSTRAINT FK_Credito_Cuenta REFERENCES Cuentas.Cuenta (IdCuenta),
    MontoOriginal        decimal(18,2) NOT NULL CONSTRAINT CK_Credito_Monto CHECK (MontoOriginal > 0),
    CapitalPendiente     decimal(18,2) NOT NULL,
    TasaNominalAnual     decimal(6,4)  NOT NULL,
    Estado               varchar(15)   NOT NULL CONSTRAINT CK_Credito_Estado CHECK (Estado IN ('Vigente', 'Vencido', 'Cancelado', 'Anulado')),
    EstadoCartera        varchar(12)   NOT NULL CONSTRAINT CK_Credito_EstadoCartera CHECK (EstadoCartera IN ('PorVencer', 'NoDevenga', 'Vencida')),
    Condicion            varchar(15)   NOT NULL CONSTRAINT DF_Credito_Condicion DEFAULT ('Original')
                         CONSTRAINT CK_Credito_Condicion CHECK (Condicion IN ('Original', 'Refinanciada', 'Reestructurada')),
    DiasMora             smallint      NOT NULL CONSTRAINT DF_Credito_DiasMora DEFAULT (0),
    CategoriaRiesgo      varchar(3)    NULL,
    DebitoAutomatico     bit           NOT NULL CONSTRAINT DF_Credito_Debito DEFAULT (0),
    IdRetencionGarantia  bigint        NULL CONSTRAINT FK_Credito_Retencion REFERENCES Cuentas.Retencion (IdRetencion),
    FechaDesembolso      date          NOT NULL,
    FechaCancelacion     date          NULL,
    CreadoPor            int           NOT NULL,
    CONSTRAINT CK_Credito_Capital CHECK (CapitalPendiente >= 0 AND CapitalPendiente <= MontoOriginal)
);
GO
IF OBJECT_ID(N'Credito.CreditoEvento', N'U') IS NULL
CREATE TABLE Credito.CreditoEvento (
    IdEvento    bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_CreditoEvento PRIMARY KEY,
    IdCredito   bigint        NOT NULL CONSTRAINT FK_CreditoEvento_Credito REFERENCES Credito.Credito (IdCredito),
    TipoEvento  varchar(25)   NOT NULL,
    Detalle     varchar(500)  NOT NULL,
    UsuarioID   int           NULL,
    FechaUTC    datetime2     NOT NULL CONSTRAINT DF_CreditoEvento_Fecha DEFAULT (SYSUTCDATETIME())
);
GO
CREATE OR ALTER TRIGGER Credito.trg_CreditoEvento_Inmutable ON Credito.CreditoEvento AFTER UPDATE, DELETE AS
BEGIN SET NOCOUNT ON; THROW 57502, N'El historial del crédito no se modifica ni se elimina.', 1; END;
GO
IF COL_LENGTH(N'Credito.CreditoCuota', N'IdCredito') IS NULL
    ALTER TABLE Credito.CreditoCuota ADD IdCredito bigint NULL
        CONSTRAINT FK_CreditoCuota_Credito REFERENCES Credito.Credito(IdCredito);
IF COL_LENGTH(N'Credito.CreditoCuota', N'InteresPagado') IS NULL
    ALTER TABLE Credito.CreditoCuota ADD InteresPagado decimal(18,2) NOT NULL CONSTRAINT DF_Cuota_InteresPagado DEFAULT (0);
IF COL_LENGTH(N'Credito.CreditoCuota', N'SegurosPagados') IS NULL
    ALTER TABLE Credito.CreditoCuota ADD SegurosPagados decimal(18,2) NOT NULL CONSTRAINT DF_Cuota_SegurosPagados DEFAULT (0);
IF COL_LENGTH(N'Credito.CreditoCuota', N'ImpuestosPagados') IS NULL
    ALTER TABLE Credito.CreditoCuota ADD ImpuestosPagados decimal(18,2) NOT NULL CONSTRAINT DF_Cuota_ImpuestosPagados DEFAULT (0);
IF COL_LENGTH(N'Credito.CreditoDesembolso', N'IdCredito') IS NULL
    ALTER TABLE Credito.CreditoDesembolso ADD IdCredito bigint NULL
        CONSTRAINT FK_CreditoDesembolso_Credito REFERENCES Credito.Credito(IdCredito);
IF COL_LENGTH(N'Credito.CreditoDesembolso', N'ImpuestoRetenido') IS NULL
    ALTER TABLE Credito.CreditoDesembolso ADD ImpuestoRetenido decimal(18,2) NULL;
IF COL_LENGTH(N'Credito.CreditoDesembolso', N'MontoNeto') IS NULL
    ALTER TABLE Credito.CreditoDesembolso ADD MontoNeto decimal(18,2) NULL;
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CreditoCuota')
               AND name=N'UX_E908_Cuota_CreditoNumero')
    CREATE UNIQUE INDEX UX_E908_Cuota_CreditoNumero ON Credito.CreditoCuota(IdCredito,Numero) WHERE IdCredito IS NOT NULL;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CreditoDesembolso')
               AND name=N'UX_E908_Desembolso_Credito')
    CREATE UNIQUE INDEX UX_E908_Desembolso_Credito ON Credito.CreditoDesembolso(IdCredito) WHERE IdCredito IS NOT NULL;
COMMIT TRANSACTION;
GO
```

### 2. CooperativaDB â€” 202612031710_e908_plan_estructurado

```sql
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57681, 'Confirme CooperativaDB para el plan estructurado.', 1;
IF OBJECT_ID(N'Credito.CreditoPlanDocumento', N'U') IS NULL
    THROW 57681, 'Falta Credito.CreditoPlanDocumento.', 1;
BEGIN TRANSACTION;
IF COL_LENGTH(N'Credito.CreditoPlanDocumento', N'PlanEstructurado') IS NULL
    ALTER TABLE Credito.CreditoPlanDocumento ADD PlanEstructurado nvarchar(max) NULL
        CONSTRAINT CK_E908_PlanEstructurado CHECK (PlanEstructurado IS NULL OR ISJSON(PlanEstructurado, OBJECT)=1);
COMMIT TRANSACTION;
```

### 3. CooperativaDB â€” 202612031720_e907_validacion_evidencia

```sql
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57683, 'Confirme CooperativaDB para validar evidencias de desembolso.', 1;
IF OBJECT_ID(N'Credito.CreditoEvidenciaDesembolso', N'U') IS NULL
    THROW 57683, 'Falta la migracion de evidencias E9-07.', 1;
BEGIN TRANSACTION;
IF COL_LENGTH(N'Credito.CreditoEvidenciaDesembolso',N'ValidadoPor') IS NULL
    ALTER TABLE Credito.CreditoEvidenciaDesembolso ADD ValidadoPor int NULL, ValidadoUTC datetime2 NULL;
IF OBJECT_ID(N'Credito.CK_E908_ValidacionEvidencia',N'C') IS NULL
    EXEC(N'ALTER TABLE Credito.CreditoEvidenciaDesembolso WITH CHECK ADD CONSTRAINT CK_E908_ValidacionEvidencia
        CHECK ((ValidadoPor IS NULL AND ValidadoUTC IS NULL)
               OR (ValidadoPor IS NOT NULL AND ValidadoPor>0 AND ValidadoUTC IS NOT NULL AND ValidadoPor<>RegistradoPor));');
COMMIT TRANSACTION;
```

### 4. CooperativaDB â€” 202612031730_e908_reverso

```sql
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57684, 'Confirme CooperativaDB para reverso de E9-08.', 1;
IF COL_LENGTH(N'Credito.CreditoCuota', N'IdCredito') IS NULL
    THROW 57684, 'Falta la estructura base de E9-08.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.CK_E908_CreditoCuota_Estado', N'C') IS NULL
BEGIN
    ALTER TABLE Credito.CreditoCuota DROP CONSTRAINT CK_CreditoCuota_Estado;
    ALTER TABLE Credito.CreditoCuota WITH CHECK ADD CONSTRAINT CK_E908_CreditoCuota_Estado
        CHECK (Estado IN ('PAGADA','PENDIENTE','VENCIDA','CANCELADA'));
END;
COMMIT TRANSACTION;
```

### 5. SeguridadDB â€” 202612031731_e908_reverso

```sql
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')), N'')<>DB_NAME()
    THROW 57685, 'Confirme SeguridadDB para reversos de crédito.', 1;
BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH(UPDLOCK,HOLDLOCK)
    WHERE CodigoTransaccion='CRE-REVERSO' AND
       (BaseObjetivo<>'cooperativa' OR RolesEjecucion<>N'["SUPERVISOR"]'
        OR PermisoAprobacion<>'cre-desembolsar:reversar' OR EsSensible<>1)
)
    THROW 57685, 'El catálogo de reversos de crédito es incompatible.', 1;
INSERT Seguridad.TransaccionesInterfaz
    (CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion,EsSensible,Estado)
SELECT 'CRE-REVERSO',N'Reversar desembolso','Creditos','cooperativa',
       N'["SUPERVISOR"]','cre-desembolsar:reversar',1,'A'
WHERE NOT EXISTS (
    SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH(UPDLOCK,HOLDLOCK)
    WHERE CodigoTransaccion='CRE-REVERSO'
);
COMMIT TRANSACTION;
```

### 6. CooperativaDB â€” 202612031740_e908_reconstruccion_historica

```sql
SET XACT_ABORT ON;
SET NOCOUNT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57686, 'Confirme CooperativaDB para la reconstruccion de creditos.', 1;
IF OBJECT_ID(N'Credito.Credito', N'U') IS NULL OR COL_LENGTH(N'Credito.CreditoCuota', N'IdCredito') IS NULL
    THROW 57686, 'Falta aplicar el esquema base de E9-08.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    DECLARE @Origen TABLE (
        IdDesembolso bigint PRIMARY KEY,
        IdSolicitud bigint NOT NULL,
        IdCliente int NOT NULL,
        IdSubProducto int NULL,
        IdAgencia char(3) NOT NULL,
        IdCuenta int NOT NULL,
        Monto decimal(18,2) NOT NULL,
        Tasa decimal(6,4) NOT NULL,
        Fecha date NOT NULL,
        Actor int NOT NULL,
        CapitalCuotas decimal(18,2) NULL,
        Pendiente decimal(18,2) NULL,
        Vencidas int NULL
    );
    INSERT @Origen
    SELECT d.IdDesembolso,s.IdSolicitud,s.IdCliente,s.IdSubProducto,s.IdAgencia,
           d.IdCuentaDesembolso,d.MontoDesembolsado,d.TasaNominalAnual,
           CONVERT(date,d.FechaDesembolso),d.DesembolsadoPor,
           q.Capital,q.Pendiente,q.Vencidas
    FROM Credito.CreditoDesembolso d WITH(UPDLOCK,HOLDLOCK)
    JOIN Credito.CreditoSolicitud s WITH(UPDLOCK,HOLDLOCK) ON s.IdSolicitud=d.IdSolicitud
    OUTER APPLY (
        SELECT SUM(c.CapitalOriginal) AS Capital,
               SUM(c.CapitalOriginal-c.CapitalAbonado) AS Pendiente,
               SUM(CASE WHEN c.Estado='VENCIDA' AND c.CapitalAbonado<c.CapitalOriginal THEN 1 ELSE 0 END) AS Vencidas
        FROM Credito.CreditoCuota c WITH(UPDLOCK,HOLDLOCK)
        WHERE c.IdSolicitud=s.IdSolicitud
    ) q
    WHERE d.Estado='DESEMBOLSADO' AND d.IdCredito IS NULL AND s.Estado='DESEMBOLSADA'
      AND NOT EXISTS (SELECT 1 FROM Credito.Credito c WITH(UPDLOCK,HOLDLOCK) WHERE c.IdSolicitud=s.IdSolicitud);

    IF EXISTS (
        SELECT 1 FROM Credito.CreditoDesembolso d
        JOIN Credito.CreditoSolicitud s ON s.IdSolicitud=d.IdSolicitud
        WHERE d.Estado='DESEMBOLSADO' AND d.IdCredito IS NULL AND s.Estado<>'DESEMBOLSADA'
    ) OR EXISTS (
        SELECT 1 FROM @Origen GROUP BY IdSolicitud HAVING COUNT(*)<>1
    ) OR EXISTS (
        SELECT 1 FROM @Origen o
        LEFT JOIN Cuentas.Cuenta a ON a.IdCuenta=o.IdCuenta AND a.IdCliente=o.IdCliente
        LEFT JOIN Credito.Credito c ON c.IdSolicitud=o.IdSolicitud
        WHERE o.IdSubProducto IS NULL OR o.CapitalCuotas IS NULL OR o.CapitalCuotas<>o.Monto
           OR o.Pendiente<0 OR o.Pendiente>o.Monto OR a.IdCuenta IS NULL OR c.IdCredito IS NOT NULL
    ) OR EXISTS (
        SELECT 1 FROM @Origen o JOIN Credito.CreditoCuota q ON q.IdSolicitud=o.IdSolicitud
        WHERE q.IdCredito IS NOT NULL
    )
        THROW 57687, 'Hay registros historicos inconsistentes. Consulte el diagnostico de solo lectura.', 1;

    DECLARE @Creditos TABLE (IdSolicitud bigint PRIMARY KEY, IdCredito bigint NOT NULL);
    INSERT Credito.Credito(
        NumeroCredito,IdSolicitud,IdCliente,IdSubProducto,IdAgencia,IdCuentaDesembolso,
        MontoOriginal,CapitalPendiente,TasaNominalAnual,Estado,EstadoCartera,FechaDesembolso,CreadoPor
    )
    OUTPUT inserted.IdSolicitud,inserted.IdCredito INTO @Creditos
    SELECT CONVERT(varchar(20),IdSolicitud),IdSolicitud,IdCliente,IdSubProducto,IdAgencia,IdCuenta,
           Monto,Pendiente,Tasa,
           CASE WHEN Pendiente=0 THEN 'Cancelado' WHEN Vencidas>0 THEN 'Vencido' ELSE 'Vigente' END,
           CASE WHEN Vencidas>0 THEN 'Vencida' ELSE 'PorVencer' END,Fecha,Actor
    FROM @Origen;

    INSERT Credito.CreditoEvento(IdCredito,TipoEvento,Detalle,UsuarioID)
    SELECT c.IdCredito,'Migracion',N'Reconstruccion desde desembolso y cuotas legadas',o.Actor
    FROM @Creditos c JOIN @Origen o ON o.IdSolicitud=c.IdSolicitud;

    SELECT COUNT(*) AS CreditosReconstruidos, COALESCE(SUM(Pendiente),0) AS CapitalPendiente
    FROM @Origen;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
```

### 7. CooperativaDB â€” 202612031750_e907_consentimiento_seguro

```sql
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57688, 'Confirme CooperativaDB para el consentimiento E9-07.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.ConsentimientoSeguroSolicitud', N'U') IS NULL
    CREATE TABLE Credito.ConsentimientoSeguroSolicitud (
        IdSolicitud bigint NOT NULL PRIMARY KEY REFERENCES Credito.CreditoSolicitud(IdSolicitud),
        Huella char(64) NOT NULL,
        Condiciones nvarchar(max) NOT NULL CHECK (ISJSON(Condiciones,OBJECT)=1),
        RegistradoPor int NOT NULL CHECK (RegistradoPor>0),
        FechaUTC datetime2 NOT NULL DEFAULT SYSUTCDATETIME()
    );
COMMIT TRANSACTION;
```

### 8. CooperativaDB â€” 202612031751_e907_consentimiento_plan

```sql
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57689, 'Confirme CooperativaDB para el consentimiento del plan aprobado.', 1;
IF OBJECT_ID(N'Credito.ConsentimientoSeguroSolicitud', N'U') IS NULL
   OR OBJECT_ID(N'Credito.CreditoPlanDocumento', N'U') IS NULL
    THROW 57689, 'Faltan las migraciones de consentimiento y planes.', 1;
BEGIN TRANSACTION;
IF OBJECT_ID(N'Credito.ConsentimientoSeguroPlan', N'U') IS NULL
    CREATE TABLE Credito.ConsentimientoSeguroPlan (
        IdSolicitud bigint NOT NULL,
        VersionPlan smallint NOT NULL,
        Huella char(64) NOT NULL,
        Condiciones nvarchar(max) NOT NULL CHECK (ISJSON(Condiciones, OBJECT)=1),
        ReferenciaAceptacion uniqueidentifier NULL,
        RegistradoPor int NULL,
        FechaUTC datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_ConsentimientoSeguroPlan PRIMARY KEY(IdSolicitud,VersionPlan),
        CONSTRAINT FK_ConsentimientoSeguroPlan_Version FOREIGN KEY(IdSolicitud,VersionPlan)
            REFERENCES Credito.CreditoPlanDocumento(IdSolicitud,VersionPlan),
        CONSTRAINT CK_ConsentimientoSeguroPlan_Origen CHECK (
            (ReferenciaAceptacion IS NULL AND RegistradoPor IS NULL)
            OR (ReferenciaAceptacion IS NOT NULL AND RegistradoPor IS NOT NULL AND RegistradoPor>0)
        )
    );
COMMIT TRANSACTION;
```


## E9-09 - Cobro de cuotas

Las dos migraciones que siguen completan el paquete anterior; no reejecute los bloques 1-8 si ya fueron aplicados. Ejecute el bloque 9 en CooperativaDB y el bloque 10 en SeguridadDB, despues de establecer SESSION_CONTEXT como se indico arriba. E9-09 anade asignaciones de mora por pago, trazabilidad de reversos, rubros contables parametrizables y la plantilla CREDITO_PAGO; el origen institucional admitido por PlantillaAsiento es CREDITO.

Antes de ejecutar, compruebe que no hay pagos duplicados por transaccion/cuota y que existen las tablas base de E9-08/E9-11. Despues, confirme las dos tablas nuevas, FKs confiables, indices, CK_E909_CreditoCuota_Estado, plantilla contable con seis componentes y dos eventos de auditor?a activos. No active configuraci?n de cuentas de SEGUROS/IMPUESTOS sin aprobaci?n contable y cuentas auxiliares reales.

La migraci?n de Cooperativa se ensayo en CooperativaDB_E7_Actual_Lab mediante una transaccion local revertida. La prueba encontro y corrigio el origen invalido CREDITOS a CREDITO; el segundo ensayo revirtio correctamente. No se ejecuto en Azure. El bloque de SeguridadDB tambien paso un ensayo local con rollback. CooperativaDB se ejecuto dos veces en una sola transaccion local, y ambas pasadas terminaron sin error antes del rollback.

Verificaci?n posterior en CooperativaDB:

```sql
SELECT OBJECT_ID(N'Credito.CreditoCuotaPagoMora',N'U') AS PagoMora,
       OBJECT_ID(N'Credito.CreditoCuotaPagoReverso',N'U') AS PagoReverso,
       OBJECT_ID(N'Credito.CuentaPagoRubro',N'U') AS RubrosPago;
SELECT name,is_disabled,is_not_trusted
FROM sys.foreign_keys
WHERE name IN ('FK_CreditoCuotaPagoMora_Pago','FK_CreditoCuotaPagoMora_Mora',
               'FK_CreditoCuotaPagoReverso_Pago','FK_CreditoCuotaPagoReverso_Transaccion');
SELECT name,is_disabled
FROM sys.check_constraints
WHERE name='CK_E909_CreditoCuota_Estado';
SELECT p.CodigoPlantilla,p.Origen,d.Orden,d.TipoMovimiento,d.OrigenCuenta,
       d.CodigoRol,d.ComponenteImporte
FROM Contabilidad.PlantillaAsiento p
JOIN Contabilidad.PlantillaAsientoDetalle d ON d.IdPlantillaAsiento=p.IdPlantillaAsiento
WHERE p.CodigoPlantilla='CREDITO_PAGO'
ORDER BY d.Orden;
```

Debe haber tres objetos, FKs habilitadas/confiables, el check habilitado y seis detalles con origen CREDITO. En SeguridadDB:

```sql
SELECT CodigoEvento,Modulo,Severidad,EnTransaccion,Estado
FROM Auditoria.TipoEvento
WHERE CodigoEvento IN ('CRE_PAGO','CRE_CANCELADO')
ORDER BY CodigoEvento;
```

Deben existir exactamente dos eventos activos, sensibles y transaccionales.

Riesgo y reversi?n: el ?ndice ?nico falla si existe doble aplicaci?n; investigue el pago fuente antes de continuar. La actualizaci?n del check preserva estados existentes y anade PARCIAL. No elimine tablas de pago/reverso ni eventos despues de que existan operaciones; use correcciones hacia adelante y reversos financieros autorizados. Las cuentas de SEGUROS e IMPUESTOS no tienen valores por defecto: un pago con esos rubros queda rechazado hasta parametrizar cuentas correctas.

### 9. CooperativaDB ? 202612031800_e909_pagos

```sql
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57690, 'Confirme CooperativaDB para pagos E9-09.', 1;
IF OBJECT_ID(N'Credito.CreditoCuota', N'U') IS NULL
   OR OBJECT_ID(N'Credito.CreditoCuotaPago', N'U') IS NULL
   OR OBJECT_ID(N'Credito.CreditoCuotaMora', N'U') IS NULL
   OR COL_LENGTH(N'Credito.CreditoCuota', N'IdCredito') IS NULL
    THROW 57690, 'Falta el esquema base de E9-08/E9-11.', 1;
IF EXISTS (
    SELECT 1 FROM Credito.CreditoCuotaPago
    GROUP BY IdTransaccion, IdCuota HAVING COUNT_BIG(*) > 1
)
    THROW 57690, 'Hay pagos repetidos por transacción y cuota; concilie antes de continuar.', 1;
BEGIN TRANSACTION;

IF OBJECT_ID(N'Credito.CK_E909_CreditoCuota_Estado', N'C') IS NULL
BEGIN
    IF OBJECT_ID(N'Credito.CK_E908_CreditoCuota_Estado', N'C') IS NOT NULL
        ALTER TABLE Credito.CreditoCuota DROP CONSTRAINT CK_E908_CreditoCuota_Estado;
    IF OBJECT_ID(N'Credito.CK_CreditoCuota_Estado', N'C') IS NOT NULL
        ALTER TABLE Credito.CreditoCuota DROP CONSTRAINT CK_CreditoCuota_Estado;
    ALTER TABLE Credito.CreditoCuota WITH CHECK ADD CONSTRAINT CK_E909_CreditoCuota_Estado
        CHECK (Estado IN ('PAGADA','PENDIENTE','PARCIAL','VENCIDA','CANCELADA'));
END;

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CreditoCuotaPago')
               AND name=N'UX_E909_CuotaPago_Transaccion_Cuota')
    CREATE UNIQUE INDEX UX_E909_CuotaPago_Transaccion_Cuota
        ON Credito.CreditoCuotaPago(IdTransaccion,IdCuota);

IF OBJECT_ID(N'Credito.CreditoCuotaPagoMora', N'U') IS NULL
CREATE TABLE Credito.CreditoCuotaPagoMora (
    IdPagoMora bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_CreditoCuotaPagoMora PRIMARY KEY,
    IdCreditoCuotaPago bigint NOT NULL
        CONSTRAINT FK_CreditoCuotaPagoMora_Pago REFERENCES Credito.CreditoCuotaPago(IdCreditoCuotaPago),
    IdMora bigint NOT NULL
        CONSTRAINT FK_CreditoCuotaPagoMora_Mora REFERENCES Credito.CreditoCuotaMora(IdMora),
    MontoMora decimal(18,2) NOT NULL CONSTRAINT CK_CreditoCuotaPagoMora_Monto CHECK (MontoMora > 0),
    CONSTRAINT UQ_CreditoCuotaPagoMora_Pago_Mora UNIQUE(IdCreditoCuotaPago,IdMora)
);
IF COL_LENGTH(N'Credito.CreditoCuotaPagoMora',N'IdCreditoCuotaPago') IS NULL
   OR COL_LENGTH(N'Credito.CreditoCuotaPagoMora',N'IdMora') IS NULL
   OR COL_LENGTH(N'Credito.CreditoCuotaPagoMora',N'MontoMora') IS NULL
   OR NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name=N'FK_CreditoCuotaPagoMora_Pago')
   OR NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name=N'FK_CreditoCuotaPagoMora_Mora')
    THROW 57690, 'Credito.CreditoCuotaPagoMora existente incompatible.', 1;

IF OBJECT_ID(N'Credito.CreditoCuotaPagoReverso', N'U') IS NULL
CREATE TABLE Credito.CreditoCuotaPagoReverso (
    IdCreditoCuotaPago bigint NOT NULL CONSTRAINT PK_CreditoCuotaPagoReverso PRIMARY KEY
        CONSTRAINT FK_CreditoCuotaPagoReverso_Pago REFERENCES Credito.CreditoCuotaPago(IdCreditoCuotaPago),
    IdTransaccionReverso bigint NOT NULL
        CONSTRAINT FK_CreditoCuotaPagoReverso_Transaccion REFERENCES Transacciones.Transaccion(IdTransaccion),
    FechaReverso date NOT NULL,
    RegistradoPor int NOT NULL,
    FechaRegistroUTC datetime2(3) NOT NULL CONSTRAINT DF_CreditoCuotaPagoReverso_Fecha DEFAULT SYSUTCDATETIME()
);
IF COL_LENGTH(N'Credito.CreditoCuotaPagoReverso',N'IdTransaccionReverso') IS NULL
   OR NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name=N'FK_CreditoCuotaPagoReverso_Pago')
   OR NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name=N'FK_CreditoCuotaPagoReverso_Transaccion')
    THROW 57690, 'Credito.CreditoCuotaPagoReverso existente incompatible.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CreditoCuotaPagoReverso')
               AND name=N'UX_CreditoCuotaPagoReverso_Transaccion')
    CREATE UNIQUE INDEX UX_CreditoCuotaPagoReverso_Transaccion
        ON Credito.CreditoCuotaPagoReverso(IdTransaccionReverso,IdCreditoCuotaPago);

IF OBJECT_ID(N'Credito.CuentaPagoRubro', N'U') IS NULL
CREATE TABLE Credito.CuentaPagoRubro (
    IdCuentaPagoRubro bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_CuentaPagoRubro PRIMARY KEY,
    IdSubProducto int NOT NULL CONSTRAINT FK_CuentaPagoRubro_SubProducto REFERENCES ProductosFinancieros.SubProducto(IdSubProducto),
    CodigoRubro varchar(12) NOT NULL CONSTRAINT CK_CuentaPagoRubro_Rubro CHECK (CodigoRubro IN ('SEGUROS','IMPUESTOS')),
    IdCuentaContable int NOT NULL CONSTRAINT FK_CuentaPagoRubro_Cuenta REFERENCES Contabilidad.CuentasContables(IdCuentaContable),
    VigenciaDesde date NOT NULL,
    VigenciaHasta date NULL,
    IdSolicitud bigint NULL,
    CONSTRAINT CK_CuentaPagoRubro_Vigencia CHECK (VigenciaHasta IS NULL OR VigenciaHasta >= VigenciaDesde)
);
IF COL_LENGTH(N'Credito.CuentaPagoRubro',N'IdSubProducto') IS NULL
   OR COL_LENGTH(N'Credito.CuentaPagoRubro',N'CodigoRubro') IS NULL
   OR COL_LENGTH(N'Credito.CuentaPagoRubro',N'IdCuentaContable') IS NULL
   OR NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name=N'FK_CuentaPagoRubro_SubProducto')
   OR NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name=N'FK_CuentaPagoRubro_Cuenta')
    THROW 57690, 'Credito.CuentaPagoRubro existente incompatible.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'Credito.CuentaPagoRubro')
               AND name=N'UX_CuentaPagoRubro_Vigente')
    CREATE UNIQUE INDEX UX_CuentaPagoRubro_Vigente
        ON Credito.CuentaPagoRubro(IdSubProducto,CodigoRubro) WHERE VigenciaHasta IS NULL;

DECLARE @codigo varchar(30)='CREDITO_PAGO',
        @codigo_concepto varchar(30)='CRE_PAGO',
        @nombre nvarchar(100)=N'Pago de cuota de crédito';
IF NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WITH(UPDLOCK,HOLDLOCK) WHERE Codigo=@codigo)
    INSERT Contabilidad.TiposAsiento(Codigo,Nombre,Descripcion,EsManual,Estado)
    VALUES(@codigo,@nombre,@nombre,0,'A');
IF NOT EXISTS (SELECT 1 FROM Contabilidad.ConceptoContable WITH(UPDLOCK,HOLDLOCK) WHERE CodigoConcepto=@codigo_concepto)
    INSERT Contabilidad.ConceptoContable(CodigoConcepto,ConceptoDetalle,Estado)
    VALUES(@codigo_concepto,@nombre,'Activo');
IF NOT EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsiento WITH(UPDLOCK,HOLDLOCK) WHERE CodigoPlantilla=@codigo)
BEGIN
    DECLARE @tipo int=(SELECT IdTipoAsiento FROM Contabilidad.TiposAsiento
                       WHERE Codigo=@codigo AND Estado='A' AND EsManual=0);
    DECLARE @concepto int=(SELECT IdConceptoContable FROM Contabilidad.ConceptoContable
                           WHERE CodigoConcepto=@codigo_concepto AND Estado='Activo');
    IF @tipo IS NULL OR @concepto IS NULL
        THROW 57690, 'Falta tipo o concepto contable para pagos E9-09.', 1;
    INSERT Contabilidad.PlantillaAsiento
        (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado)
    VALUES(@codigo,@concepto,'CREDITO',@tipo,@nombre,1);
    DECLARE @plantilla int=CONVERT(int,SCOPE_IDENTITY());
    INSERT Contabilidad.PlantillaAsientoDetalle
        (IdPlantillaAsiento,Orden,TipoMovimiento,OrigenCuenta,IdCuentaContable,CodigoRol,ComponenteImporte)
    VALUES
        (@plantilla,1,'DEBITO','CONTRAPRODUCTO',NULL,'CAPITAL','TOTAL'),
        (@plantilla,2,'CREDITO','PRODUCTO',NULL,'CARTERA','PRINCIPAL'),
        (@plantilla,3,'CREDITO','PRODUCTO',NULL,'INTERES_POR_COBRAR','INTERES'),
        (@plantilla,4,'CREDITO','PRODUCTO',NULL,'SEGUROS_POR_PAGAR','SEGUROS'),
        (@plantilla,5,'CREDITO','PRODUCTO',NULL,'IMPUESTOS_POR_PAGAR','IMPUESTOS'),
        (@plantilla,6,'CREDITO','PRODUCTO',NULL,'INTERES_MORA','MORA');
END;
DECLARE @vigente int=(SELECT TOP(1) p.IdPlantillaAsiento
    FROM Contabilidad.PlantillaAsiento p WITH(HOLDLOCK)
    JOIN Contabilidad.TiposAsiento t WITH(HOLDLOCK) ON t.IdTipoAsiento=p.IdTipoAsiento
    WHERE p.CodigoPlantilla=@codigo AND p.Estado=1 AND t.Estado='A' AND t.EsManual=0
    ORDER BY p.VigenciaDesde DESC,p.Version DESC);
IF @vigente IS NULL OR EXISTS (
    SELECT e.Orden,e.Lado,e.Origen,e.Rol,e.Componente
    FROM (VALUES
        (1,'DEBITO','CONTRAPRODUCTO','CAPITAL','TOTAL'),
        (2,'CREDITO','PRODUCTO','CARTERA','PRINCIPAL'),
        (3,'CREDITO','PRODUCTO','INTERES_POR_COBRAR','INTERES'),
        (4,'CREDITO','PRODUCTO','SEGUROS_POR_PAGAR','SEGUROS'),
        (5,'CREDITO','PRODUCTO','IMPUESTOS_POR_PAGAR','IMPUESTOS'),
        (6,'CREDITO','PRODUCTO','INTERES_MORA','MORA')
    ) e(Orden,Lado,Origen,Rol,Componente)
    EXCEPT
    SELECT d.Orden,d.TipoMovimiento,d.OrigenCuenta,d.CodigoRol,d.ComponenteImporte
    FROM Contabilidad.PlantillaAsientoDetalle d
    WHERE d.IdPlantillaAsiento=@vigente AND d.IdCuentaContable IS NULL
) OR EXISTS (
    SELECT d.Orden,d.TipoMovimiento,d.OrigenCuenta,d.CodigoRol,d.ComponenteImporte
    FROM Contabilidad.PlantillaAsientoDetalle d
    WHERE d.IdPlantillaAsiento=@vigente AND d.IdCuentaContable IS NULL
    EXCEPT
    SELECT e.Orden,e.Lado,e.Origen,e.Rol,e.Componente
    FROM (VALUES
        (1,'DEBITO','CONTRAPRODUCTO','CAPITAL','TOTAL'),
        (2,'CREDITO','PRODUCTO','CARTERA','PRINCIPAL'),
        (3,'CREDITO','PRODUCTO','INTERES_POR_COBRAR','INTERES'),
        (4,'CREDITO','PRODUCTO','SEGUROS_POR_PAGAR','SEGUROS'),
        (5,'CREDITO','PRODUCTO','IMPUESTOS_POR_PAGAR','IMPUESTOS'),
        (6,'CREDITO','PRODUCTO','INTERES_MORA','MORA')
    ) e(Orden,Lado,Origen,Rol,Componente)
)
    THROW 57690, 'La plantilla CREDITO_PAGO es incompatible con la matriz E9-09.', 1;
IF (SELECT COUNT_BIG(*) FROM Contabilidad.PlantillaAsientoDetalle WHERE IdPlantillaAsiento=@vigente)<>6
   OR EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsientoDetalle
              WHERE IdPlantillaAsiento=@vigente AND IdCuentaContable IS NOT NULL)
    THROW 57690, 'La plantilla CREDITO_PAGO tiene detalles duplicados o cuentas fijas incompatibles.', 1;

COMMIT TRANSACTION;
GO
```

### 10. SeguridadDB ? 202612031801_e909_pagos

```sql
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57691, 'Confirme SeguridadDB para auditoría de E9-09.', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57691, 'Falta Auditoria.TipoEvento.', 1;
BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT v.CodigoEvento,v.Modulo,v.Severidad,1
FROM (VALUES ('CRE_PAGO','creditos','Sensible'),('CRE_CANCELADO','creditos','Sensible')) v(CodigoEvento,Modulo,Severidad)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH(UPDLOCK,HOLDLOCK) WHERE CodigoEvento=v.CodigoEvento
);
IF EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento
    WHERE CodigoEvento IN ('CRE_PAGO','CRE_CANCELADO')
      AND (Modulo<>'creditos' OR Severidad<>'Sensible' OR EnTransaccion<>1 OR Estado<>'A')
)
    THROW 57691, 'Los eventos de auditoría de E9-09 tienen una definición incompatible.', 1;
COMMIT TRANSACTION;
GO
```


### 11. SeguridadDB - `202612041000_e911_cuotas_vencidas`

Este script no activa el programador ni habilita `CRE_VENCER_APROBACIONES`. Registra dos tareas E9-11 inactivas y un evento de auditoria sensible. No activa valores de recargos ni escribe movimientos. Ejecute primero el bloque 12 en CooperativaDB; mantenga ambas tareas inactivas hasta certificar el laboratorio y aprobar la programacion institucional.

```sql
SET XACT_ABORT ON;
IF DB_NAME()<>N'SeguridadDB'
   OR COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57700,'Confirme SeguridadDB para CRE_CUOTAS_VENCIDAS.',1;
IF OBJECT_ID(N'Sistema.Tarea',N'U') IS NULL
   OR OBJECT_ID(N'Auditoria.TipoEvento',N'U') IS NULL
    THROW 57700,'Falta el catalogo institucional de tareas o auditoria.',1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM Sistema.Tarea WITH(UPDLOCK,HOLDLOCK)
    WHERE Codigo IN ('CRE_CUOTAS_VENCIDAS','CRE_MORA')
      AND (Estado<>'I' OR PermiteManual<>0)
)
    THROW 57701,'Una tarea E9-11 ya existe activa o admite ejecucion manual; revise antes de continuar.',1;

INSERT Sistema.Tarea(
    Codigo,Descripcion,Modulo,Programacion,PermiteManual,VentanaEsperadaMin,Estado
)
SELECT v.Codigo,v.Descripcion,v.Modulo,v.Programacion,
       v.PermiteManual,v.VentanaEsperadaMin,v.Estado
FROM (VALUES
    ('CRE_CUOTAS_VENCIDAS',N'Marca cuotas vencidas y actualiza dias de mora','Creditos',N'Diaria con fecha contable de Ecuador',0,1440,'I'),
    ('CRE_MORA',N'Devenga mora diaria sobre capital vencido por cuota','Creditos',N'Diaria despues de CRE_CUOTAS_VENCIDAS',0,1440,'I')
) v(Codigo,Descripcion,Modulo,Programacion,PermiteManual,VentanaEsperadaMin,Estado)
WHERE NOT EXISTS (
    SELECT 1 FROM Sistema.Tarea WITH(UPDLOCK,HOLDLOCK) WHERE Codigo=v.Codigo
);

INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT 'CRE_CUOTA_VENCIDA','creditos','Sensible',1
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH(UPDLOCK,HOLDLOCK)
    WHERE CodigoEvento='CRE_CUOTA_VENCIDA'
);

IF EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento
    WHERE CodigoEvento='CRE_CUOTA_VENCIDA'
      AND (Modulo<>'creditos' OR Severidad<>'Sensible' OR EnTransaccion<>1 OR Estado<>'A')
)
    THROW 57703,'El evento CRE_CUOTA_VENCIDA tiene una definicion incompatible.',1;

IF EXISTS (
    SELECT 1 FROM (VALUES ('CRE_CUOTAS_VENCIDAS'),('CRE_MORA')) v(Codigo)
    LEFT JOIN Sistema.Tarea t ON t.Codigo=v.Codigo
    WHERE t.Codigo IS NULL OR t.Estado<>'I' OR t.PermiteManual<>0
)
    THROW 57702,'Las tareas E9-11 deben quedar inactivas y sin ejecucion manual.',1;

COMMIT TRANSACTION;

SELECT Codigo,Estado,PermiteManual,Programacion
FROM Sistema.Tarea WHERE Codigo IN ('CRE_CUOTAS_VENCIDAS','CRE_MORA');
SELECT CodigoEvento,Estado,EnTransaccion
FROM Auditoria.TipoEvento WHERE CodigoEvento='CRE_CUOTA_VENCIDA';
```


### 12. CooperativaDB - `202612041001_e911_mora_idempotencia`

Esta migracion no altera importes ni registros existentes. Si detecta duplicados historicos por cuota/fecha, cancela antes de crear el indice para que se concilien manualmente.

```sql
SET XACT_ABORT ON;
IF DB_NAME()<>N'CooperativaDB'
   OR COALESCE(CONVERT(sysname,SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
    THROW 57710,'Confirme CooperativaDB para la idempotencia de mora E9-11.',1;
IF OBJECT_ID(N'Credito.CreditoCuotaMora',N'U') IS NULL
   OR COL_LENGTH(N'Credito.CreditoCuotaMora',N'IdCuota') IS NULL
   OR COL_LENGTH(N'Credito.CreditoCuotaMora',N'FechaCalculo') IS NULL
    THROW 57710,'Falta la tabla o las columnas de periodo de CreditoCuotaMora.',1;

IF EXISTS (
    SELECT 1 FROM Credito.CreditoCuotaMora
    GROUP BY IdCuota,FechaCalculo HAVING COUNT_BIG(*)>1
)
    THROW 57711,'Hay periodos de mora duplicados. Concilie manualmente antes de crear el indice.',1;

BEGIN TRANSACTION;
IF EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id=OBJECT_ID(N'Credito.CreditoCuotaMora')
      AND name=N'UX_E911_CreditoCuotaMora_Cuota_Fecha'
      AND is_unique=0
)
    THROW 57712,'El indice de idempotencia existe pero no es unico.',1;

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id=OBJECT_ID(N'Credito.CreditoCuotaMora')
      AND name=N'UX_E911_CreditoCuotaMora_Cuota_Fecha'
)
    CREATE UNIQUE INDEX UX_E911_CreditoCuotaMora_Cuota_Fecha
        ON Credito.CreditoCuotaMora(IdCuota,FechaCalculo);

IF NOT EXISTS (
    SELECT 1
    FROM sys.indexes i
    WHERE i.object_id=OBJECT_ID(N'Credito.CreditoCuotaMora')
      AND i.name=N'UX_E911_CreditoCuotaMora_Cuota_Fecha' AND i.is_unique=1
      AND (SELECT COUNT(*) FROM sys.index_columns ic
           WHERE ic.object_id=i.object_id AND ic.index_id=i.index_id AND ic.key_ordinal>0)=2
      AND EXISTS (SELECT 1 FROM sys.index_columns ic
                  WHERE ic.object_id=i.object_id AND ic.index_id=i.index_id
                    AND ic.key_ordinal=1 AND COL_NAME(ic.object_id,ic.column_id)='IdCuota')
      AND EXISTS (SELECT 1 FROM sys.index_columns ic
                  WHERE ic.object_id=i.object_id AND ic.index_id=i.index_id
                    AND ic.key_ordinal=2 AND COL_NAME(ic.object_id,ic.column_id)='FechaCalculo')
)
    THROW 57713,'El indice unico no tiene la clave (IdCuota, FechaCalculo) esperada.',1;
COMMIT TRANSACTION;

SELECT i.name AS Indice,i.is_unique,
       COL_NAME(ic.object_id,ic.column_id) AS Columna,ic.key_ordinal
FROM sys.indexes i
JOIN sys.index_columns ic ON ic.object_id=i.object_id AND ic.index_id=i.index_id
WHERE i.object_id=OBJECT_ID(N'Credito.CreditoCuotaMora')
  AND i.name=N'UX_E911_CreditoCuotaMora_Cuota_Fecha'
ORDER BY ic.key_ordinal;
GO
```


### 13. CooperativaDB - `202612071000_e908_historico_vinculos` (E9-08)

Ejecutar en CooperativaDB después de los bloques 1-12 y de revisar los diagnósticos. El script es forward-only; no cree asientos ni actualice saldos.

```sql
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
```
