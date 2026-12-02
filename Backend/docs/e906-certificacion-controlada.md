# E9-06 · Certificación controlada de autorización

El 2026-12-01 se autorizó integrar E9-06 con certificación controlada si se preservan los controles institucionales. La habilitación operativa requiere asignar cre-solicitar:aprobar a los aprobadores correspondientes en WorkOS y verificar su nivel y agencia.

Las pruebas HTTP usan app.main, TraceIdMiddleware, AccesoDenegadoMiddleware, las dependencias de sesión, organización, rol y permiso, y la revalidación vigente de membresía y permiso. Se controlan las respuestas del SDK y las lecturas SQL de identidad y negocio. Se comprueban el rechazo sin permiso en la sesión o en el rol vigente, agencia fuera de alcance, nivel insuficiente, creador, deudor y garante. Las rutas usan slugs declarados en el catálogo local de la aplicación. La ausencia del permiso remoto se traduce en denegación durante la petición.

La prueba de comité comprueba revisión con el primer voto, rechazo del voto duplicado y aprobación con el segundo actor. El laboratorio 46773299650 comprueba concurrencia con dos conexiones reales a SQL Server, rollback, recuperación de PDF huérfano y reintento íntegro con MongoDB real. Las seis migraciones se verificaron de solo lectura y no se reaplicaron.

La certificación controlada deja pendiente el recorrido con cuentas reales una vez habilitadas las asignaciones en WorkOS. Mantener abierta la issue #30 hasta verificar la habilitación efectiva.
