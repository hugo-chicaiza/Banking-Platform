# SEG-I04.1 · MFA de personal con Hosted AuthKit

## Alcance pendiente de aprobación del equipo

Mantener PERSONAL_MFA_OBLIGATORIO=false hasta completar la revisión de alcance, los catálogos y el QA en entorno aislado. Con la política local desactivada se conserva el comportamiento de acceso previo. La política Required del proveedor se mantiene en WorkOS.

En un inicio nuevo de Hosted AuthKit con MFA Required, la verificación del usuario satisface MFA para passkeys. En el flujo de contraseña, WorkOS exige la segunda verificación antes de completar el ingreso. El servidor confía en esa garantía únicamente tras canjear el código con PKCE y validar el token y la sesión. La garantía depende de la configuración efectiva del proveedor. No hay una señal de Required consultable en el JWT. Verificar el panel y los cambios de política antes de la activación y durante la operación. Si no se puede garantizar Required, mantener deshabilitada la vía de excepción y suspender la activación.

El método de inicio no identifica un factor TOTP concreto ni acredita su instante de verificación. Una passkey tampoco demuestra que se usó un dispositivo físico determinado, una llave no exportable o AAL3. El backend no deduce factores a partir del enrolamiento, eventos, auth_time, roles ni atributos estáticos. La garantía de Required del entorno no se extiende a SSO. Referencias de [MFA de WorkOS](https://workos.com/docs/authkit/mfa) y [passkeys](https://workos.com/docs/authkit/passkeys).

## Configuración y aprobación por entidad

1. Verificar en el cliente correcto que Hosted AuthKit tenga MFA Required y passkeys habilitadas. Revisar las reglas de dominio, organización y SSO. Conservar las claves, el dominio de registro y la URI de retorno actuales. No se requieren nuevas credenciales ni permisos de desafíos para el login.
2. Consultar GET /api/v1/parametros/SEG_POLITICA_ROLES. Interpretar valorActual.valor como JSON y conservar toda la configuración vigente. El esquema ConfiguracionPerfilesMFA del [contrato](seg-i04.openapi.json) incorpora politica.excepcion_authkit, lista de perfiles elegibles para la vía de contraseña de Hosted AuthKit. Ausente o vacía exige passkey. ADMIN y privilegiados quedan excluidos de las excepciones.
3. POST /api/v1/parametros/SEG_POLITICA_ROLES/valores con valor (JSON completo serializado de hasta 500 caracteres) y vigenciaDesde (AAAA-MM-DD), sin idAgencia. Esperar 202 con idSolicitud y aprobación PAR-EDITAR en E0-08. La política debe estar activa para usar la excepción. E0-08 permite preparar el valor con activa=false. PERSONAL_ROLES_EXCEPCION_AUTHKIT limita los perfiles autorizables mediante nombres exactos separados por comas. Dejar vacía por defecto. Todos los roles del titular deben estar en ambas listas.
4. POST /api/v1/usuarios/{idUsuario}/excepcion-mfa recibe horas (entero de 1 a 24), motivo (10 a 300 caracteres) y controles (20 a 500). Devuelve 202 con idSolicitud. Solicitud y resolución independientes en E0-08, por dos ADMIN globales sin CAJERO ni ASESOR con seg:mfa:solicitar y seg:mfa:aprobar respectivamente. Sin encargos ni intervención del titular. Exigir controles compensatorios revisados. La excepción admite contraseña solo dentro de Hosted AuthKit con MFA Required. Nunca exime de MFA.
5. GET /api/v1/usuarios/{idUsuario}/excepcion-mfa requiere ADMIN global y uno de esos permisos. Devuelve idSolicitud, desdeUtc, hastaUtc, controles, dentroDePlazo y revocadaPorCorte de la última excepción aplicada. El plazo por sí solo no autoriza acceso. Consultar pendientes y motivo en E0-08. Ejecutar el [diagnóstico de solo lectura](seg-i04-mfa-diagnostico.sql) por base y entidad. No ejecutar DDL sin revisar los catálogos.

## Contrato de login para frontend

- Conservar GET /api/v1/auth/login y GET /api/v1/auth/callback. El backend conserva state, PKCE, max_age=0 y return_to seguro. AuthKit presenta las verificaciones. El navegador recibe la cookie de sesión existente y continúa con GET /api/v1/auth/me. Eliminar cualquier pantalla, redirección o llamada de confirmación TOTP específica de SEG-009. Los desafíos de otras operaciones sensibles se mantienen.
- La política estricta acepta Passkey en el canje reciente y Password únicamente con excepción vigente. Se rechazan métodos desconocidos, SSO, OAuth, Magic Auth, suplantación e ingresos de más de 300 segundos. Validar firma, emisor, cliente, sesión, organización, usuario y vigencia local. La renovación conserva la decisión sellada original, sin acreditar un nuevo MFA. Las cookies previas sin decisión válida requieren nuevo ingreso.
- Cada acceso por excepción exige el mismo idSolicitud de la sesión y la decisión aplicada en la entidad, aprobación independiente, plazo válido, perfiles habilitados y ausencia de corte posterior. Un corte revoca el acceso aunque dentroDePlazo sea verdadero. Mostrar revocadaPorCorte con prioridad. La sustitución de la aprobación nunca prolonga la sesión anterior.
- Usar el cliente habitual y el soporte copiable de traceId o X-Request-Id. No enviar códigos al backend ni registrar cookies o tokens.

## QA pendiente

Ensayar con dos entidades y cuentas de prueba en oficina y remoto. Probar acceso administrativo por passkey, contraseña con y sin aprobación, cancelación en Hosted AuthKit, expiración, corte, sustitución de solicitud, pérdida de perfil y renovación. Confirmar que un ingreso incompleto no reinicia intentos. Correlacionar LOGIN y E0-08 por entidad y Trace ID. Verificar que no se solicita otro código en frontend. Las pruebas con dobles no sustituyen esta evidencia. No declarar acreditación de hardware o factor individual.

## Preparación de 1.7.0 sin activar la política

1. Ejecutar seg-i04-mfa-diagnostico.sql en cada base con el contexto RLS autorizado de la entidad. Confirmar visibilidad, contexto y vigencias. En CooperativaDB verificar una definición Texto sensible global vigente. Si hay inicios futuros, claves duplicadas o una política sin objeto completo, detenerse y revisar con el responsable.
2. Trabajar sobre una copia del JSON vigente obtenida por el canal autorizado. Con TipoPolitica=5, TipoExcepcion SQL NULL indica ausencia y 0 indica null explícito. En ambos casos proponer únicamente el cambio de esa propiedad a una lista vacía. Si ya existe una lista, conservarla. Detenerse con otros tipos. Conservar todas las propiedades y activa=false. Comparar el documento completo antes de solicitar, porque PAR-EDITAR recibe un reemplazo completo y no fusiona propiedades. No truncar si supera 500 caracteres.
3. En QA aislada usar una fecha posterior al inicio vigente y no anterior a hoy. Confirmar que la aprobación independiente cierra el intervalo previo el día anterior y vincula la nueva versión al mismo parámetro y a la solicitud. Revisar correlación del Trace ID en éxito y error y aislamiento con otra entidad. No registrar el JSON. Mantener ambos interruptores desactivados hasta concluir integración y QA.
4. La prueba unitaria test_e008_authkit.py cubre preparación y aplicación con conexión simulada. Quedan por verificar la cola, los permisos efectivos, los triggers y RLS en laboratorio.

## SeguridadDB · 202612301904 · una-vez

1. Antes del despliegue autorizado, confirmar la base con el ejecutor E0-01 y repetir el diagnóstico por entidad. Se requieren E0-08, SEG-I04 (202612281002), las políticas activas FILTER y BLOCK de las cuatro tablas propias y la clave única de SolicitudAprobacion por (IdEntidad, IdSolicitud). Confirmar permisos efectivos del servicio para usuarios, sesiones y aprobaciones. Esta entrega no concede permisos.
2. Aplicar 202612301904_seg_i04_mfa.up.sql una sola vez antes del backend 1.7.0. Reservar una ventana para los bloqueos de esquema y validación de claves. El ejecutor fija migration_database. No encadenar 202612281004. Se reutilizan su contrato de columnas anulables y el registro común de TransaccionesInterfaz. Un esquema histórico completo compatible se conserva. Un esquema parcial o registro incompatible requiere revisión.
3. Las columnas enlazan la excepción del usuario y la sesión con la solicitud de su misma entidad. Las FK no conceden acceso. El backend comprueba titular, operación, organización, resolución, aplicación y plazo. El alta del código común no activa ninguna política. No hay migración en CooperativaDB.
4. Después del cambio, comprobar por cada IdEntidad los cinco resultados OK, la única operación SEG-MFA-EXCEPCION, sus permisos y el estado de las políticas. Comparar recuentos de usuarios, sesiones y aprobaciones con la línea base. Ensayar en QA la aprobación separada, el rechazo de referencias cruzadas y la correlación de éxito y error con el Trace ID central. El cliente debe usar el código de soporte existente sin exponer contenido de la solicitud.
5. Para revertir, detener escrituras y retirar el backend dependiente. Ejecutar 202612301904_seg_i04_mfa.down.sql una vez mediante el mismo ejecutor. La propiedad SEG_I04_202612301904 de la restricción distingue columnas nuevas (bit 1) y registro nuevo (bit 2). Las comprobaciones temporales validan todas las entidades sin desactivar RLS. Si existe uso que impide revertir, conservar los datos y detener el despliegue para revisión. No eliminar solicitudes ni forzar la reversión. Repetir el diagnóstico y comparar con la línea base.

Desde Backend, ejecutar en SQL Server local aislado con ODBC 18 y autenticación integrada:

    python tests/integration/seg_i04_mfa_lab.py

El laboratorio crea y retira una base sintética Lab1068 con dos entidades. Cubre precondiciones, repetición, fallo transaccional, compatibilidad histórica, plazo, aislamiento y reversión. No sustituye el ensayo con la configuración institucional y el proveedor.
