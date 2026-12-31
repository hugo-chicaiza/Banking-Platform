# SEG-I07.1 · Azure Key Vault: configuración, rotación y recuperación

Cómo funciona la aplicación con el gestor: [SEG-I07-claves.md](SEG-I07-claves.md). Los nombres entre `<>` se reemplazan
al ejecutar y no se guardan en el repositorio. Un Key Vault por ambiente.

**Reglas**
- Ninguna clave se copia a un chat, correo, ticket, captura, archivo ni línea de comandos.
- Tres personas o identidades distintas: quien crea la infraestructura, quien administra las claves y la aplicación.
- **Nunca volver a escribir una clave a mano en otro Key Vault.** Cambiaría su identificador de versión y no se podría
  leer lo cifrado. Para moverla se usan el respaldo y la restauración de Key Vault, que lo conservan.

## 1. Configuración (administración de Azure)

```powershell
$rg='<grupo>'; $app='<app-service>'; $kv='<key-vault>'; $region='<region>'; $logs='<id-log-analytics>'
az keyvault create -g $rg -n $kv -l $region --enable-rbac-authorization true --enable-purge-protection true --retention-days 90 --output none
$idKv = az keyvault show -g $rg -n $kv --query id -o tsv
$idApp = az webapp identity assign -g $rg -n $app --query principalId -o tsv
az role assignment create --assignee-object-id $idApp --assignee-principal-type ServicePrincipal --role 'Key Vault Secrets User' --scope $idKv --output none
az role assignment create --assignee '<usuario-administrador-de-claves>' --role 'Key Vault Secrets Officer' --scope $idKv --output none
az monitor diagnostic-settings create -n auditoria-claves --resource $idKv --workspace $logs --logs '[{"category":"AuditEvent","enabled":true}]' --output none
```

- **Red:** extremo privado e integración con red virtual del App Service si el plan lo admite. Si no, cortafuegos del
  Key Vault con las IP de salida del App Service y la del equipo que administra las claves. Probar la lectura antes de activar.
- **Roles:** quitar el acceso de escritura del administrador de claves al terminar, o darlo temporalmente con PIM.
  Nadie más debe tener *Secrets Officer*, *Administrator* ni permisos para asignar roles sobre este Key Vault.
- **Alertas:** `SecretNearExpiry` y `SecretExpired` (Event Grid), accesos denegados y lecturas de una identidad que no sea
  la de la aplicación.
- La protección contra purga no se puede desactivar: un secreto borrado se conserva 90 días.

## 2. Carga inicial de las claves actuales (administración de claves)

El script lee las claves de la configuración del App Service y las envía al Key Vault por HTTPS. No las muestra ni las
guarda. Quien lo ejecuta necesita, solo para este paso, leer la configuración de la aplicación.

```powershell
az login
.\scripts\azure\claves_keyvault.ps1 -Accion Cargar -Vault $kv -Grupo $rg -App $app            # comprueba
.\scripts\azure\claves_keyvault.ps1 -Accion Cargar -Vault $kv -Grupo $rg -App $app -Aplicar   # carga y relee
```

Vencen a los 395 días. **Una clave vencida sin reemplazo impide cifrar, y un proceso que se reinicie responde 503**: rotar
antes. Hacer enseguida el respaldo de la sección 5.

## 3. Activación

1. Desplegar esta versión en todas las instancias con `GESTOR_CLAVES=configuracion`. Tener un respaldo reciente de MongoDB.
2. Activar. Reinicia la aplicación:

   ```powershell
   az webapp config appsettings set -g $rg -n $app --settings "KEY_VAULT_URL=https://$kv.vault.azure.net" GESTOR_CLAVES=keyvault --output none
   ```
3. En el log debe aparecer `claves: versión activa` para `documentos` y, al usar un sobre, para `sobre-pin`.
4. Probar: descargar un documento anterior, subir y descargar otro, abrir un sobre de PIN vigente.
5. Tras una semana sin errores, retirar las variables antiguas:

   ```powershell
   az webapp config appsettings delete -g $rg -n $app --setting-names DOCUMENTOS_CLAVE SOBRE_PIN_CLAVE --output none
   ```

**Volver atrás** solo es posible antes del primer documento o sobre cifrado con el gestor. Después, se corrige el acceso
al Key Vault; no se vuelve a `configuracion`.

## 4. Rotación

Anual, y de inmediato ante sospecha de exposición. Primero en el ambiente de pruebas.

```powershell
.\scripts\azure\claves_keyvault.ps1 -Accion Rotar -Vault $kv -Secreto documentos-clave -Aplicar
.\scripts\azure\claves_keyvault.ps1 -Accion Estado -Vault $kv
```

1. Esperar cinco minutos y ver en el log la versión nueva. No hace falta reiniciar.
2. Descargar un documento anterior y uno nuevo. Repetir el respaldo de la sección 5. La rotación ordinaria termina aquí.
3. Para retirar la versión anterior, en la consola SSH del App Service: `python -m app.core.documentos.recifrado`; luego con
   `--aplicar`, hasta `pendientes=0` e `ilegibles=0`. Para `sobre-pin-clave`, esperar `SOBRE_PIN_DIAS`.
4. Deshabilitar (no borrar) la versión anterior:
   `az keyvault secret set-attributes --vault-name $kv -n documentos-clave --version <version> --enabled false --output none`.

**Si la clave se expuso:** hacer los pasos 1 a 4 el mismo día. Los sobres de PIN emitidos con ella se anulan y se vuelven a
emitir. Revisar en `AuditEvent` quién la leyó. Los respaldos anteriores siguen cifrados con la clave expuesta: restringir su
acceso y acortar su conservación.

## 5. Respaldo y recuperación

Después de cada carga o rotación. El archivo sale cifrado por Azure y solo se restaura en la misma suscripción y
geografía; aun así se guarda con acceso restringido, fuera del repositorio.

```powershell
az keyvault secret backup --vault-name $kv -n documentos-clave --file documentos-clave.kvbackup --output none
az keyvault secret backup --vault-name $kv -n sobre-pin-clave --file sobre-pin-clave.kvbackup --output none
```

| Situación | Qué hacer |
|---|---|
| Key Vault sin respuesta | Los procesos en marcha siguen con lo ya leído. **No reiniciar ni desplegar** hasta que vuelva |
| 403 al leer | Revisar identidad, rol y red. La asignación de un rol puede tardar unos minutos |
| Única versión vencida | Rotar. Si es urgente, ampliar el vencimiento con `set-attributes --expires` y rotar después |
| Versión deshabilitada por error | `set-attributes --version <version> --enabled true` |
| Secreto borrado | `az keyvault secret recover --vault-name $kv -n <secreto>` (90 días) |
| Key Vault borrado | `az keyvault recover -n $kv`. Después, comprobar roles y red |
| Key Vault perdido o cambio de Key Vault | Crear otro (sección 1), `az keyvault secret restore --vault-name <nuevo> --file <archivo>` y cambiar `KEY_VAULT_URL` |
| Se restaura un respaldo antiguo de MongoDB | Habilitar las versiones de esa época, comprobar con `recifrado` (`ilegibles=0`), recifrar y deshabilitarlas |

**Ensayo antes del cierre y cada año**, en pruebas: rotar; borrar y recuperar un secreto; restaurar los dos respaldos en un
Key Vault vacío, apuntar la aplicación a él y descargar un documento anterior. Registrar tiempos y responsables.

## 6. Evidencia para el cierre

- `-Accion Estado` antes y después de rotar (no contiene valores), con fecha y responsables.
- Asignaciones de rol, protección contra purga, red y diagnóstico del Key Vault.
- Log con el cambio de versión activa, salida del recifrado y resultado del ensayo de recuperación.
- `scripts/sql/seg_i07/verificar_cifrado_reposo.sql` en ambas bases.
