<#
SEG-I07.1: carga inicial y rotacion de claves en Azure Key Vault sin mostrar valores.
Guia: docs/SEG-I07-azure.md. Lo ejecuta quien administra las claves (Key Vault Secrets
Officer), con `az login` ya hecho. Sin -Aplicar solo comprueba.

  .\claves_keyvault.ps1 -Accion Cargar -Vault <kv> -Grupo <rg> -App <webapp> [-Aplicar]
  .\claves_keyvault.ps1 -Accion Rotar  -Vault <kv> -Secreto documentos-clave [-Aplicar]
  .\claves_keyvault.ps1 -Accion Estado -Vault <kv>

Los valores viajan solo en el cuerpo HTTPS: ni en pantalla, ni en archivos, ni como
argumentos de un proceso. No usar con Start-Transcript ni Set-PSDebug.
#>
param(
    [Parameter(Mandatory)][ValidateSet('Cargar', 'Rotar', 'Estado')][string]$Accion,
    [Parameter(Mandatory)][ValidatePattern('^[a-zA-Z0-9-]{3,24}$')][string]$Vault,
    [string]$Grupo,
    [string]$App,
    [ValidateSet('documentos-clave', 'sobre-pin-clave')][string]$Secreto,
    [ValidateRange(30, 730)][int]$DiasVigencia = 395,
    [switch]$Aplicar
)
$ErrorActionPreference = 'Stop'
$base = "https://$($Vault.ToLowerInvariant()).vault.azure.net"
$api = 'api-version=7.6'
$origen = [ordered]@{ 'documentos-clave' = 'DOCUMENTOS_CLAVE'; 'sobre-pin-clave' = 'SOBRE_PIN_CLAVE' }

function Get-Cabecera {
    $token = az account get-access-token --resource https://vault.azure.net --query accessToken --output tsv
    if (-not $token) { throw 'Sin sesion de Azure: ejecute az login.' }
    return @{ Authorization = "Bearer $token" }
}

function Get-Versiones([string]$nombre) {
    $filas = @()
    $url = "$base/secrets/$nombre/versions?$api"
    while ($url) {
        if (-not $url.StartsWith("$base/")) { throw 'Respuesta con un destino ajeno al Key Vault.' }
        $pagina = Invoke-RestMethod -Method Get -Uri $url -Headers $cabecera
        $filas += @($pagina.value | Where-Object { $_ })
        $url = $pagina.nextLink
    }
    return , $filas
}

function Set-Version([string]$nombre, [string]$valor) {
    $vence = [DateTimeOffset]::UtcNow.AddDays($DiasVigencia).ToUnixTimeSeconds()
    $cuerpo = @{ value = $valor; contentType = 'AES-256 hex'; attributes = @{ enabled = $true; exp = $vence } } | ConvertTo-Json
    $nuevo = Invoke-RestMethod -Method Put -Uri "$base/secrets/${nombre}?$api" -Headers $cabecera -ContentType 'application/json' -Body $cuerpo
    $version = ([string]$nuevo.id).Split('/')[-1]
    $leido = Invoke-RestMethod -Method Get -Uri "$base/secrets/$nombre/${version}?$api" -Headers $cabecera
    if ($leido.value -cne $valor) { throw "$nombre no coincide al releerlo. No active el gestor." }
    Write-Output "$nombre version=$($version.Substring(0, 8)) guardada y comprobada"
}

$cabecera = Get-Cabecera

if ($Accion -eq 'Estado') {
    foreach ($nombre in $origen.Keys) {
        foreach ($fila in (Get-Versiones $nombre)) {
            $vence = 'sin vencimiento'
            if ($fila.attributes.exp) { $vence = [DateTimeOffset]::FromUnixTimeSeconds($fila.attributes.exp).ToString('yyyy-MM-dd') }
            $creada = [DateTimeOffset]::FromUnixTimeSeconds($fila.attributes.created).ToString('yyyy-MM-dd HH:mm')
            Write-Output "$nombre version=$((([string]$fila.id).Split('/')[-1]).Substring(0, 8)) habilitada=$($fila.attributes.enabled) creada=$creada vence=$vence"
        }
    }
    return
}

if ($Accion -eq 'Rotar') {
    if (-not $Secreto) { throw 'Indique -Secreto.' }
    if ((Get-Versiones $Secreto).Count -eq 0) { throw 'El secreto no existe: primero la carga inicial. Rotar aqui dejaria ilegible lo ya cifrado.' }
    if (-not $Aplicar) { Write-Output "$Secreto listo para rotar. Repita con -Aplicar."; return }
    $bytes = New-Object byte[] 32
    $azar = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $azar.GetBytes($bytes) } finally { $azar.Dispose() }
    Set-Version $Secreto (-join ($bytes | ForEach-Object { $_.ToString('x2') }))
    return
}

if (-not $Grupo -or -not $App) { throw 'Indique -Grupo y -App.' }
$ajustes = az webapp config appsettings list --resource-group $Grupo --name $App --output json | Out-String | ConvertFrom-Json
if (-not $ajustes) { throw 'No se pudo leer la configuracion de la aplicacion.' }
$valores = [ordered]@{}
# Se comprueba todo antes de escribir nada
foreach ($nombre in $origen.Keys) {
    $variable = $origen[$nombre]
    $valor = [string]($ajustes | Where-Object { $_.name -ceq $variable }).value
    if ($valor -notmatch '^[0-9a-fA-F]{64}$') { throw "$variable falta o no son 64 hexadecimales (una referencia a Key Vault no sirve)." }
    if ((Get-Versiones $nombre).Count -gt 0) { throw "$nombre ya tiene versiones: la carga inicial se hace una sola vez." }
    $valores[$nombre] = $valor
}
if ($valores['documentos-clave'] -eq $valores['sobre-pin-clave']) { Write-Warning 'Ambos propositos usan la misma clave: rote una despues de activar el gestor.' }
if (-not $Aplicar) { Write-Output 'Las dos claves tienen formato valido y el Key Vault esta vacio. Repita con -Aplicar.'; return }
foreach ($nombre in $valores.Keys) { Set-Version $nombre $valores[$nombre] }
