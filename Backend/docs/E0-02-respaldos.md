# E0-02 · Respaldos, restauración y ensayo de migraciones

| Pieza | Estado | Workflow |
|---|---|---|
| Respaldo diario cifrado | **Activo** (desde que el workflow esté en `main`, la rama por defecto: GitHub solo programa desde ahí) | `.github/workflows/respaldo-bd.yml` |
| Restauración | **Activa**, manual | `.github/workflows/restaurar-bd.yml` |
| Ensayo multientidad | **Obligatorio** en PR a `develop` que toquen el backend (usa los secretos del respaldo) | `.github/workflows/restaurar-bd.yml`, trabajo `ensayo` |
| Ensayo de migraciones en una copia | **Apagado** (`ENSAYO_MIGRACIONES` ≠ `true`) | `.github/workflows/ensayo-migraciones.yml` |

## Respaldo

1. 02:00 (Ecuador) cada día, o a mano (*Actions → Respaldo de bases de datos → Run workflow*).
2. Abre una regla temporal en el firewall de `enquohub` solo para la IP del runner (se borra al final aunque falle).
3. Exporta CooperativaDB y SeguridadDB (BACPAC) con el login **`AdminRespaldos`** (solo lectura de datos y
   definiciones; `dbmanager` en master para poder restaurar a una base nueva; no es dueño de ninguna base). La fase 4 de
   multientidad le añade `db_ddladmin` con su DDL negado (`ALTER`, `ALTER ANY SECURITY POLICY` y el resto de lo que aporta el rol; `00_base`): con políticas RLS,
   exportar exige `DBCC SHOW_STATISTICS`, que solo admite ese rol o superiores. El rol aún le deja ejecutar
   `DBCC CHECKIDENT`. Tras aplicar la fase 4, y antes de activar ninguna política, comprobar que un respaldo termina bien.
4. Comprime (gzip) y **cifra** con AES-256 (`openssl enc -aes-256-cbc -pbkdf2 -iter 600000`, frase `BACKUP_PASSPHRASE`).
5. Sube el archivo y su SHA-256 a **Backblaze B2** (`enquo-respaldos-coop`, privado, cifrado del lado del servidor),
   en `<Base>/<Base>_<AAAAMMDDTHHMMSSZ>.bacpac.gz.enc`. El bucket oculta cada respaldo a los **14 días** y lo borra al día
   siguiente (regla de ciclo de vida).

El cifrado en reposo de las bases se comprueba con `scripts/sql/seg_i07/verificar_cifrado_reposo.sql` (solo lectura);
qué evidencia guardar está en `SEG-I07-claves.md`.

## Restauración

*Actions → Restaurar respaldo de base de datos → Run workflow*:

- `modo=verificar` (por defecto): descarga, comprueba la suma, descifra y restaura en un **SQL Server temporal dentro del
  runner**; el resumen del trabajo muestra el respaldo usado, el tiempo y las filas por tabla. No toca Azure y la copia
  desaparece con el runner (no queda una copia con datos reales fuera de la cuenta, PCI E-236).
- `modo=azure`: restaura en una **base nueva** de `enquohub` (nombre en `destino`, escribir `RESTAURAR` en `confirmar`).
  Nunca encima de `CooperativaDB` ni `SeguridadDB`, y no sobrescribe una base que ya existe. Se crea en el nivel Basic:
  **tiene costo; bórrela al terminar**.
- `modo=ensayo`: restaura el último respaldo de **las dos** bases como `*_desechable` en el SQL Server temporal y
  ensaya la multientidad (`Backend/scripts/ensayo_multientidad.py`): migraciones y fase 3 de ida y vuelta, políticas de
  la fase 4, fuga entre entidades y respaldo (sin políticas, apagadas y activas; con el `AdminRespaldos` de la copia, que
  además no puede crear, cambiar ni borrar objetos ni apagar políticas). El resumen trae los tiempos y los fallos; de los
  errores solo salen números y nombres de objetos. No toca Azure.

### Restauración de la base compartida tras un desastre

1. `modo=azure` con `destino=CooperativaDB_restaurada_<fecha>` (y lo mismo para SeguridadDB).
2. Verificar la copia (conteos, últimos movimientos).
3. Con la aprobación de `hugo-chicaiza`: renombrar la base dañada y la restaurada en el portal de Azure
   (o apuntar `COOPERATIVA_DB_NAME`/`SEGURIDAD_DB_NAME` del App Service a la restaurada) y reiniciar el backend.
4. Registrar fecha, respaldo usado y tiempo empleado en el issue del incidente.

**Evidencia del procedimiento (criterio 4).** El tiempo corresponde al paso que restaura y cuenta filas.

| Fecha | Respaldo | Modo | Tiempo | Resultado |
|---|---|---|---|---|
| 2026-12-12 | `CooperativaDB_20261206T160644Z.bacpac.gz.enc` | `verificar` en `develop` | 28 s | Restauración y conteo de filas exitosos en SQL Server temporal. [GitHub Actions](https://github.com/hugo-chicaiza/Banking-Platform/actions/runs/48998318439/job/150708733812) |

## Ensayo de migraciones (apagado)

Con `ENSAYO_MIGRACIONES=true`, cada pull request que toca `Backend/migrations/` restaura el último respaldo en un SQL
Server temporal, aplica las migraciones con el ejecutor de E0-01 y verifica que ninguna tabla pierda filas. Si falla, el
pull request queda en rojo.

## Configuración

| Dónde | Nombre | Para qué |
|---|---|---|
| Secretos de GitHub | `B2_KEY_ID`, `B2_APP_KEY`, `B2_BUCKET`, `B2_ENDPOINT` | Backblaze B2 (llave limitada al bucket) |
| | `BACKUP_PASSPHRASE` | Cifrado de los respaldos. **Guardar también fuera de GitHub**: sin ella no se restaura |
| | `SQL_ADMIN_USER`, `SQL_ADMIN_PASSWORD` | Login `AdminRespaldos` |
| | `AZUREAPPSERVICE_*` (ya existían) | OIDC con Azure para la regla temporal del firewall |
| Entorno de GitHub | `respaldos` | Los tres workflows corren en él |
| Azure (una vez) | Credencial federada `repo:hugo-chicaiza/Banking-Platform:environment:respaldos` en la identidad de despliegue; rol **SQL Server Contributor** sobre `enquohub` | Iniciar sesión y abrir/cerrar la regla del firewall |
| Variable de GitHub | `ENSAYO_MIGRACIONES` | `true` activa el ensayo |
