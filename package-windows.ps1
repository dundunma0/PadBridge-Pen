[CmdletBinding()]
param(
    [string]$Python = '',
    [string]$Venv = '',
    [switch]$SkipTests
)

# One-command Windows release build: runtime, tests, Inno Setup and packages.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

function Invoke-Native {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed ($LASTEXITCODE): $Program $($Arguments -join ' ')"
    }
}

if ($Venv) {
    $venvRoot = if ([IO.Path]::IsPathRooted($Venv)) { $Venv } else { Join-Path $PSScriptRoot $Venv }
}
else {
    $venvRoot = Join-Path $PSScriptRoot '.venv'
}
$venvPython = Join-Path $venvRoot 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $venvPython)) {
    if ($Venv) { throw "Virtual environment not found: $venvRoot" }
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass',
                   '-File', (Join-Path $PSScriptRoot 'bootstrap.ps1'))
    if ($Python) { $arguments += @('-Python', $Python) }
    Invoke-Native 'powershell.exe' $arguments
}

$basePrefix = (& $venvPython -c "import sys; print(sys.base_prefix)").Trim()
if ($basePrefix -and (Test-Path -LiteralPath (Join-Path $basePrefix 'conda-meta'))) {
    Write-Warning 'Conda-based Python detected. If the packaged EXE fails to start or misses DLLs, build with an official CPython environment and pass -Venv.'
}

if (-not $SkipTests) {
    Invoke-Native $venvPython @('-m', 'pip', 'install', '--only-binary=:all:',
                               '-r', (Join-Path $PSScriptRoot 'requirements-windows-dev.txt'))
    $env:PYTHONUTF8 = '1'
    $env:PYTHONPATH = "$PSScriptRoot;$(Join-Path $PSScriptRoot 'vendor\opendisplay-x11')"
    Invoke-Native $venvPython @('-m', 'pytest', '-q', 'tests/test_network.py', 'tests/windows',
                                'vendor/opendisplay-x11/tests/test_protocol.py',
                                'vendor/opendisplay-x11/tests/test_annexb.py')
    Invoke-Native $venvPython @((Join-Path $PSScriptRoot 'app.py'), 'encoder-test')
}
else {
    Write-Host 'Skipping tests (-SkipTests).'
}

Invoke-Native 'powershell.exe' @('-NoProfile', '-ExecutionPolicy', 'Bypass',
                                 '-File', (Join-Path $PSScriptRoot 'packaging\bootstrap_inno.ps1'))
Invoke-Native $venvPython @((Join-Path $PSScriptRoot 'packaging\build_windows.py'))
Invoke-Native (Join-Path $PSScriptRoot 'dist\PadBridge\PadBridge.exe') @('doctor')

$version = (& $venvPython -c "import sys; sys.path.insert(0, r'$PSScriptRoot'); from padbridge_app import __version__; print(__version__)").Trim()
$outputs = @(
    "padbridge-$version-windows-x64-setup.exe",
    "padbridge-$version-windows-x64.zip",
    'SHA256SUMS-windows'
)
Write-Host "`nBuild outputs:"
foreach ($name in $outputs) {
    $path = Join-Path $PSScriptRoot "dist\$name"
    if (-not (Test-Path -LiteralPath $path)) { throw "Missing build output: $path" }
    $item = Get-Item -LiteralPath $path
    '{0,-48} {1,10:N0} bytes' -f $item.Name, $item.Length
}
