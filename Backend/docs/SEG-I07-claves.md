# SEG-I07.1 · Claves fuera de la aplicación, versiones y rotación

Alcance: claves maestras de **documentos** y de **sobres de PIN**. Las demás están en
[02-inventario-claves.md](seguridad/02-inventario-claves.md). Código: `app/core/security/claves.py`.
Configuración de Azure, rotación y recuperación paso a paso: [SEG-I07-azure.md](SEG-I07-azure.md).

## Cómo funciona

- `GESTOR_CLAVES=configuracion` (por defecto): `DOCUMENTOS_CLAVE` y `SOBRE_PIN_CLAVE`, sin cambios.
- `GESTOR_CLAVES=keyvault`: Azure Key Vault con la identidad administrada del App Service. Un secreto por propósito:
  `documentos-clave` y `sobre-pin-clave`. Cada versión es una clave AES-256 (64 hex).
- Se cifra con la versión habilitada y vigente más reciente. La versión se guarda, autenticada, con el contenido.
- Las versiones habilitadas anteriores, también las vencidas, solo descifran. Una deshabilitada no se usa.
- De cada versión se deriva una clave por entidad (HKDF-SHA-256): una cooperativa no abre lo de otra.
- Las claves se releen cada 5 minutos. Si el gestor cae, se conserva lo ya leído en memoria; un proceso que arranca sin
  gestor responde 503 y nunca recurre a `DOCUMENTOS_CLAVE`.

## Activación (una vez por ambiente)

1. Crear el Key Vault con RBAC, eliminación temporal y protección contra purga.
2. Activar la identidad administrada del App Service y darle **solo** el rol *Key Vault Secrets User* en ese Key Vault.
   Quien administra las claves (*Key Vault Secrets Officer*) no administra la aplicación ni las bases.
3. Cargar como **primera versión** los valores actuales de `DOCUMENTOS_CLAVE` y `SOBRE_PIN_CLAVE`. Sin ellos, lo ya
   cifrado no se puede leer.
4. Desplegar esta versión en **todas** las instancias, aún con `GESTOR_CLAVES=configuracion`.
5. Configurar `KEY_VAULT_URL=https://<nombre>.vault.azure.net` y `GESTOR_CLAVES=keyvault`. Con una identidad asignada
   por el usuario, también `AZURE_CLIENT_ID`.
6. Descargar un documento anterior, subir otro y descargarlo. Después, retirar las dos variables antiguas.

**No volver a `configuracion`** después de escribir con el gestor: ese modo no lee el formato con versión.

El App Service debe alcanzar el Key Vault si este restringe la red. Para los demás secretos (contraseñas, cookie, API
de WorkOS, `MONGO_URI`) sirven las referencias de Key Vault de App Service, sin cambios de código.

## Rotación

Frecuencia: anual, y de inmediato ante sospecha de exposición.

1. Crear una versión nueva: `python -c "import secrets; print(secrets.token_hex(32))"`, directamente en el Key Vault.
2. Esperar 5 minutos. El log `claves: versión activa` muestra los primeros caracteres de la versión, nunca el valor.
3. Comprobar que se lee un documento anterior y uno nuevo. Aquí termina una rotación ordinaria.
4. Para retirar la versión anterior:
   - Documentos: `python -m app.core.documentos.recifrado` cuenta y, con `--aplicar`, recifra. Repetir hasta obtener
     `pendientes=0` e `ilegibles=0`. Exige un respaldo reciente de MongoDB.
   - Sobres de PIN: esperar a que venzan los emitidos con ella (`SOBRE_PIN_DIAS`).
   - Deshabilitar la versión. No eliminarla mientras algún respaldo conservado la necesite.

Registrar fecha, responsable, versión nueva, versión retirada y salida del recifrado.

## HSM

El HSM simulado es exclusivo de `development`; en cualquier otro ambiente se rechaza. Admite versiones de la clave de PAN
(`HSM_SIM_VERSION_PAN`, `HSM_SIM_CLAVES_PAN_ANTERIORES`) para ensayar la rotación. **No hay un HSM físico integrado ni
se declara cumplimiento por el simulador.** El proveedor real debe implementar `HsmClient` y aportar su certificación.

## Bases y respaldos

`scripts/sql/seg_i07/verificar_cifrado_reposo.sql` es solo lectura. Ejecutarlo en CooperativaDB y en SeguridadDB, y
guardar el resultado con fecha y autor: estado del cifrado, algoritmo y si la clave la custodia la plataforma o el
cliente. El cifrado de los respaldos propios está en [E0-02](E0-02-respaldos.md).

## Dependencias externas

| Dependencia | Evidencia para el cierre |
|---|---|
| Key Vault, identidad y rol | Captura de la configuración y de la asignación del rol |
| Cifrado de las bases en Azure | Resultado del script en ambas bases |
| Cifrado de MongoDB y de los respaldos | Configuración del proveedor y ejecución de una restauración |
| HSM físico | Contrato, certificación e integración; fuera de este cambio |
