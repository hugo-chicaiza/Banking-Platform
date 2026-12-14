# Paquete SSMS · E7-14 y E7-15

El paquete referencia los 11 pares originales de migraciones del backend. [Manifest SHA-256](manifest.json) · [Aplicador SQLCMD](aplicar.sql).

## Alcance de cada paso

| Paso | Contenido |
| --- | --- |
| Migraciones estructurales | Seis pares en CooperativaDB y cinco en SeguridadDB. Incluyen tablas, índices, auditoría, tareas y valores técnicos iniciales. Las dos banderas nacen en falso |
| Configuración institucional | Con aprobación de los responsables, cargar catálogos y configuración contable I01–I06A/I06D, auxiliares, canal y tipos autorizados, cortes, límites y asignaciones. Los scripts de este paquete contienen estructura y referencias técnicas |
| Habilitación funcional | Cambio posterior por agencia, mediante E0-09 y su aprobación E0-08. Requiere verificar permisos efectivos, agencia, contabilidad, conciliaciones, retención y tiempos del piloto |
| Verificadores | Ejecutar las consultas enlazadas abajo en pestañas separadas para CooperativaDB y SeguridadDB. Son de solo lectura |

## Precondiciones

- Disponer de las migraciones de E0-06/E0-08/E0-09, AC-01, E7-01 y sus catálogos y dependencias de cuentas, canal, calendario y auditoría. Usar una copia consistente para ensayar y comprobar la edición, las bases, la versión, compatibilidad SQL con `OPENJSON` y permisos DDL.
- Validar los 22 hashes sobre los bytes de los archivos que se usarán. En PowerShell, desde `Backend`:

```powershell
$listaE7 = Get-Content -Raw -Encoding UTF8 scripts/sql/e7/interbancarias_ssms/manifest.json | ConvertFrom-Json
foreach ($migracionE7 in $listaE7) {
    foreach ($direccionE7 in 'up', 'down') {
        $archivoE7 = Join-Path migrations "$($migracionE7.base)/$($migracionE7.id).$direccionE7.sql"
        $hashE7 = (Get-FileHash -Algorithm SHA256 -LiteralPath $archivoE7).Hash
        if ($hashE7 -ine $migracionE7."${direccionE7}_sha256") {
            throw "Hash incorrecto: $archivoE7"
        }
    }
}
```

## Aplicación y comprobación

En una instancia que permita cambiar de base mediante `USE`, abrir `aplicar.sql` en **modo SQLCMD** de SSMS y sustituir sus tres valores de ejemplo por el directorio absoluto de `Backend` y los nombres verificados de las bases. Revisar el servidor de la sesión, ambos nombres y el contenido antes de ejecutar. SQLCMD procesa los `up` en orden numérico, establece el contexto de cada base y detiene la secuencia ante el primer error. Los scripts conservan transacciones independientes por migración.

En Azure SQL Database, conectarse directamente a cada base, incluso cuando compartan servidor lógico. Seguir los pasos del manifest con ambas ventanas abiertas y respetar el orden global. En la ventana de destino, comprobar `DB_NAME()` y establecer `migration_database` antes de ejecutar cada archivo original. Si falla un paso, detener la secuencia y verificar qué transacciones ya se confirmaron en ambos destinos. [Comportamiento de USE en Azure SQL Database](https://learn.microsoft.com/en-us/sql/t-sql/language-elements/use-transact-sql?view=sql-server-ver16).

1. CooperativaDB `1500` infraestructura.
2. SeguridadDB `1510` correlación.
3. CooperativaDB `1520` banderas.
4. CooperativaDB `1530` intención.
5. SeguridadDB `1540` aprobaciones.
6. CooperativaDB `1550` envío.
7. SeguridadDB `1560` tareas.
8. CooperativaDB `1570` recepción.
9. SeguridadDB `1580` recepción.
10. CooperativaDB `1590` tránsito.
11. SeguridadDB `1600` resolución y tarea de tránsito.

Ejecutar los verificadores de [CooperativaDB](../../verificacion/e7_interbancarias_cooperativa.sql) y [SeguridadDB](../../verificacion/e7_interbancarias_seguridad.sql). Confirmar que existen los objetos, que las banderas globales nacen apagadas, que faltan los catálogos y valores institucionales donde corresponda y que los nuevos trabajos están registrados. En una instalación sin operación, los verificadores de obligaciones y correlaciones muestran cero filas. Los límites técnicos iniciales de recepción son 1.048.576 bytes y 5.000 líneas. Los permisos que aparecen en SeguridadDB son referencias de catálogo.

## Reversión protegida

Detener admisión y planificador, comprobar ambos expedientes y preservar cualquier solicitud, orden, lote, efecto, configuración o historial. Si hay evidencia, hacer una corrección hacia adelante y mantener la trazabilidad. El paquete solo prueba el retiro integral en una copia vacía de datos interbancarios.

En ese caso, ejecutar los `down` de **1600, 1590, 1580, 1570, 1560, 1550, 1540 y 1530**, en sus bases. Luego retirar **1510 en SeguridadDB y 1500 en CooperativaDB**. **1520 se retira al final**, después de comprobar en SeguridadDB que no hay solicitudes ni correlaciones para las dos banderas y confirmar en CooperativaDB que el esquema interbancario vacío ya fue retirado. Solo entonces establecer `tib_retiro_banderas` a `VERIFICADO` en la sesión de CooperativaDB y ejecutar su `down`. Los propios scripts vuelven a verificar las salvaguardas aplicables.

Una falla parcial debe revisarse por paso y base. El contexto confirma la base de la sesión y los hashes confirman la versión del archivo. La validación en copias desechables ejecuta los scripts originales con su contexto y verifica el orden del lanzador. La operación institucional requiere seguir el procedimiento de cambio aprobado.

## Localizar los archivos en Windows

Desde el worktree, estos comandos imprimen las rutas absolutas de los 22 SQL de migración, los dos verificadores y los tres archivos del paquete. La función abre el Explorador en el archivo indicado y permite recorrerlos por número. El índice empieza en cero.

```powershell
$backendE7 = (Resolve-Path -LiteralPath .\Backend).Path
$paqueteE7 = Join-Path $backendE7 'scripts\sql\e7\interbancarias_ssms'
$manifestE7 = Join-Path $paqueteE7 'manifest.json'
$migracionesE7 = Get-Content -Raw -LiteralPath $manifestE7 -Encoding UTF8 | ConvertFrom-Json
$archivosE7 = @(
    Join-Path $paqueteE7 'LEEME.md'
    Join-Path $paqueteE7 'aplicar.sql'
    $manifestE7
    Join-Path $backendE7 'scripts\sql\verificacion\e7_interbancarias_cooperativa.sql'
    Join-Path $backendE7 'scripts\sql\verificacion\e7_interbancarias_seguridad.sql'
    foreach ($migracionE7 in $migracionesE7) {
        foreach ($direccionE7 in 'up', 'down') {
            Join-Path $backendE7 "migrations/$($migracionE7.base)/$($migracionE7.id).$direccionE7.sql"
        }
    }
)
for ($iE7 = 0; $iE7 -lt $archivosE7.Count; $iE7++) {
    '{0,2}  {1}' -f $iE7, (Resolve-Path -LiteralPath $archivosE7[$iE7]).Path
}
function Mostrar-ArchivoE7([ValidateRange(0, 26)][int]$Indice) {
    $rutaE7 = (Resolve-Path -LiteralPath $archivosE7[$Indice]).Path
    explorer.exe ('/select,"{0}"' -f $rutaE7)
}
Mostrar-ArchivoE7 1
```
