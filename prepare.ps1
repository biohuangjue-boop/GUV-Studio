[CmdletBinding()]
param(
    [string]$Python = 'python',
    [string]$Cache,
    [string]$Wheels,
    [string]$NpmCache,
    [switch]$Offline,
    [switch]$SkipUI
)
$ErrorActionPreference = 'Stop'
if (-not $Cache) { $Cache = Join-Path (Split-Path -Parent $PSScriptRoot) '.guv_build' }
$Cache = [IO.Path]::GetFullPath($Cache)
if (-not $Wheels) { $Wheels = Join-Path $Cache 'dependencies/wheels' }
$Wheels = [IO.Path]::GetFullPath($Wheels)
if (-not $NpmCache) { $NpmCache = Join-Path $Cache 'dependencies/npm' }
$NpmCache = [IO.Path]::GetFullPath($NpmCache)
$venv = Join-Path $Cache 'dependencies/python'
$runtime = Join-Path $venv 'Scripts/python.exe'
$requirements = Join-Path $PSScriptRoot 'requirements-build.txt'
$checks = Join-Path $PSScriptRoot 'installer/wheels-SHA256.txt'

# Reuse an existing runtime without modifying its packages or a global environment.
if (-not (Test-Path -LiteralPath $runtime -PathType Leaf)) {
    if (Test-Path -LiteralPath $venv) {
        throw "Python directory exists but is incomplete. Choose a clean -Cache directory. $venv"
    }
    & $Python -B -c "import sys,struct,tkinter; assert sys.version_info[:2]==(3,13) and struct.calcsize('P')==8, 'CPython 3.13 x64 is required'"
    if ($LASTEXITCODE -ne 0) { throw 'Provide a CPython 3.13 x64 interpreter with -Python.' }
    if (-not (Test-Path -LiteralPath $Wheels -PathType Container)) {
        if ($Offline) { throw "Missing offline wheels at $Wheels" }
        & $Python -m pip download --only-binary=:all: --no-deps -d $Wheels -r $requirements
        if ($LASTEXITCODE -ne 0) { throw 'Wheel download failed.' }
    }
    $checked = @()
    foreach ($line in Get-Content -LiteralPath $checks) {
        if ($line -notmatch '^([0-9a-f]{64})  ([A-Za-z0-9_.+-]+\.whl)$') { throw "Invalid wheel entry $line" }
        $hash = $Matches[1]
        $name = $Matches[2]
        $wheel = Join-Path $Wheels $name
        if (-not (Test-Path -LiteralPath $wheel -PathType Leaf)) { throw "Missing pinned wheel $wheel" }
        if ((Get-FileHash -LiteralPath $wheel -Algorithm SHA256).Hash -ne $hash) {
            throw "Incorrect wheel checksum $wheel"
        }
        $checked += $wheel
    }
    if (-not $checked.Count) { throw 'No checked wheels.' }
    & $Python -m venv --without-pip $venv
    if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed.' }
    & $Python -m pip --python $runtime install --no-index --no-compile --no-deps @checked
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    & $Python -m pip --python $runtime check
    if ($LASTEXITCODE -ne 0) { throw 'Dependency consistency check failed.' }
}

& (Join-Path $PSScriptRoot 'build.ps1') -Python $runtime -CheckOnly
if (-not $SkipUI) {
    $ui = Join-Path $Cache 'review_ui_deps'
    $module = Join-Path $ui 'node_modules/jsdom/package.json'
    if (-not (Test-Path -LiteralPath $module)) {
        if (Test-Path -LiteralPath (Join-Path $ui 'node_modules')) {
            throw "Existing node_modules is incomplete. Choose a clean -Cache directory. $ui"
        }
        [void][IO.Directory]::CreateDirectory($ui)
        foreach ($file in 'package.json','package-lock.json') {
            $source = Join-Path $PSScriptRoot "tests/$file"
            $destination = Join-Path $ui $file
            if (Test-Path -LiteralPath $destination) {
                if ((Get-FileHash -LiteralPath $source).Hash -ne (Get-FileHash -LiteralPath $destination).Hash) {
                    throw "Existing configuration differs from source. Choose a clean -Cache directory. $destination"
                }
            } else { Copy-Item -LiteralPath $source -Destination $destination }
        }
        $options = @('ci','--prefix',$ui,'--cache',$NpmCache,'--ignore-scripts','--no-audit','--no-fund')
        if ($Offline) { $options += '--offline' }
        & npm.cmd @options
        if ($LASTEXITCODE -ne 0) { throw 'UI test dependency installation failed.' }
    }
    $version = (Get-Content -LiteralPath $module -Encoding UTF8 -Raw | ConvertFrom-Json).version
    $requested = (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'tests/package.json') -Encoding UTF8 -Raw | ConvertFrom-Json).dependencies.jsdom
    if ($version -ne $requested) { throw "Expected jsdom $requested, found $version." }
    Write-Output "Review UI tests ready. jsdom $version"
}
Write-Output "Python runtime ready. $runtime"
