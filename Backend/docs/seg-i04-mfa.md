# SEG-I04.1 · Integración de acceso del personal

## Contrato de acreditaci?n institucional

Mantener PERSONAL_MFA_OBLIGATORIO=false. El contrato requiere un verificador institucional independiente que haya comprobado la atestaci?n de confianza de la credencial y la autenticaci?n FIDO2 de esa misma credencial en este ingreso. Falta confirmar la disponibilidad y el transporte de esa evidencia en el entorno real. No generar esta afirmaci?n desde el frontend, roles, atributos est?ticos, plantillas con constantes o eventos agregados.

El backend verifica el token WorkOS y admite en su interior seg_hardware, un JWS compacto ES256 de hasta 4096 caracteres. Es una extensi?n propuesta para la integraci?n institucional. WorkOS no la incluye de serie. Configurar PERSONAL_HARDWARE_ISSUER con el emisor autorizado y PERSONAL_HARDWARE_PUBLIC_KEY con su clave p?blica PEM P-256. La clave privada permanece fuera de la aplicaci?n. Requerir nueva evidencia al renovar el token y probar su disponibilidad antes de activar. La ausencia del comprobante solo permite evaluar una excepci?n. Un comprobante presentado e inv?lido deniega el acceso.

| Campo | Valor exigido |
|---|---|
| iss, aud | Emisor fijado y WORKOS_CLIENT_ID |
| sub, sid, org_id, auth_time | Titular, sesi?n, organizaci?n e instante de autenticaci?n coincidentes con el token verificado |
| entity | IdEntidad como cadena decimal |
| purpose, method | SEG-009 y FIDO2 |
| uv, attested, non_exportable, backup_eligible | true, true, true, false como booleanos |
| iat, exp | Segundos UTC enteros, vigencia m?xima 300 segundos, emisi?n desde auth_time |

El canje inicial debe acreditar Passkey reciente de Hosted AuthKit. Probar un administrador, un perfil ordinario, un tercero remoto y una regla SSO en QA aislada. El canal SSO sin evidencia equivalente sigue denegado. No registrar comprobantes ni cookies. No marcar completado el requisito hasta comprobar el ciclo real y la continuidad administrativa.

## Configuraci?n por perfil y consulta

1. GET /api/v1/parametros/SEG_POLITICA_ROLES devuelve el historial institucional. Interpretar valorActual.valor como JSON. Conservar el resto de la pol?tica.
2. POST /api/v1/parametros/SEG_POLITICA_ROLES/valores con valor (JSON completo serializado, m?ximo 500 caracteres) y vigenciaDesde (AAAA-MM-DD), sin idAgencia. Usar el esquema ConfiguracionPerfilesMFA del contrato. E0-08 tramita PAR-EDITAR y devuelve 202 con idSolicitud. Solo una pol?tica activa y aprobada habilita excepciones.
3. politica.excepcion_passkey es una lista de nombres de perfiles. Ausencia o lista vac?a exige hardware. Para admitir passkey con excepci?n, todos los perfiles del titular deben figurar en la lista y en PERSONAL_ROLES_EXCEPCION_PASSKEY. ADMIN y privilegiados quedan excluidos. Ning?n rol autoriza omitir MFA.
4. GET /api/v1/usuarios/{idUsuario}/excepcion-mfa exige ADMIN global y seg:mfa:solicitar o seg:mfa:aprobar. Devuelve la ?ltima excepci?n aplicada, idSolicitud, desdeUtc, hastaUtc, controles y dentroDePlazo. El plazo por s? solo no acredita acceso. Usar E0-08 para consultar motivo y solicitudes pendientes. Presentar traceId copiable ante errores. No almacenar datos en cach?.
5. Ejecutar [diagn?stico de solo lectura](seg-i04-mfa-diagnostico.sql) en cada base y entidad antes de decidir sobre DDL. Registrar visibilidad, RLS y diferencias. Una fila ausente con visibilidad parcial no demuestra inexistencia.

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
