/* E8-09 · Alertas de seguridad (SeguridadDB). Aditiva. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57950,'Falta confirmar la base destino de E8-09.',1;
IF DB_NAME()<>N'SeguridadDB' THROW 57950,'La migracion requiere SeguridadDB.',1;
BEGIN TRANSACTION;

 /* 1. Catalogo de eventos: asegurar los eventos de las 7 reglas y agregar los de E8-09 */
 INSERT Auditoria.TipoEvento (CodigoEvento, Modulo, Severidad, EnTransaccion)
 SELECT e.CodigoEvento, e.Modulo, e.Severidad, e.EnTransaccion
 FROM (VALUES
     ('ACCESO_DENEGADO', 'seguridad', 'Seguridad', 0),
     ('APR_AUTOAPROBACION_INTENTO', 'aprobaciones', 'Seguridad', 1),
     ('LOGIN', 'seguridad', 'Seguridad', 0),
     ('REVERSAR_TRANSACCION', 'transacciones', 'Sensible', 1),
     ('TRX_RECHAZADA', 'transacciones', 'Sensible', 0),
     ('AUD_INTEGRIDAD_ROTA', 'auditoria', 'Seguridad', 0),
     ('SIS_TAREA_SIN_EJECUTAR', 'sistema', 'Seguridad', 0),
     ('AUD_ALERTA_LECTURA', 'auditoria', 'Informativo', 0),
     ('AUD_ALERTA_REVISION', 'auditoria', 'Sensible', 0),
     ('AUD_REGLA_ALERTA_ACTUALIZADA', 'auditoria', 'Seguridad', 1)
 ) AS e(CodigoEvento, Modulo, Severidad, EnTransaccion)
 WHERE NOT EXISTS (
     SELECT 1 FROM Auditoria.TipoEvento WITH (UPDLOCK, HOLDLOCK)
     WHERE CodigoEvento = e.CodigoEvento
 );

 /* 2. Reglas de alerta configurables */
 IF OBJECT_ID(N'Auditoria.ReglaAlerta', N'U') IS NULL
 BEGIN
     CREATE TABLE Auditoria.ReglaAlerta (
         Codigo                varchar(50)   NOT NULL CONSTRAINT PK_Auditoria_ReglaAlerta PRIMARY KEY,
         Nombre                nvarchar(120) NOT NULL,
         Descripcion           nvarchar(300) NOT NULL,
         CodigoEvento          varchar(100)  NOT NULL CONSTRAINT FK_ReglaAlerta_TipoEvento REFERENCES Auditoria.TipoEvento(CodigoEvento),
         FiltroResultado       varchar(20)   NULL,
         FiltroTexto           nvarchar(100) NULL,
         CantidadMinima        int           NOT NULL CONSTRAINT CK_ReglaAlerta_Cantidad CHECK (CantidadMinima >= 1),
         VentanaMinutos        int           NOT NULL CONSTRAINT CK_ReglaAlerta_Ventana CHECK (VentanaMinutos >= 1),
         AgruparPor            varchar(20)   NOT NULL CONSTRAINT CK_ReglaAlerta_AgruparPor CHECK (AgruparPor IN ('Usuario', 'IP', 'Agencia', 'Ninguno')),
         Estado                char(1)       NOT NULL CONSTRAINT DF_ReglaAlerta_Estado DEFAULT ('A') CONSTRAINT CK_ReglaAlerta_Estado CHECK (Estado IN ('A', 'I')),
         FechaActualizacionUTC datetime2(3)  NOT NULL CONSTRAINT DF_ReglaAlerta_Fecha DEFAULT (SYSUTCDATETIME())
     );
 END;

 /* 3. Alertas generadas (inmutables salvo revision Nueva -> Revisada) */
 IF OBJECT_ID(N'Auditoria.Alerta', N'U') IS NULL
 BEGIN
     CREATE TABLE Auditoria.Alerta (
         IdAlerta         bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_Auditoria_Alerta PRIMARY KEY,
         CodigoRegla      varchar(50)   NOT NULL CONSTRAINT FK_Alerta_ReglaAlerta REFERENCES Auditoria.ReglaAlerta(Codigo),
         ValorGrupo       nvarchar(100) NOT NULL,
         InicioVentanaUTC datetime2(3)  NOT NULL,
         FinVentanaUTC    datetime2(3)  NOT NULL,
         PrimerEventoId   int           NOT NULL,
         UltimoEventoId   int           NOT NULL,
         CantidadEventos  int           NOT NULL CONSTRAINT CK_Alerta_Cantidad CHECK (CantidadEventos >= 1),
         Estado           varchar(20)   NOT NULL CONSTRAINT DF_Alerta_Estado DEFAULT ('Nueva') CONSTRAINT CK_Alerta_Estado CHECK (Estado IN ('Nueva', 'Revisada')),
         RevisadaPor      int           NULL CONSTRAINT FK_Alerta_RevisadaPor REFERENCES Organizacion.Usuarios(UsuarioID),
         NotaRevision     nvarchar(500) NULL,
         FechaCreacionUTC datetime2(3)  NOT NULL CONSTRAINT DF_Alerta_FechaCreacion DEFAULT (SYSUTCDATETIME()),
         FechaRevisionUTC datetime2(3)  NULL,
         CONSTRAINT UQ_Alerta_Regla_Grupo_Ventana UNIQUE (CodigoRegla, ValorGrupo, InicioVentanaUTC)
     );
     CREATE INDEX IX_Alerta_Estado_Fecha
         ON Auditoria.Alerta (Estado, FechaCreacionUTC DESC, IdAlerta DESC);
 END;

 /* 4. Eventos asociados a cada alerta para su detalle */
 IF OBJECT_ID(N'Auditoria.AlertaEvento', N'U') IS NULL
 BEGIN
     CREATE TABLE Auditoria.AlertaEvento (
         IdAlerta    bigint NOT NULL CONSTRAINT FK_AlertaEvento_Alerta REFERENCES Auditoria.Alerta(IdAlerta),
         AuditoriaID int    NOT NULL,
         CONSTRAINT PK_Auditoria_AlertaEvento PRIMARY KEY (IdAlerta, AuditoriaID)
     );
 END;

 /* 5. Triggers de no eliminacion e inmutabilidad (dbo ignora DENY) */
 IF OBJECT_ID(N'Auditoria.trg_Alerta_NoEliminar', N'TR') IS NULL
 EXEC(N'
 CREATE TRIGGER Auditoria.trg_Alerta_NoEliminar
 ON Auditoria.Alerta
 AFTER DELETE
 AS
 BEGIN
     SET NOCOUNT ON;
     IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
     THROW 57951, ''Las alertas de seguridad no se pueden eliminar.'', 1;
 END;
 ');

 IF OBJECT_ID(N'Auditoria.trg_AlertaEvento_NoEliminar', N'TR') IS NULL
 EXEC(N'
 CREATE TRIGGER Auditoria.trg_AlertaEvento_NoEliminar
 ON Auditoria.AlertaEvento
 AFTER UPDATE, DELETE
 AS
 BEGIN
     SET NOCOUNT ON;
     IF NOT EXISTS (SELECT 1 FROM deleted) RETURN;
     THROW 57952, ''Los eventos de una alerta no se modifican ni se eliminan.'', 1;
 END;
 ');

 IF OBJECT_ID(N'Auditoria.trg_Alerta_Inmutable', N'TR') IS NULL
 EXEC(N'
 CREATE TRIGGER Auditoria.trg_Alerta_Inmutable
 ON Auditoria.Alerta
 AFTER UPDATE
 AS
 BEGIN
     SET NOCOUNT ON;
     IF NOT EXISTS (SELECT 1 FROM inserted) RETURN;
     IF EXISTS (
         SELECT 1
         FROM inserted i
         JOIN deleted d ON d.IdAlerta = i.IdAlerta
         WHERE i.CodigoRegla <> d.CodigoRegla
            OR i.ValorGrupo <> d.ValorGrupo
            OR i.InicioVentanaUTC <> d.InicioVentanaUTC
            OR i.FinVentanaUTC <> d.FinVentanaUTC
            OR i.PrimerEventoId <> d.PrimerEventoId
            OR i.UltimoEventoId <> d.UltimoEventoId
            OR i.CantidadEventos <> d.CantidadEventos
            OR i.FechaCreacionUTC <> d.FechaCreacionUTC
            OR d.Estado = ''Revisada''
     )
     THROW 57953, ''Solo se puede registrar la revision de una alerta.'', 1;
 END;
 ');

 /* 6. Semilla de las 7 reglas de seguridad */
 INSERT Auditoria.ReglaAlerta (
     Codigo, Nombre, Descripcion, CodigoEvento, FiltroResultado, FiltroTexto,
     CantidadMinima, VentanaMinutos, AgruparPor, Estado
 )
 SELECT r.Codigo, r.Nombre, r.Descripcion, r.CodigoEvento, r.FiltroResultado, r.FiltroTexto,
        r.CantidadMinima, r.VentanaMinutos, r.AgruparPor, r.Estado
 FROM (VALUES
     ('ACCESOS_DENEGADOS_USUARIO', N'Accesos denegados repetidos por usuario',
      N'Detecta multiples respuestas 401/403 asociadas al mismo usuario en una ventana corta.',
      'ACCESO_DENEGADO', 'Fallido', NULL, 5, 15, 'Usuario', 'A'),
     ('AUTOAPROBACION_INTENTO', N'Intento de autoaprobacion',
      N'Detecta cualquier intento de aprobar una solicitud creada por el mismo usuario.',
      'APR_AUTOAPROBACION_INTENTO', 'Fallido', NULL, 1, 60, 'Usuario', 'A'),
     ('LOGIN_FALLIDO_ORIGEN', N'Inicios de sesion fallidos desde un origen',
      N'Detecta intentos repetidos de inicio de sesion fallidos desde la misma direccion IP.',
      'LOGIN', 'Fallido', NULL, 5, 15, 'IP', 'A'),
     ('REVERSOS_CAJERO_DIA', N'Reversos acumulados en el dia por operador',
      N'Detecta multiples reversos de transacciones registrados en una jornada diaria por usuario.',
      'REVERSAR_TRANSACCION', 'Exitoso', NULL, 3, 1440, 'Usuario', 'A'),
     ('RAFAGA_RECHAZOS_LIMITE', N'Rafaga de operaciones rechazadas por limite',
      N'Detecta rafagas de transacciones rechazadas por exceder limites institucionales (codigo 61).',
      'TRX_RECHAZADA', NULL, N'codigo=61', 5, 10, 'Agencia', 'A'),
     ('INTEGRIDAD_BITACORA_ROTA', N'Fallo de verificacion de integridad',
      N'Alerta inmediata ante cualquier ruptura detectada en la cadena de hash de la bitacora.',
      'AUD_INTEGRIDAD_ROTA', 'Fallido', NULL, 1, 60, 'Ninguno', 'A'),
     ('TAREA_O_RELEVO_ATRASADO', N'Tarea programada o relevo atrasado',
      N'Alerta cuando el vigilante reporta una tarea activa fuera de su ventana esperada.',
      'SIS_TAREA_SIN_EJECUTAR', 'Fallido', NULL, 1, 60, 'Ninguno', 'A')
 ) AS r(Codigo, Nombre, Descripcion, CodigoEvento, FiltroResultado, FiltroTexto,
        CantidadMinima, VentanaMinutos, AgruparPor, Estado)
 WHERE NOT EXISTS (
     SELECT 1 FROM Auditoria.ReglaAlerta WITH (UPDLOCK, HOLDLOCK)
     WHERE Codigo = r.Codigo
 );

 /* 7. Tarea programada AUD_EVALUAR_ALERTAS */
 INSERT Sistema.Tarea (Codigo, Descripcion, Modulo, Programacion, Estado, PermiteManual, VentanaEsperadaMin)
 SELECT t.Codigo, t.Descripcion, t.Modulo, t.Programacion, t.Estado, t.PermiteManual, t.VentanaEsperadaMin
 FROM (VALUES
     ('AUD_EVALUAR_ALERTAS', 'Evalua reglas de alertas de seguridad sobre la bitacora de auditoria.', 'auditoria', '0 */5 * * * *', 'A', 1, 15)
 ) AS t(Codigo, Descripcion, Modulo, Programacion, Estado, PermiteManual, VentanaEsperadaMin)
 WHERE NOT EXISTS (
     SELECT 1 FROM Sistema.Tarea WITH (UPDLOCK, HOLDLOCK)
     WHERE Codigo = t.Codigo
 );

 /* 8. Operacion de aprobacion doble para cambio de reglas de alerta */
 INSERT Seguridad.TransaccionesInterfaz (CodigoTransaccion, NombreTransaccion, Modulo, BaseObjetivo, RolesEjecucion, PermisoAprobacion, EsSensible, Estado)
 SELECT 'AUD-REGLA-ALERTA', N'Cambiar reglas de alerta', 'Auditoria', 'seguridad', N'["ADMIN"]', 'parametros:aprobar', 1, 'A'
 WHERE NOT EXISTS (
     SELECT 1 FROM Seguridad.TransaccionesInterfaz WITH (UPDLOCK, HOLDLOCK)
     WHERE CodigoTransaccion = 'AUD-REGLA-ALERTA'
 );

COMMIT TRANSACTION;
