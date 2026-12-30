# SEG-I04.1 · MFA de personal con WorkOS

## Alcance pendiente de aprobación del equipo

Mantener PERSONAL_MFA_OBLIGATORIO=false. La vía ordinaria propuesta es Passkey en Hosted AuthKit con MFA Required. WorkOS exige verificación del usuario mediante PIN o biometría en ese flujo. El método devuelto al canjear el código **no identifica una llave física concreta ni demuestra que la credencial sea no exportable**. No afirmar cumplimiento de hardware ni de AAL3. TOTP tampoco acredita hardware ni resistencia al phishing.

El backend no recibe amr, acr o una constancia nativa de TOTP por sesión. Los eventos agregados y el alta de un factor no acreditan su uso. Ver [WorkOS MFA](https://workos.com/docs/authkit/mfa) y [Passkeys](https://workos.com/docs/authkit/passkeys).

## Configuración y aprobación por entidad

1. Verificar en el entorno del cliente que Hosted AuthKit tenga MFA Required, passkeys habilitadas, TOTP disponible y el dominio correcto. Comprobar las reglas efectivas de organización, dominio y SSO. La aplicación no puede inferir la configuración del panel desde el JWT. Verificar permisos de la clave existente para listar factores, crear desafíos y verificarlos. No se requieren claves de otro proveedor.
2. Consultar GET /api/v1/parametros/SEG_POLITICA_ROLES. Interpretar valorActual.valor como JSON y conservar toda la configuración vigente. El esquema ConfiguracionPerfilesMFA del [contrato](seg-i04.openapi.json) incorpora politica.excepcion_totp, lista de perfiles elegibles para TOTP. Ausente o vacía exige passkey. ADMIN y privilegiados quedan excluidos de las excepciones.
3. POST /api/v1/parametros/SEG_POLITICA_ROLES/valores con valor (JSON completo serializado de hasta 500 caracteres) y vigenciaDesde (AAAA-MM-DD), sin idAgencia. Esperar 202 con idSolicitud y aprobación PAR-EDITAR en E0-08. La política debe estar activa. PERSONAL_ROLES_EXCEPCION_TOTP limita los perfiles autorizables mediante nombres exactos separados por comas. Dejar vacía por defecto. Todos los roles del titular deben estar en ambas listas.
4. POST /api/v1/usuarios/{idUsuario}/excepcion-mfa recibe horas (entero de 1 a 24), motivo (10 a 300 caracteres) y controles (20 a 500). Devuelve 202 con idSolicitud. Solicitud y resolución independientes en E0-08, por dos ADMIN globales sin CAJERO ni ASESOR con seg:mfa:solicitar y seg:mfa:aprobar respectivamente. Sin encargos ni intervención del titular. Exigir controles compensatorios revisados. La excepción sustituye la passkey por contraseña y TOTP, nunca permite un solo factor.
5. GET /api/v1/usuarios/{idUsuario}/excepcion-mfa requiere ADMIN global y uno de esos permisos. Devuelve idSolicitud, desdeUtc, hastaUtc, controles y dentroDePlazo de la última excepción aplicada. El plazo por sí solo no autoriza acceso. Consultar pendientes y motivo en E0-08. Ejecutar el [diagnóstico de solo lectura](seg-i04-mfa-diagnostico.sql) por base y entidad. No ejecutar DDL sin revisar los catálogos.

## Contrato de login para frontend

- Mantener GET /api/v1/auth/login y el callback de Hosted AuthKit. Con la política estricta en QA aislada, el servidor valida cliente, firma, organización, titular, sesión, vigencia y método del canje reciente (máximo 300 segundos), sin suplantación. Passkey continúa el flujo habitual. SSO, Magic Auth, OAuth y métodos ausentes quedan fuera de este alcance.
- Tras contraseña y excepción vigente, el callback redirige a /login?mfa=totp. No entrega sesión. El navegador conserva temporalmente __Host-seg009 (Secure, HttpOnly, SameSite=Strict). El desafío es nuevo y requiere un código sin usar de la aplicación autenticadora. Si AuthKit ya pidió un código, esperar el siguiente. Solo se admite un factor TOTP inequívoco.
- Enviar POST /api/v1/auth/totp con credenciales de navegador y JSON {"codigo":"123456"}. No enviar identificadores ni comprobantes. Ante 204 consultar /api/v1/auth/me y abrir la página inicial. Ante 401 reiniciar el ingreso. Tratar 403, 422, 429 y 503 mediante el cliente central. Mostrar el código de soporte copiable de traceId o X-Request-Id. No persistir códigos ni cookies en almacenamiento local.
- Conservar el vínculo al cliente, sesión, titular, organización e instante original durante la renovación. Para TOTP verificar vigencia de la misma solicitud y permanencia del factor. Una cookie anterior a la activación requiere nuevo login. Probar tamaño de cookies y compatibilidad del navegador con el dominio real.

## QA pendiente

Ensayar con cuentas de prueba de dos entidades y personal administrativo desde oficina y remoto. Validar acceso con passkey, rechazo sin segundo factor, caducidad, repetición, factor eliminado, sustitución de solicitud, cambio de roles, revocación y ausencia de acceso cruzado. Verificar que el contador solo vuelve a cero después del acceso completo. Correlacionar los registros LOGIN y E0-08 por entidad y Trace ID. No registrar códigos, comprobantes, tokens ni datos de titulares. Validar continuidad de todos los perfiles antes de proponer activación. Las pruebas con dobles no sustituyen esta evidencia.
