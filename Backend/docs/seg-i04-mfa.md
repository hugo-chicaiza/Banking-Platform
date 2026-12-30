# SEG-I04.1 · Integración de acceso del personal

## Estado y requisitos de QA

Esta rama permite comprobar el circuito de excepción de hardware para perfiles habilitados con passkey. No activar globalmente. ADMIN y perfiles privilegiados quedan fuera de las excepciones. Antes de habilitar la política hace falta acreditar el dispositivo para esos perfiles, ensayar la continuidad administrativa y comprobar el catálogo de SeguridadDB.

1. En el entorno WorkOS que corresponde al cliente del backend, confirmar Authentication → Features → Multi-factor auth → Required. Mantener passkeys en Hosted AuthKit y comprobar el dominio donde se registraron. Verificar reglas de organización, dominio y SSO. Una estadística de eventos o la inscripción de un factor no identifica el factor usado en una sesión.
2. Comprobar emisor, cliente, organización y sesión. La aplicación recibe el método del canje en el servidor. Rechaza suplantación y exige coincidencia del titular, organización y sesión sellada, token verificado y autenticación reciente para el primer acceso.
3. Verificar la existencia de SEG-MFA-EXCEPCION y de las dependencias de 202612281004 en el catálogo autorizado. No ejecutar SQL desde esta guía. El selector de excepciones es PERSONAL_ROLES_EXCEPCION_PASSKEY, con roles separados por comas y sin concesiones por defecto. Validar SEG_POLITICA_ROLES por entorno.
4. En un ensayo aislado con una excepción vigente, PERSONAL_MFA_OBLIGATORIO=true exige passkey al canjear el código. En peticiones posteriores y renovación, la huella del mismo identificador de sesión debe permanecer vinculada a esa decisión. Confirmar caducidad, revocación y ausencia de sesiones de otra entidad. No activar ese ajuste en una instancia compartida mientras falte la vía acreditada de hardware.

## Contrato de integración

Usar el cliente autenticado existente y la [operación SEG009](seg-i04.openapi.json). La entidad se resuelve desde la sesión. No enviar identificadores externos ni datos del factor.

`POST /api/v1/usuarios/{idUsuario}/excepcion-mfa`

```json
{
  "horas": 2,
  "motivo": "Reposición de dispositivo corporativo",
  "controles": "Supervisión del responsable y operaciones restringidas"
}
```

El solicitante requiere ADMIN global y `seg:mfa:solicitar`. Con 202, conservar `idSolicitud` y consultar la bandeja de Aprobaciones. Otro ADMIN global con `seg:mfa:aprobar` decide directamente. El destinatario no participa en la decisión. Ante 403 o 409 refrescar los datos y revisar alcance o vigencia. Usar el código de soporte copiable existente, con `traceId` de Problem Details o `X-Request-Id`.

## Pruebas integradas

- Denegar contraseña sin evidencia, método ausente, otro cliente, organización distinta, suplantación y sesión caducada. Repetir desde la oficina y fuera de ella.
- Confirmar la aprobación independiente y probar 0 y 25 horas, perfil privilegiado, autoaprobación, encargo y cambio de roles en curso.
- Comprobar que una excepción no sustituye la verificación del usuario. Repetir con passkey y excepción activa válida, verificar la sesión, renovar y probar otra vez tras expirar la excepción.
- Registrar solo resultado, hora UTC, entorno y referencia de soporte. Validar el ingreso completo antes de comprobar el restablecimiento de intentos.

Referencias de integración [MFA](https://workos.com/docs/authkit/mfa) y [Passkeys](https://workos.com/docs/authkit/passkeys).
