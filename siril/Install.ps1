param(
    [string] $ScriptDirectory = (Join-Path $env:APPDATA 'siril/scripts'),
    [string] $ModelDirectory
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$exe = Join-Path $root 'dist/AstroRestoreModels/AstroRestoreModels.exe'
if (!$ModelDirectory) {
    $ModelDirectory = Join-Path $root 'dist/AstroRestoreModels/_internal/models'
    if (Test-Path -LiteralPath (Join-Path $root 'models') -PathType Container) {
        $ModelDirectory = Join-Path $root 'models'
    }
}
$models = (Resolve-Path -LiteralPath $ModelDirectory).Path
if (!(Test-Path -LiteralPath $exe -PathType Leaf) -or !(Test-Path -LiteralPath $models -PathType Container)) {
    throw 'The AstroRestore engine and model directory must exist before installing the Siril script.'
}

$source = Join-Path $PSScriptRoot 'AstroRestoreSiril.py'
$target = Join-Path $ScriptDirectory 'AstroRestoreSiril.py'
$config = Join-Path $ScriptDirectory 'AstroRestoreSiril.json'
$sourceHash = (Get-FileHash -LiteralPath $source).Hash
$settings = [ordered]@{ exe = $exe; models = $models; scriptSha256 = $sourceHash; entries = [ordered]@{} }
$existing = $null
if (Test-Path -LiteralPath $config) {
    $existing = Get-Content -LiteralPath $config -Raw | ConvertFrom-Json
    if ($existing.exe -ne $exe -or $existing.models -ne $models) {
        throw "A different configuration already exists at $config."
    }
}
$targetHash = if (Test-Path -LiteralPath $target) { (Get-FileHash -LiteralPath $target).Hash } else { $null }
if ($targetHash -and $targetHash -ne $sourceHash -and $targetHash -ne $existing.scriptSha256) {
    throw "A different script already exists at $target."
}

$entries = [ordered]@{
    'AstroRestoreDetailRestoration.py' = Join-Path $PSScriptRoot 'AstroRestoreDetailRestoration.py'
    'AstroRestoreNoiseReduction.py' = Join-Path $PSScriptRoot 'AstroRestoreNoiseReduction.py'
    'AstroRestoreStarSeparation.py' = Join-Path $PSScriptRoot 'AstroRestoreStarSeparation.py'
    'AstroRestoreSupport/compute_devices.py' = Join-Path $root 'compute_devices.py'
}
foreach ($name in $entries.Keys) {
    $entrySource = $entries[$name]
    $entryTarget = Join-Path $ScriptDirectory $name
    $hash = (Get-FileHash -LiteralPath $entrySource).Hash
    if (Test-Path -LiteralPath $entryTarget) {
        $current = (Get-FileHash -LiteralPath $entryTarget).Hash
        $previous = if ($existing.entries) { $existing.entries.PSObject.Properties[$name].Value }
        if ($current -ne $hash -and $current -ne $previous) {
            throw "A different script already exists at $entryTarget."
        }
    }
    $settings.entries[$name] = $hash
}
New-Item -ItemType Directory -Force -Path $ScriptDirectory | Out-Null
if ($targetHash -ne $sourceHash) {
    Copy-Item -LiteralPath $source -Destination $target
}
foreach ($name in $entries.Keys) {
    $entryTarget = Join-Path $ScriptDirectory $name
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $entryTarget) | Out-Null
    Copy-Item -LiteralPath $entries[$name] -Destination $entryTarget
}
$settings | ConvertTo-Json | Set-Content -LiteralPath $config -Encoding UTF8
Get-Item -LiteralPath $target
