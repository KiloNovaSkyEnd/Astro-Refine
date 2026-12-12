param(
    [string] $PixInsightRoot = (Join-Path $env:ProgramFiles 'PixInsight'),
    [switch] $PrepareOnly
)

$ErrorActionPreference = 'Stop'
$workspace = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$source = Join-Path $workspace 'dist/AstroRestoreModels-pxm.dll'
$engine = Join-Path $workspace 'dist/AstroRestoreModels/AstroRestoreModels.exe'
$pixinsight = Join-Path $PixInsightRoot 'bin/PixInsight.exe'
foreach ($file in @($source, $engine, $pixinsight)) {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw "Required file missing: $file" }
}
$target = Join-Path $workspace 'dist/PixInsight'
New-Item -ItemType Directory -Path $target -Force | Out-Null
$module = Join-Path $target 'AstroRestoreModels-pxm.dll'
if (Test-Path -LiteralPath $module) {
    if ((Get-FileHash -LiteralPath $module).Hash -ne (Get-FileHash -LiteralPath $source).Hash) {
        throw 'An existing module differs. Keep its signature and identity files until it has been reviewed.'
    }
} else {
    Copy-Item -LiteralPath $source -Destination $module
}
$encoding = [Text.UTF8Encoding]::new($false)
[IO.File]::WriteAllText((Join-Path $target 'AstroRestoreModels-engine.txt'), $engine.Replace('\','/'), $encoding)
$script = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'SignNativeModule.js') -Raw
$moduleLiteral = ConvertTo-Json -InputObject $module.Replace('\','/') -Compress
$keys = Join-Path $env:LOCALAPPDATA 'AstroRestore/PixInsight/local.xssk'
New-Item -ItemType Directory -Path (Split-Path -Parent $keys) -Force | Out-Null
$keysLiteral = ConvertTo-Json -InputObject $keys.Replace('\','/') -Compress
$script = $script.Replace('"@MODULE@"', $moduleLiteral).Replace('"@KEYS@"', $keysLiteral)
$launcher = Join-Path $env:TEMP ('AstroRestore-PixInsight-Setup-' + [guid]::NewGuid().ToString('N') + '.js')
[IO.File]::WriteAllText($launcher, ($script -replace '\r?\n', "`r`n"), $encoding)
Write-Output "Module search directory: $target"
Write-Output "Signing script: $launcher"
if (!$PrepareOnly) {
    Start-Process -FilePath $pixinsight -ArgumentList @('--new-instance','-n',('-r="' + $launcher + '"')) -WindowStyle Normal
}
