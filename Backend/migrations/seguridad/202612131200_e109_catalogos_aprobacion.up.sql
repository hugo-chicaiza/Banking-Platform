/* E1-09 #109 AC 3 · Canales y denominaciones pasan por la cola de aprobación (SeguridadDB).
   Aditiva y repetible. Aplicar antes de desplegar el backend que la usa. */
INSERT Seguridad.TransaccionesInterfaz
    (CodigoTransaccion, NombreTransaccion, Modulo, BaseObjetivo, RolesEjecucion, PermisoAprobacion, EsSensible, Estado)
SELECT v.Codigo, v.Nombre, 'Catalogos', 'cooperativa', N'["ADMIN"]', 'parametros:aprobar', 1, 'A'
FROM (VALUES
    ('CAT-EDITAR-CANAL', N'Configurar canal'),
    ('CAT-EDITAR-DENOMINACION', N'Configurar denominación')
) AS v (Codigo, Nombre)
WHERE NOT EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz AS t WHERE t.CodigoTransaccion = v.Codigo);
