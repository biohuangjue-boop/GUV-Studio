[CmdletBinding()]
param(
    [string]$Python,
    [string]$Cache,
    [string]$Project,
    [string]$Release,
    [string]$Previous,
    [switch]$SkipUI,
    [switch]$Bench
)
$ErrorActionPreference = 'Stop'
if (-not $Cache) { $Cache = Join-Path (Split-Path -Parent $PSScriptRoot) '.guv_build' }
$Cache = [IO.Path]::GetFullPath($Cache)
if (-not $Python) { $Python = Join-Path $Cache 'dependencies/python/Scripts/python.exe' }
$arguments = @('-B','-X','utf8',(Join-Path $PSScriptRoot 'tests/run_checks.py'),'--cache',$Cache)
if ($Project) { $arguments += @('--project', (Resolve-Path -LiteralPath $Project).Path) }
if ($Release) { $arguments += @('--release', (Resolve-Path -LiteralPath $Release).Path) }
if ($Previous) { $arguments += @('--previous', (Resolve-Path -LiteralPath $Previous).Path) }
if ($SkipUI) { $arguments += '--skip-ui' }
if ($Bench) { $arguments += '--bench' }
& $Python @arguments
if ($LASTEXITCODE -ne 0) { throw 'GUV Studio checks failed.' }
