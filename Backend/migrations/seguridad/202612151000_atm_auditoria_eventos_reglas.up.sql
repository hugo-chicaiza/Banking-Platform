/* ATM · Eventos faltantes del catálogo y 4 reglas de alerta (SeguridadDB). Repetible.
   ATM_CUADRE ya lo emite el código pero no estaba en el catálogo; ATM_AUTH_*, ATM_CAMBIO_PIN
   y ATM_CONSULTA son nuevos. Requiere 202611191400, 202612061610 y 202612041400. */
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57209,'Falta confirmar la base destino de la migracion.',1;
IF OBJECT_ID('Auditoria.TipoEvento','U') IS NULL THROW 57209,'Falta Auditoria.TipoEvento (202611191000).',1;
IF OBJECT_ID('Auditoria.ReglaAlerta','U') IS NULL THROW 57209,'Falta Auditoria.ReglaAlerta (202612041400).',1;
BEGIN TRANSACTION;
MERGE Auditoria.TipoEvento AS d USING (VALUES
  ('ATM_CUADRE', 'atm', 'Sensible', 1),
  ('ATM_CAMBIO_PIN', 'atm', 'Sensible', 0),
  ('ATM_AUTH_FALLIDA', 'atm', 'Seguridad', 0),
  ('ATM_AUTH_BLOQUEO', 'atm', 'Seguridad', 0),
  ('ATM_CONSULTA', 'atm', 'Informativo', 0)
) AS o(CodigoEvento, Modulo, Severidad, EnTransaccion) ON d.CodigoEvento=o.CodigoEvento
WHEN MATCHED THEN UPDATE SET Modulo=o.Modulo, Severidad=o.Severidad, EnTransaccion=o.EnTransaccion
WHEN NOT MATCHED THEN INSERT(CodigoEvento, Modulo, Severidad, EnTransaccion) VALUES(o.CodigoEvento, o.Modulo, o.Severidad, o.EnTransaccion);

INSERT Auditoria.ReglaAlerta (
    Codigo, Nombre, Descripcion, CodigoEvento, FiltroResultado, FiltroTexto,
    CantidadMinima, VentanaMinutos, AgruparPor, Estado
)
SELECT r.Codigo, r.Nombre, r.Descripcion, r.CodigoEvento, r.FiltroResultado, r.FiltroTexto,
       r.CantidadMinima, r.VentanaMinutos, r.AgruparPor, r.Estado
FROM (VALUES
    ('ATM_CUADRE_DIFERENCIA', N'Cuadre de ATM con diferencia',
     N'Alerta ante cualquier arqueo de ATM con sobrante o faltante.',
     'ATM_CUADRE', 'Exitoso', N'estado=CON_DIFERENCIA', 1, 60, 'Ninguno', 'A'),
    ('ATM_REVERSOS_REPETIDOS', N'Reversos repetidos desde un terminal',
     N'Detecta varios reversos de ATM desde la misma direccion IP en una hora.',
     'ATM_REVERSO', 'Exitoso', NULL, 3, 60, 'IP', 'A'),
    ('ATM_AUTH_FALLIDA_RAFAGA', N'Rafaga de autenticaciones fallidas en un terminal',
     N'Detecta intentos repetidos de tarjeta o PIN fallidos desde la misma direccion IP.',
     'ATM_AUTH_FALLIDA', 'Fallido', NULL, 5, 10, 'IP', 'A'),
    ('ATM_FUERA_DE_SERVICIO', N'ATM fuera de servicio',
     N'Alerta cuando un terminal pasa a estado fuera de servicio.',
     'ATM_TERMINAL_EDITADO', 'Exitoso', N'nuevo=I', 1, 60, 'Ninguno', 'A')
) AS r(Codigo, Nombre, Descripcion, CodigoEvento, FiltroResultado, FiltroTexto,
       CantidadMinima, VentanaMinutos, AgruparPor, Estado)
WHERE NOT EXISTS (
    SELECT 1 FROM Auditoria.ReglaAlerta WITH (UPDLOCK, HOLDLOCK) WHERE Codigo = r.Codigo
);
COMMIT TRANSACTION;
