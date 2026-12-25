# Runs one of the simulation tools with PyPy instead of CPython.
#
#   powershell -ExecutionPolicy Bypass -File tools\run_pypy.ps1 ai_league.py --games 400 ...
#   powershell -ExecutionPolicy Bypass -File tools\run_pypy.ps1 check_fastsim.py --games 30
#
# PyPy is looked for in $env:MULE_PYPY (the path of pypy.exe), else in a
# pypy\pypy3.11-*\ folder next to the repository's folder (unzipped from
# https://downloads.python.org/pypy/; nothing is installed, PATH is not
# touched). The simulation needs only the standard library. See
# docs/AI_LEAGUE.md ("How fast, and is it the same game?") for what PyPy gains:
# its JIT needs a few hundred games to warm up, so it pays only for long runs.
param(
    [Parameter(Mandatory = $true, Position = 0)][string]$Tool,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$ToolArgs
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$pypy = $env:MULE_PYPY
if (-not $pypy) {
    $found = Get-ChildItem -Path (Join-Path (Split-Path -Parent $repo) "pypy") -Filter "pypy3.11-*" -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 1
    if ($found) { $pypy = Join-Path $found.FullName "pypy.exe" }
}
if (-not $pypy -or -not (Test-Path $pypy)) {
    Write-Error "PyPy not found: set MULE_PYPY to pypy.exe, or unzip pypy3.11-v7.3.x-win64.zip into $(Join-Path (Split-Path -Parent $repo) 'pypy')"
}
$script = $Tool
if (-not (Test-Path $script)) { $script = Join-Path $PSScriptRoot $Tool }
& $pypy $script @ToolArgs
exit $LASTEXITCODE
