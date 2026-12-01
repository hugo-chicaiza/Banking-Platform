# E9-07 — copias firmadas y archivo físico

Esta rama depende de las versiones de plan y del protocolo de recuperación de E9-06. El asesor creador, con acceso efectivo cre-documento y agencia de la solicitud, puede registrar pagaré o contrato firmado para la versión vigente de una solicitud aprobada. Se conserva el historial por versión. El PDF se limita a 5 MB, se valida por formato y estructura, pasa ClamAV privado, y se almacena cifrado con SHA-256 en ServicioDocumentos. La referencia física usa un UUID. El backend registra la declaración del asesor sobre un documento firmado externamente. Esta operación no genera ni verifica una firma electrónica.

## SQL para SSMS

Aplicar después de las migraciones E9-06. En CooperativaDB, verificar Credito.CreditoPlanDocumento y definir SESSION_CONTEXT(N'migration_database') igual a CooperativaDB. Ejecutar el [up de firmas](../migrations/cooperativa/202612020920_e907_firmas.up.sql) y comprobar que devuelve el ID de Credito.CreditoFirmaSolicitud. En SeguridadDB prevalidar Auditoria.TipoEvento, definir el contexto igual a SeguridadDB y ejecutar el [up del evento](../migrations/seguridad/202612020921_e907_firmas.up.sql). Debe devolver CRE_DOCUMENTO_FIRMADO, A, 1. Los down invierten el orden, requieren retirar el emisor, reconciliar reservas y drenar el relay, y rechazan el borrado cuando hay historial.

## Integraciones pendientes

Generar pagaré y contrato requiere las plantillas y versiones aprobadas por la institución. Completar la validación de desembolso exige la ruta de E9-08 y las fuentes oficiales de garantía constituida y seguro aceptado. Las tablas de garantes o tarifas de seguro por sí solas no acreditan esos hechos. Verificar también el alcance de cre-documento y el rol en QA. Ejercer carga maliciosa, reintento sin duplicado, recuperación SQL/MongoDB y expedientes de otra agencia en el entorno aislado, con ClamAV privado.
