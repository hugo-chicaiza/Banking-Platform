param([Parameter(Mandatory)] [string]$Cooperativa,
      [Parameter(Mandatory)] [string]$Seguridad)

$ErrorActionPreference = 'Stop'
$pares = @(
    @{Archivo=$Seguridad; Origen='SeguridadDB'; Destino='SeguridadDB_E7_Actual_Lab'},
    @{Archivo=$Cooperativa; Origen='CooperativaDB'; Destino='CooperativaDB_E7_Actual_Lab'}
)
foreach ($par in $pares) {
    $original = [IO.File]::ReadAllText($par.Archivo)
    if ($original -match '(?im)^[ \t]*(?::\w+|!!|USE\b)') {
        throw 'El archivo contiene instrucciones externas o cambia la base de conexión.'
    }
    $base = $par.Destino
    $ddl = foreach ($batch in ($original -split '(?im)^[ \t]*GO[ \t]*\r?$')) {
        $texto = ($batch -replace '(?s)\A(?:\s+|/\*.*?\*/|--[^\r\n]*)+','').Trim()
        if (!$texto) { continue }
        if ($texto -match '^(CREATE DATABASE|ALTER DATABASE|CREATE USER|ALTER ROLE|GRANT|DENY|REVOKE|(?:EXEC\s+)?sys\.sp_addrolemember)\b') { continue }
        if ($texto -notmatch '^(ALTER TABLE|CREATE (TABLE|SCHEMA|ROLE|SEQUENCE|(?:UNIQUE\s+)?(?:NON)?CLUSTERED\s+INDEX)|CREATE\s+(?:PROCEDURE|FUNCTION|VIEW|TRIGGER)|SET (ANSI_NULLS|QUOTED_IDENTIFIER|ANSI_PADDING|ARITHABORT)|EXEC sys\.sp_addextendedproperty)\b') {
            throw "Lote exterior al esquema en $($par.Origen)."
        }
        foreach ($parNombre in $pares) {
            $patron = '(?i)(?:\[' + $parNombre.Origen + '\]|\b' + $parNombre.Origen + ')\s*\.'
            $texto = $texto -replace $patron, "[$($parNombre.Destino)]."
        }
        $texto
    }
    $archivo = Join-Path ([IO.Path]::GetTempPath()) "$base.ddl.sql"
    [IO.File]::WriteAllText($archivo, (($ddl -join "`nGO`n") + "`nGO`n"), [Text.UTF8Encoding]::new($true))
    $seguro = "IF CONVERT(int,SERVERPROPERTY('EngineEdition')) IN (5,8) THROW 57410,'Solo servidor local',1; IF DB_ID(N'$base') IS NOT NULL THROW 57411,'La base ya existe',1;"
    sqlcmd -S localhost -E -C -b -d master -Q "$seguro CREATE DATABASE [$base] COLLATE SQL_Latin1_General_CP1_CI_AS;"
    if ($LASTEXITCODE) { throw "No se pudo crear $base" }
    sqlcmd -S localhost -E -C -b -d master -Q "ALTER DATABASE [$base] SET COMPATIBILITY_LEVEL=170;"
    if ($LASTEXITCODE) { throw "No se pudo establecer compatibilidad en $base" }
    sqlcmd -S localhost -E -C -b -I -f 65001 -d $base -i $archivo
    if ($LASTEXITCODE) { throw "Error de restauración en $base. Se conserva para diagnóstico." }
}
