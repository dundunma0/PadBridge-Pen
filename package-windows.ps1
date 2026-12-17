[CmdletBinding()]
param(
    [string]$Python = '',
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

$venvPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $venvPython)) {
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass',
                   '-File', (Join-Path $PSScriptRoot 'bootstrap.ps1'))
    if ($Python) { $arguments += @('-Python', $Python) }
    Invoke-Native 'powershell.exe' $arguments
}

if (-not $SkipTests) {
    Invoke-Native $venvPython @('-m', 'pip', 'install', '--only-binary=:all:',
                               '-r', (Join-Path $PSScriptRoot 'requirements-windows-dev.txt'))
    Invoke-Native 'powershell.exe' @('-NoProfile', '-ExecutionPolicy', 'Bypass',
                                     '-File', (Join-Path $PSScriptRoot 'test.ps1'))
}
else {
    Write-Host 'Skipping tests (-SkipTests).'
}

Invoke-Native 'powershell.exe' @('-NoProfile', '-ExecutionPolicy', 'Bypass',
                                 '-File', (Join-Path $PSScriptRoot 'packaging\bootstrap_inno.ps1'))
Invoke-Native $venvPython @((Join-Path $PSScriptRoot 'packaging\build_windows.py'))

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
