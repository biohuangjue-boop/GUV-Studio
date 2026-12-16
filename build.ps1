[CmdletBinding()]
param(
    [string]$Python,
    [string]$ReleaseDirectory,
    [string]$WorkDirectory,
    [switch]$KeepBuild,
    [switch]$CheckOnly
)
$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$workspace = Split-Path -Parent $project
if (-not $Python) {
    $localPython = Join-Path $workspace '.guv_build/dependencies/python/Scripts/python.exe'
    $Python = if (Test-Path -LiteralPath $localPython -PathType Leaf) { $localPython } else { 'python' }
}
if (-not $ReleaseDirectory) { $ReleaseDirectory = Join-Path $workspace 'GUVStudio安装包' }
if (-not $WorkDirectory) { $WorkDirectory = Join-Path $workspace '.guv_build/current' }
$packager = Join-Path $project 'package_setup.py'
if ($CheckOnly) {
    & $Python -B -X utf8 $packager --check
    if ($LASTEXITCODE -ne 0) { throw 'Release preflight failed. See docs/从源码构建.md.' }
    return
}
$arguments = @('-B','-X','utf8',$packager,'--release',$ReleaseDirectory,'--cache',$WorkDirectory)
if ($KeepBuild) { $arguments += '--keep-build' }
& $Python @arguments
if ($LASTEXITCODE -ne 0) { throw 'Build failed. See the preceding validation message.' }
