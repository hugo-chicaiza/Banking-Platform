# Archivo de migraciones E9 para SSMS - SQL completo

> **NO REEJECUTAR:** el operador confirmo manualmente la ejecucion de estos 15 bloques en Azure SQL por SSMS. La ejecucion esta registrada como declaracion del operador, no como verificacion independiente; no se recibieron resultados post-migracion. Ver [e9-migraciones-confirmadas-operador-2026-12-07.md](e9-migraciones-confirmadas-operador-2026-12-07.md). Este archivo conserva SQL y diagnosticos para trazabilidad.


El corte de preparacion original fue 2026-12-07. Los scripts se copiaron desde `Backend/migrations`; los diagnosticos desde `Backend/scripts/sql/e908`. En la preparacion no se ejecuto SQL en Azure. Despues, el operador confirmo la ejecucion manual de los 15 bloques. No repetirlos. La confirmacion no demuestra por si sola que cada lote termino correctamente; no se ha hecho una consulta Azure independiente.

## Migraciones anteriores excluidas

El operador confirmo aplicadas manualmente el 2026-12-01 estas ocho; no repetir: `202612020900_e906_resolucion` (CooperativaDB), `202612012300_e906_expediente` (SeguridadDB), `202612020901_e906_resolucion` (SeguridadDB), `202612020920_e907_firmas` (CooperativaDB), `202612020921_e907_firmas` (SeguridadDB), `202612020930_e911_vencimiento_aprobaciones` (SeguridadDB), `202612020940_e907_evidencia` (CooperativaDB), `202612020941_e907_evidencia` (SeguridadDB). CRE_VENCER_APROBACIONES debe seguir inactiva.

## Diagnosticos previos, solo lectura

Ejecutar antes del DDL. Si cualquier objeto base falta o hay anomalias de datos, detenerse y coordinar con DBA/contabilidad/Ronald. `VERIFICAR_AUXILIARES` no significa asiento conciliado.

### 1. Confirmar sesion CooperativaDB

```sql
USE [CooperativaDB];
IF DB_NAME() <> N'CooperativaDB' THROW 57680, 'Confirme CooperativaDB.', 1;
EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'CooperativaDB';
SELECT DB_NAME() AS BaseConfirmada, CONVERT(sysname,SESSION_CONTEXT(N'migration_database')) AS Contexto;
-- Ambas columnas deben indicar CooperativaDB.
```

### 2. Prevalidar reconstruccion historica

```sql
-- Prevalidación de solo lectura. Ejecutar en una copia autorizada o en CooperativaDB.
-- El resultado no aplica reclasificaciones ni actualiza créditos.
SET NOCOUNT ON;

;WITH Desembolsos AS (
    SELECT d.IdSolicitud, COUNT_BIG(*) AS Cantidad,
           SUM(d.MontoDesembolsado) AS MontoDesembolsado,
           MIN(CAST(d.FechaDesembolso AS date)) AS FechaDesembolso
    FROM Credito.CreditoDesembolso d
    WHERE d.Estado='DESEMBOLSADO'
    GROUP BY d.IdSolicitud
), Cuotas AS (
    SELECT c.IdSolicitud, COUNT_BIG(*) AS Cantidad,
           SUM(c.CapitalOriginal) AS CapitalOriginal,
           SUM(c.CapitalOriginal-c.CapitalAbonado) AS CapitalPendiente,
           SUM(CASE WHEN c.Estado='VENCIDA' AND c.CapitalAbonado<c.CapitalOriginal THEN 1 ELSE 0 END) AS CuotasVencidas
    FROM Credito.CreditoCuota c
    GROUP BY c.IdSolicitud
)
SELECT s.IdSolicitud, d.Cantidad AS Desembolsos, s.Monto AS MontoAprobado,
       d.MontoDesembolsado, q.Cantidad AS Cuotas, q.CapitalOriginal,
       q.CapitalPendiente, q.CuotasVencidas, d.FechaDesembolso,
       CASE
           WHEN d.Cantidad<>1 THEN 'DESEMBOLSO_MULTIPLE'
           WHEN s.Estado<>'DESEMBOLSADA' THEN 'ESTADO_INCONSISTENTE'
           WHEN s.IdSubProducto IS NULL THEN 'SUBPRODUCTO_FALTANTE'
           WHEN d.MontoDesembolsado<>s.Monto THEN 'PRINCIPAL_INCONSISTENTE'
           WHEN q.Cantidad IS NULL THEN 'CUOTAS_FALTANTES'
           WHEN q.CapitalOriginal<>d.MontoDesembolsado THEN 'PLAN_INCONSISTENTE'
           ELSE 'VERIFICAR_AUXILIARES'
       END AS Resultado
FROM Desembolsos d
JOIN Credito.CreditoSolicitud s ON s.IdSolicitud=d.IdSolicitud
LEFT JOIN Cuotas q ON q.IdSolicitud=s.IdSolicitud
ORDER BY s.IdSolicitud;
```

### 3. Diagnosticar auxiliares antes de migrar

```sql
-- Solo lectura, compatible con el esquema previo a E9-08.
-- Ejecutar en CooperativaDB antes de cualquier migración E9.
SET NOCOUNT ON;
IF DB_NAME() <> N'CooperativaDB'
    THROW 57734, 'Ejecute el diagnóstico legado en CooperativaDB.', 1;
IF OBJECT_ID(N'Credito.CreditoDesembolso', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.MovimientosContables', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.AsientoContable', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.CuentasContables', N'U') IS NULL
    THROW 57735, 'Faltan tablas legadas de crédito o del mayor contable.', 1;

-- Fotografía previa de asientos ligados a cada operación. La consulta completa
-- de bandas, referencias IdCredito y espejos de reverso se ejecuta después de
-- crear el esquema base, con conciliar_auxiliares_historicos.sql.
SELECT d.IdSolicitud,d.IdDesembolso,d.Estado AS EstadoDesembolso,
       d.IdTransaccionDesembolso,d.MontoDesembolsado,
       COUNT_BIG(m.IdMovimientoContable) AS MovimientosOrigen,
       COUNT(DISTINCT a.IdAsientoContable) AS AsientosOrigen,
       COUNT(DISTINCT CASE WHEN a.Estado NOT IN ('CONTABILIZADO','REVERSADO')
                           THEN a.IdAsientoContable END) AS AsientosPendientes,
       COUNT(DISTINCT CASE WHEN a.TotalDebito<>a.TotalCredito
                           THEN a.IdAsientoContable END) AS AsientosDescuadrados,
       SUM(CASE WHEN a.Estado='CONTABILIZADO'
                 AND (c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%')
                 AND m.TipoMovimiento='DEBITO' THEN m.Monto
                WHEN a.Estado='CONTABILIZADO'
                 AND (c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%')
                 AND m.TipoMovimiento='CREDITO' THEN -m.Monto
                ELSE CONVERT(decimal(18,2),0) END) AS PrincipalRegistradoEnOrigen,
       CASE WHEN d.IdTransaccionDesembolso IS NULL THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS FaltaTransaccionOrigen,
       CASE WHEN COUNT_BIG(m.IdMovimientoContable)=0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS MovimientosNoLocalizados,
       CASE WHEN d.Estado<>'DESEMBOLSADO' THEN CONVERT(bit,NULL)
            WHEN SUM(CASE WHEN a.Estado='CONTABILIZADO'
                           AND (c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%')
                          THEN CONVERT(bigint,1) ELSE 0 END)=0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS SinCuentaCartera1402_1404,
       CASE WHEN d.Estado='REVERSADO' THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS ReversadoRequiereConciliacionCompleta,
       CASE WHEN d.Estado='DESEMBOLSADO'
                 AND COALESCE(SUM(CASE WHEN a.Estado='CONTABILIZADO'
                                        AND (c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%')
                                        AND m.TipoMovimiento='DEBITO' THEN m.Monto
                                       WHEN a.Estado='CONTABILIZADO'
                                        AND (c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%')
                                        AND m.TipoMovimiento='CREDITO' THEN -m.Monto
                                       ELSE CONVERT(decimal(18,2),0) END),0)<>d.MontoDesembolsado
            THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS PrincipalNoCuadra
FROM Credito.CreditoDesembolso d
LEFT JOIN Contabilidad.MovimientosContables m ON m.IdTransaccion=d.IdTransaccionDesembolso
LEFT JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
LEFT JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=m.IdCuentaContable
WHERE d.Estado IN ('DESEMBOLSADO','REVERSADO')
GROUP BY d.IdSolicitud,d.IdDesembolso,d.Estado,d.IdTransaccionDesembolso,d.MontoDesembolsado
ORDER BY d.IdSolicitud,d.IdDesembolso;
```

### 4. Confirmar sesion SeguridadDB

```sql
USE [SeguridadDB];
IF DB_NAME() <> N'SeguridadDB' THROW 57681, 'Confirme SeguridadDB.', 1;
EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'SeguridadDB';
SELECT DB_NAME() AS BaseConfirmada, CONVERT(sysname,SESSION_CONTEXT(N'migration_database')) AS Contexto;
-- Ambas columnas deben indicar SeguridadDB.
```

### Criterio de parada

No continuar si hay solicitudes con desembolsos multiples, importes/principal inconsistentes, cuotas faltantes, estado no compatible, huerfanos o asignacion ambigua. El estado de las cuatro referencias sin asiento visto antes pertenece a un ensayo sintetico revertido; no demuestra el estado del mayor institucional. No fabricar/reasignar asientos.

## Orden global y dependencias

| Orden | Base | Migracion | Espera/condicion |
|---:|---|---|---|
|1|CooperativaDB|`202612031700_e908_credito`|Esquema E9-01, solicitud/cliente/producto/agencia/cuenta; revisar cambios de Ronald.|
|2|CooperativaDB|`202612031710_e908_plan_estructurado`|Despues de 1 y existencia de CreditoPlanDocumento.|
|3|CooperativaDB|`202612031720_e907_validacion_evidencia`|Tabla de evidencia existente; coordinar contrato de desembolso.|
|4|CooperativaDB|`202612031730_e908_reverso`|Despues de 1, cuotas compatibles; coordinar Ronald.|
|5|SeguridadDB|`202612031731_e908_reverso`|Catalogo institucional verificado y #4 compatible.|
|6|CooperativaDB|`202612031740_e908_reconstruccion_historica`|**Retener** hasta diagnostico limpio y conciliacion de origen con contabilidad/Ronald.|
|7|CooperativaDB|`202612031750_e907_consentimiento_seguro`|Puede ir independiente de conciliacion tras verificar tabla de solicitudes.|
|8|CooperativaDB|`202612031751_e907_consentimiento_plan`|Despues de 2 y 7; FK a version guardada.|
|9|CooperativaDB|`202612031800_e909_pagos`|**Esperar revision/correcciones de Ronald**; bloque de pagos.|
|10|SeguridadDB|`202612031801_e909_pagos`|Junto a #9, catalogo de auditoria aprobado.|
|11|SeguridadDB|`202612041000_e911_cuotas_vencidas`|No activa tareas; conservarlas inactivas.|
|12|CooperativaDB|`202612041001_e911_mora_idempotencia`|Revisar duplicados y esperar cambios de pagos/mora de Ronald.|
|13|CooperativaDB|`202612071000_e908_historico_vinculos`|**Retener** hasta #6, conciliacion y revision de guards de #663.|
|14|CooperativaDB|`202612071010_e909_estados_reverso`|Despues de #9; **esperar revision de Ronald**; agrega snapshots de estado para reverso exacto.|
|15|SeguridadDB|`202612071011_e909_certificado_cancelacion`|Despues de #10; **esperar revision de Ronald**; agrega evento de auditoria del certificado.|

#1-5 son DDL de E9-08; aunque no hacen por si solos conciliacion, coordinar antes con Ronald por posible evolucion de esquema. No hay transaccion distribuida: ejecutar un bloque y verificar antes del siguiente.

## Migraciones completas

### 1. CooperativaDB  - `202612031700_e908_credito`

### SQL completo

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

### 2. CooperativaDB  - `202612031710_e908_plan_estructurado`

### SQL completo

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

### 3. CooperativaDB  - `202612031720_e907_validacion_evidencia`

### SQL completo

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

### 4. CooperativaDB  - `202612031730_e908_reverso`

### SQL completo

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

### 5. SeguridadDB  - `202612031731_e908_reverso`

### SQL completo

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

### 6. CooperativaDB  - `202612031740_e908_reconstruccion_historica`

### SQL completo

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
          IdAgencia char(3) COLLATE DATABASE_DEFAULT NOT NULL,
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

### 7. CooperativaDB  - `202612031750_e907_consentimiento_seguro`

### SQL completo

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

### 8. CooperativaDB  - `202612031751_e907_consentimiento_plan`

### SQL completo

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

### 9. CooperativaDB  - `202612031800_e909_pagos`

### SQL completo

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

### 10. SeguridadDB  - `202612031801_e909_pagos`

### SQL completo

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

### 11. SeguridadDB  - `202612041000_e911_cuotas_vencidas`

### SQL completo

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

### 12. CooperativaDB  - `202612041001_e911_mora_idempotencia`

### SQL completo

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

### 13. CooperativaDB  - `202612071000_e908_historico_vinculos`

### SQL completo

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

### 14. CooperativaDB - `202612071010_e909_estados_reverso`

```sql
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
```

### 15. SeguridadDB - `202612071011_e909_certificado_cancelacion`

```sql
SET XACT_ABORT ON;
IF COALESCE(CONVERT(sysname, SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57751, 'Confirme SeguridadDB para el certificado E9-09.', 1;
IF OBJECT_ID(N'Auditoria.TipoEvento', N'U') IS NULL
    THROW 57751, 'Falta Auditoria.TipoEvento.', 1;

BEGIN TRANSACTION;
INSERT Auditoria.TipoEvento(CodigoEvento,Modulo,Severidad,EnTransaccion)
SELECT v.CodigoEvento,v.Modulo,v.Severidad,1
FROM (VALUES ('CRE_CERTIFICADO_CANCELACION', 'creditos', 'Sensible')) v(CodigoEvento,Modulo,Severidad)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento WITH(UPDLOCK,HOLDLOCK) WHERE CodigoEvento=v.CodigoEvento
);
IF EXISTS (
    SELECT 1 FROM Auditoria.TipoEvento
    WHERE CodigoEvento='CRE_CERTIFICADO_CANCELACION'
      AND (Modulo<>'creditos' OR Severidad<>'Sensible' OR EnTransaccion<>1 OR Estado<>'A')
)
    THROW 57751, 'La auditoría del certificado E9-09 tiene una definición incompatible.', 1;
COMMIT TRANSACTION;
```

## Verificacion posterior, solo lectura

### A. Esquema/FK/CHECK y catalogos

```sql
SELECT OBJECT_ID(N'Credito.Credito',N'U') AS Credito, OBJECT_ID(N'Credito.CreditoEvento',N'U') AS Historial, OBJECT_ID(N'Credito.ConsentimientoSeguroSolicitud',N'U') AS ConsentimientoSolicitud, OBJECT_ID(N'Credito.ConsentimientoSeguroPlan',N'U') AS ConsentimientoPlan, COL_LENGTH(N'Credito.CreditoPlanDocumento',N'PlanEstructurado') AS PlanEstructurado, COL_LENGTH(N'Credito.CreditoEvidenciaDesembolso',N'ValidadoPor') AS EvidenciaValidada;
SELECT name,is_disabled,is_not_trusted FROM sys.foreign_keys WHERE name IN ('FK_CreditoCuota_Credito','FK_CreditoDesembolso_Credito','FK_ConsentimientoSeguroPlan_Version');
SELECT name,is_disabled,is_not_trusted FROM sys.check_constraints WHERE name IN ('CK_E908_PlanEstructurado','CK_E908_ValidacionEvidencia','CK_E908_CreditoCuota_Estado','CK_ConsentimientoSeguroPlan_Origen');
-- Esperado: objetos presentes; FKs/CHECK relevantes habilitados y confiables (0,0).

-- En SeguridadDB: operaci?n de reverso
SELECT CodigoTransaccion,Estado,BaseObjetivo,PermisoAprobacion,EsSensible FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='CRE-REVERSO';
-- Esperado: una operaci?n activa con permiso cre-desembolsar:reversar.
SELECT CodigoTarea,Estado,PermiteManual FROM Seguridad.TareaProgramada WHERE CodigoTarea IN ('CRE_CUOTAS_VENCIDAS','CRE_MORA','CRE_VENCER_APROBACIONES');
-- Esperado: inactivas; no arrancar scheduler.
```

### Verificacion adicional de E9-09 (por base)

```sql
-- CooperativaDB: ambas columnas guardan el estado anterior para reverso exacto
SELECT COL_LENGTH(N'Credito.CreditoCuotaPago',N'EstadoCuotaAnterior') AS EstadoCuotaAnterior,
       COL_LENGTH(N'Credito.CreditoCuotaPago',N'EstadoCreditoAnterior') AS EstadoCreditoAnterior;
-- Esperado: ambos valores no NULL (longitud de la columna).
```

```sql
-- SeguridadDB: auditoria del certificado de cancelacion
SELECT CodigoEvento,Modulo,Severidad,EnTransaccion,Estado
FROM Auditoria.TipoEvento WHERE CodigoEvento='CRE_CERTIFICADO_CANCELACION';
-- Esperado: una fila creditos/Sensible/1/A.
```

### B. Diagnostico posterior de vinculos historicos

```sql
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
```

### C. Conciliacion de auxiliares historica (solo lectura)

```sql
-- Solo lectura. Ejecutar en CooperativaDB antes de la reconstrucción y después
-- del bloque de vínculos. Incluye desembolsos activos y reversados, así como
-- créditos reconstruidos sin desembolso localizable. No filtra por IdCredito.
SET NOCOUNT ON;
IF DB_NAME() <> N'CooperativaDB'
    THROW 57731, 'Ejecute la conciliación en CooperativaDB.', 1;
IF OBJECT_ID(N'Credito.CreditoDesembolso', N'U') IS NULL
   OR OBJECT_ID(N'Credito.Credito', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.MovimientosContables', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.AsientoContable', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.CuentasContables', N'U') IS NULL
    THROW 57732, 'Faltan objetos E9-08 o del mayor contable para conciliar.', 1;

;WITH Desembolsos AS (
    SELECT d.IdDesembolso,d.IdSolicitud,d.Estado AS EstadoDesembolso,
           d.IdCredito AS IdCreditoDesembolso,d.IdTransaccionDesembolso,
           d.MontoDesembolsado,
           SUM(CASE WHEN d.Estado='DESEMBOLSADO' THEN CONVERT(bigint,1) ELSE 0 END)
             OVER (PARTITION BY d.IdSolicitud) AS DesembolsosActivosSolicitud,
           CASE WHEN d.IdTransaccionDesembolso IS NULL THEN CONVERT(bigint,0)
                ELSE COUNT_BIG(*) OVER (PARTITION BY d.IdTransaccionDesembolso) END AS UsosTransaccionOrigen
    FROM Credito.CreditoDesembolso d
    WHERE d.Estado IN ('DESEMBOLSADO','REVERSADO')
), Base AS (
    -- El IdCredito del desembolso es la relación primaria; la solicitud solo
    -- aporta el IdCredito esperado para señalar referencias nulas/cruzadas.
    SELECT d.IdDesembolso,d.IdSolicitud,d.EstadoDesembolso,
           d.IdCreditoDesembolso,c.IdCredito AS IdCreditoPorReferencia,
           cs.IdCredito AS IdCreditoEsperado,d.IdTransaccionDesembolso,
           d.MontoDesembolsado,c.MontoOriginal AS MontoCredito,
           d.DesembolsosActivosSolicitud,d.UsosTransaccionOrigen,
           CONVERT(varchar(24),'DESEMBOLSO') AS TipoRegistro
    FROM Desembolsos d
    LEFT JOIN Credito.Credito c ON c.IdCredito=d.IdCreditoDesembolso
    LEFT JOIN Credito.Credito cs ON cs.IdSolicitud=d.IdSolicitud

    UNION ALL

    -- No omitir créditos reconstructidos aunque ya no tengan un desembolso
    -- con estado DESEMBOLSADO/REVERSADO localizable.
    SELECT NULL,c.IdSolicitud,CONVERT(varchar(20),NULL),NULL,c.IdCredito,
           c.IdCredito,NULL,NULL,c.MontoOriginal,CONVERT(bigint,0),CONVERT(bigint,0),
           CONVERT(varchar(24),'CREDITO_SIN_DESEMBOLSO')
    FROM Credito.Credito c
    WHERE NOT EXISTS (
        SELECT 1 FROM Credito.CreditoDesembolso d
        WHERE d.IdSolicitud=c.IdSolicitud AND d.Estado IN ('DESEMBOLSADO','REVERSADO')
    )
), Cuotas AS (
    SELECT q.IdSolicitud,COUNT_BIG(*) AS CantidadCuotas,
           SUM(q.CapitalOriginal) AS CapitalCuotas,
           SUM(CASE WHEN q.IdCredito IS NULL THEN CONVERT(bigint,1) ELSE 0 END) AS CuotasSinVinculo,
           SUM(CASE WHEN c.IdCredito IS NOT NULL AND q.IdCredito IS NOT NULL
                         AND q.IdCredito<>c.IdCredito THEN CONVERT(bigint,1) ELSE 0 END) AS CuotasConVinculoIncorrecto
    FROM Credito.CreditoCuota q
    LEFT JOIN Credito.Credito c ON c.IdSolicitud=q.IdSolicitud
    GROUP BY q.IdSolicitud
), Transacciones AS (
    SELECT DISTINCT IdTransaccionDesembolso AS IdTransaccion
    FROM Base WHERE IdTransaccionDesembolso IS NOT NULL
), AsientosOrigen AS (
    SELECT t.IdTransaccion,a.IdAsientoContable
    FROM Transacciones t
    JOIN Contabilidad.AsientoContable a ON a.IdTransaccion=t.IdTransaccion

    UNION

    SELECT DISTINCT t.IdTransaccion,a.IdAsientoContable
    FROM Transacciones t
    JOIN Contabilidad.MovimientosContables m ON m.IdTransaccion=t.IdTransaccion
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
), LineasMayor AS (
    -- Asiento original, incluso cuando su estado ya cambió a REVERSADO.
    SELECT t.IdTransaccion,m.IdMovimientoContable,m.IdCuentaContable,
           m.TipoMovimiento,m.Monto,m.IdAsientoContable,
           a.IdAsientoContable AS IdAsientoEncontrado,
           a.Estado,a.IdAsientoReversion,a.TotalDebito,a.TotalCredito
    FROM Transacciones t
    LEFT JOIN Contabilidad.MovimientosContables m ON m.IdTransaccion=t.IdTransaccion
    LEFT JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable

    UNION ALL

    -- Incluir líneas del asiento fuente cuya IdTransaccion histórica sea NULL.
    SELECT o.IdTransaccion,m.IdMovimientoContable,m.IdCuentaContable,
           m.TipoMovimiento,m.Monto,m.IdAsientoContable,a.IdAsientoContable,
           a.Estado,a.IdAsientoReversion,a.TotalDebito,a.TotalCredito
    FROM AsientosOrigen o
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=o.IdAsientoContable
    LEFT JOIN Contabilidad.MovimientosContables m
      ON m.IdAsientoContable=o.IdAsientoContable AND m.IdTransaccion IS NULL

    UNION ALL

    -- Asientos espejo: IdAsientoReversion del espejo referencia al original.
    SELECT o.IdTransaccion,m.IdMovimientoContable,m.IdCuentaContable,
           m.TipoMovimiento,m.Monto,m.IdAsientoContable,
           a.IdAsientoContable,a.Estado,a.IdAsientoReversion,a.TotalDebito,a.TotalCredito
    FROM AsientosOrigen o
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoReversion=o.IdAsientoContable
    JOIN Contabilidad.MovimientosContables m ON m.IdAsientoContable=a.IdAsientoContable
), Mayor AS (
    SELECT l.IdTransaccion,
           COUNT_BIG(l.IdMovimientoContable) AS Movimientos,
           COUNT(DISTINCT CASE WHEN l.Estado='CONTABILIZADO' THEN l.IdAsientoContable END) AS AsientosContabilizados,
           COUNT(DISTINCT CASE WHEN l.Estado NOT IN ('CONTABILIZADO','REVERSADO') THEN l.IdAsientoContable END) AS AsientosPendientes,
           COUNT(DISTINCT CASE WHEN l.Estado='REVERSADO' THEN l.IdAsientoContable END) AS AsientosReversados,
           COUNT(DISTINCT CASE WHEN l.IdAsientoReversion IS NOT NULL THEN l.IdAsientoContable END) AS AsientosEspejo,
           COUNT(DISTINCT CASE WHEN l.TotalDebito<>l.TotalCredito THEN l.IdAsientoContable END) AS AsientosDescuadrados,
           SUM(CASE WHEN l.IdMovimientoContable IS NOT NULL AND l.IdAsientoEncontrado IS NULL THEN CONVERT(bigint,1) ELSE 0 END) AS MovimientosSinAsiento,
           SUM(CASE WHEN l.IdMovimientoContable IS NOT NULL AND cc.IdCuentaContable IS NULL THEN CONVERT(bigint,1) ELSE 0 END) AS MovimientosSinCuenta,
           SUM(CASE WHEN l.Estado='CONTABILIZADO'
                     AND (cc.CodigoCuenta LIKE '1402%' OR cc.CodigoCuenta LIKE '1404%')
                    THEN CONVERT(bigint,1) ELSE 0 END) AS LineasCarteraContabilizadas,
           SUM(CASE WHEN l.Estado IN ('CONTABILIZADO','REVERSADO')
                     AND (cc.CodigoCuenta LIKE '1402%' OR cc.CodigoCuenta LIKE '1404%')
                     AND l.TipoMovimiento='DEBITO' THEN l.Monto
                    WHEN l.Estado IN ('CONTABILIZADO','REVERSADO')
                     AND (cc.CodigoCuenta LIKE '1402%' OR cc.CodigoCuenta LIKE '1404%')
                     AND l.TipoMovimiento='CREDITO' THEN -l.Monto
                    ELSE CONVERT(decimal(18,2),0) END) AS PrincipalNetoContabilizado
    FROM LineasMayor l
    LEFT JOIN Contabilidad.CuentasContables cc ON cc.IdCuentaContable=l.IdCuentaContable
    GROUP BY l.IdTransaccion
)
SELECT b.TipoRegistro,b.IdSolicitud,b.IdDesembolso,b.EstadoDesembolso,
       b.IdCreditoDesembolso,b.IdCreditoPorReferencia,b.IdCreditoEsperado,
       b.IdTransaccionDesembolso,b.MontoDesembolsado,b.MontoCredito,
       b.DesembolsosActivosSolicitud,b.UsosTransaccionOrigen,
       q.CantidadCuotas,q.CapitalCuotas,q.CuotasSinVinculo,q.CuotasConVinculoIncorrecto,
       COALESCE(m.Movimientos,0) AS MovimientosMayor,
       COALESCE(m.AsientosContabilizados,0) AS AsientosContabilizados,
       COALESCE(m.AsientosPendientes,0) AS AsientosPendientes,
       COALESCE(m.AsientosReversados,0) AS AsientosReversados,
       COALESCE(m.AsientosEspejo,0) AS AsientosEspejo,
       COALESCE(m.AsientosDescuadrados,0) AS AsientosDescuadrados,
       COALESCE(m.MovimientosSinAsiento,0) AS MovimientosSinAsiento,
       COALESCE(m.MovimientosSinCuenta,0) AS MovimientosSinCuenta,
       COALESCE(m.LineasCarteraContabilizadas,0) AS LineasCartera1402_1404,
       COALESCE(m.PrincipalNetoContabilizado,0) AS PrincipalNetoContabilizado,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.IdCreditoEsperado IS NULL THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS CreditoNoReconstruido,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.IdCreditoDesembolso IS NULL THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS DesembolsoSinVinculoIdCredito,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.IdCreditoDesembolso IS NOT NULL
                  AND b.IdCreditoDesembolso<>b.IdCreditoEsperado THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS VinculoDesembolsoCruzado,
       CASE WHEN b.TipoRegistro='CREDITO_SIN_DESEMBOLSO' THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS CreditoSinDesembolsoExitoso,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.EstadoDesembolso='DESEMBOLSADO'
                  AND b.DesembolsosActivosSolicitud<>1 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS DesembolsosActivosMultiples,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.IdTransaccionDesembolso IS NULL THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS FaltaTransaccionOrigen,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.UsosTransaccionOrigen>1 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS TransaccionOrigenDuplicada,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND COALESCE(q.CantidadCuotas,0)=0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS CuotasAusentes,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND q.CapitalCuotas<>b.MontoDesembolsado THEN CONVERT(bit,1)
            ELSE CONVERT(bit,0) END AS CapitalCuotasNoCuadra,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND COALESCE(q.CuotasSinVinculo,0)>0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS CuotasSinVinculoIdCredito,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND COALESCE(q.CuotasConVinculoIncorrecto,0)>0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS CuotasConVinculoCruzado,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND COALESCE(m.Movimientos,0)=0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS AsientoNoLocalizado,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND COALESCE(m.MovimientosSinAsiento,0)>0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS MovimientoSinCabecera,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.EstadoDesembolso='REVERSADO'
                  AND COALESCE(m.AsientosEspejo,0)=0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS ReversoSinAsientoEspejo,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND COALESCE(m.LineasCarteraContabilizadas,0)=0 THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS CarteraSinMapeo1402_1404,
       CASE WHEN b.TipoRegistro='DESEMBOLSO' AND b.MontoDesembolsado IS NOT NULL
                  AND COALESCE(m.PrincipalNetoContabilizado,0) <>
                      CASE WHEN b.EstadoDesembolso='REVERSADO' THEN CONVERT(decimal(18,2),0) ELSE b.MontoDesembolsado END
                  THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS PrincipalMayorNoCuadra,
       CASE WHEN b.IdCreditoEsperado IS NOT NULL AND b.MontoCredito IS NOT NULL
                  AND b.MontoCredito<>b.MontoDesembolsado THEN CONVERT(bit,1) ELSE CONVERT(bit,0) END AS MontoCreditoNoCuadra
FROM Base b
LEFT JOIN Cuotas q ON q.IdSolicitud=b.IdSolicitud
LEFT JOIN Mayor m ON m.IdTransaccion=b.IdTransaccionDesembolso
ORDER BY b.IdSolicitud,b.IdDesembolso;

-- Cuotas huérfanas o cruzadas que no se pueden asociar a un desembolso/credito
-- por solicitud; quedan separadas para que tampoco desaparezcan del diagnóstico.
SELECT q.IdSolicitud,q.IdCredito,q.Numero,q.CapitalOriginal,q.Estado,
       c.IdSolicitud AS SolicitudDelCreditoVinculado,
       cs.IdCredito AS IdCreditoEsperado,
       CASE WHEN q.IdCredito IS NULL THEN 'CUOTA_SIN_IDCREDITO'
            WHEN c.IdCredito IS NULL THEN 'CUOTA_IDCREDITO_INEXISTENTE'
            WHEN cs.IdCredito IS NULL THEN 'CUOTA_SOLICITUD_SIN_CREDITO'
            WHEN q.IdCredito<>cs.IdCredito THEN 'CUOTA_VINCULADA_A_OTRO_CREDITO'
            ELSE 'CUOTA_VINCULADA' END AS ResultadoVinculoCuota
FROM Credito.CreditoCuota q
LEFT JOIN Credito.Credito c ON c.IdCredito=q.IdCredito
LEFT JOIN Credito.Credito cs ON cs.IdSolicitud=q.IdSolicitud
WHERE q.IdCredito IS NULL OR c.IdCredito IS NULL
   OR cs.IdCredito IS NULL OR q.IdCredito<>cs.IdCredito
ORDER BY q.IdSolicitud,q.Numero;

-- Detalle de cartera 1402/1404 por solicitud, desembolso y cuenta, incluyendo
-- las líneas del espejo contable cuando la operación fue reversada.
;WITH Origen AS (
    SELECT d.IdDesembolso,d.IdSolicitud,d.Estado AS EstadoDesembolso,
           d.IdCredito,d.IdTransaccionDesembolso
    FROM Credito.CreditoDesembolso d
    WHERE d.Estado IN ('DESEMBOLSADO','REVERSADO')
), AsientosOrigen AS (
    SELECT o.IdDesembolso,o.IdSolicitud,o.EstadoDesembolso,o.IdCredito,
           o.IdTransaccionDesembolso,a.IdAsientoContable
    FROM Origen o
    JOIN Contabilidad.AsientoContable a ON a.IdTransaccion=o.IdTransaccionDesembolso

    UNION

    SELECT DISTINCT o.IdDesembolso,o.IdSolicitud,o.EstadoDesembolso,o.IdCredito,
           o.IdTransaccionDesembolso,a.IdAsientoContable
    FROM Origen o
    JOIN Contabilidad.MovimientosContables m ON m.IdTransaccion=o.IdTransaccionDesembolso
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
), Lineas AS (
    SELECT o.IdDesembolso,o.IdSolicitud,o.EstadoDesembolso,o.IdCredito,
           o.IdTransaccionDesembolso,m.IdMovimientoContable,m.IdCuentaContable,
           m.TipoMovimiento,m.Monto,a.Estado AS EstadoAsiento
    FROM Origen o
    JOIN Contabilidad.MovimientosContables m ON m.IdTransaccion=o.IdTransaccionDesembolso
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
    UNION ALL
    SELECT ao.IdDesembolso,ao.IdSolicitud,ao.EstadoDesembolso,ao.IdCredito,
           ao.IdTransaccionDesembolso,m.IdMovimientoContable,m.IdCuentaContable,
           m.TipoMovimiento,m.Monto,a.Estado
    FROM AsientosOrigen ao
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=ao.IdAsientoContable
    LEFT JOIN Contabilidad.MovimientosContables m
      ON m.IdAsientoContable=ao.IdAsientoContable AND m.IdTransaccion IS NULL
    UNION ALL
    SELECT ao.IdDesembolso,ao.IdSolicitud,ao.EstadoDesembolso,ao.IdCredito,
           ao.IdTransaccionDesembolso,m.IdMovimientoContable,m.IdCuentaContable,
           m.TipoMovimiento,m.Monto,a.Estado
    FROM AsientosOrigen ao
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoReversion=ao.IdAsientoContable
    JOIN Contabilidad.MovimientosContables m ON m.IdAsientoContable=a.IdAsientoContable
)
SELECT l.IdSolicitud,l.IdDesembolso,l.EstadoDesembolso,l.IdCredito,
       l.IdTransaccionDesembolso,l.IdCuentaContable,c.CodigoCuenta,
       COUNT_BIG(*) AS Lineas,
       SUM(CASE WHEN l.EstadoAsiento IN ('CONTABILIZADO','REVERSADO') AND l.TipoMovimiento='DEBITO' THEN l.Monto
                WHEN l.EstadoAsiento IN ('CONTABILIZADO','REVERSADO') AND l.TipoMovimiento='CREDITO' THEN -l.Monto
                ELSE CONVERT(decimal(18,2),0) END) AS PrincipalNetoPorCuenta
FROM Lineas l
JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=l.IdCuentaContable
WHERE c.CodigoCuenta LIKE '1402%' OR c.CodigoCuenta LIKE '1404%'
GROUP BY l.IdSolicitud,l.IdDesembolso,l.EstadoDesembolso,l.IdCredito,
         l.IdTransaccionDesembolso,l.IdCuentaContable,c.CodigoCuenta
ORDER BY l.IdSolicitud,c.CodigoCuenta;
```

### Resultados esperados y riesgos

Sin huerfanos ni discrepancias: Credito, Desembolso y Cuota enlazan el mismo IdCredito e IdSolicitud; no omitir filas por IdCredito nulo. FKs/CHECKs con is_disabled=0/is_not_trusted=0. Conciliacion sin `ASIENTO_LEGADO_NO_LOCALIZADO`, `PRINCIPAL_NO_CUBIERTO` ni `REVISAR_PAGOS_Y_MAPEO_DE_BANDAS`; filas con estas banderas exigen mayor institucional/E2-01. En creditos activos, verificar principal y cuotas; en reversados, original y espejo deben neutralizarse por referencia trazable. Revisar cardinalidad para no contar un asiento compartido varias veces.

PR #661 confirma ejecucion de migraciones reales de firmas y plan estructurado en un SQL Server temporal aislado, con verificacion de recuperacion y conservacion del PDF; no aplico Azure ni el paquete entero. En #663, CI/Sonar/Ruff y 7 pruebas estaticas de contrato pasaron; el job "Aplicar migraciones en una copia" quedo `skipping`. Las migraciones #13-#15 no tienen evidencia de ejecucion en motor SQL real en este corte; #14/#15 vienen de #662 y su job de migracion en copia quedo `skipping`. No se ejecuto Azure SQL. Los bloques 6/13 son los de mayor riesgo: #6 reconstruye historial; #13 puede abortar por validaciones globales, incluso en creditos fuera del conjunto candidato. No suavizar guardas. No hay `down` de estos bloques: ante fallo, detenerse, revisar transaccion/catalogo y corregir hacia adelante con DBA; no usar DROP generico ni inventar asientos.
