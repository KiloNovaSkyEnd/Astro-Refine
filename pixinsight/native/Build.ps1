param(
    [Parameter(Mandatory)]
    [string] $SdkRoot
)

$ErrorActionPreference = 'Stop'
$workspace = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$sdk = (Resolve-Path -LiteralPath $SdkRoot).Path
$installer = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
$msbuild = & $installer -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -find 'MSBuild/Current/Bin/amd64/MSBuild.exe' |
    Select-Object -First 1
if (!$msbuild) { throw 'Visual Studio 2022 x64 C++ Build Tools are required.' }

$build = Join-Path $workspace '.build/pcl-sdk'
$library = (New-Item -ItemType Directory -Force (Join-Path $build 'lib')).FullName
$common = @('/m:1', '/nologo', '/v:q', '/p:Configuration=Release', '/p:Platform=x64',
    "/p:PCLINCDIR=$sdk\include", "/p:PCLSRCDIR=$sdk\src", "/p:PCLLIBDIR64=$library",
    '/p:BuildProjectReferences=false')

foreach ($project in 'PCL', 'lcms', 'lz4', 'RFC6234', 'zlib', 'zstd') {
    $source = if ($project -eq 'PCL') { 'src/pcl' } else { "src/3rdparty/$project" }
    $vcxproj = Join-Path $sdk "$source/windows/vc17/$project.vcxproj"
    $intermediate = (New-Item -ItemType Directory -Force (Join-Path $build $project.ToLowerInvariant())).FullName
    & $msbuild $vcxproj @common "/p:IntDir=$intermediate/"
    if ($LASTEXITCODE) { throw "SDK project $project failed with exit code $LASTEXITCODE." }
}

& $msbuild (Join-Path $PSScriptRoot 'AstroRestoreModels.vcxproj') @common
if ($LASTEXITCODE) { throw "AstroRestore native build failed with exit code $LASTEXITCODE." }
