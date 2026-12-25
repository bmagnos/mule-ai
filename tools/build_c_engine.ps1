# Builds the C engine of the fast simulation (mule_game/sim/c_engine) into
# mule_game/sim/c_engine/mule_engine.dll (.so elsewhere). The DLL is not
# committed: run this once after checking out, and again after any change to
# the C sources.
#
#     powershell -ExecutionPolicy Bypass -File tools\build_c_engine.ps1 [-Gcc <path to gcc.exe>]
#
# Needs a 64-bit GCC (WinLibs MinGW-w64). The default is the one in
# %USERPROFILE%\winlibs\mingw64\bin; it is put on PATH for this script only.
# Then: python tools/check_fastsim.py --engine c   (must say "0 differ").
param(
    [string]$Gcc = "$env:USERPROFILE\winlibs\mingw64\bin\gcc.exe"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$src = Join-Path $root "mule_game\sim\c_engine"
if (-not (Test-Path $Gcc)) {
    $found = Get-Command gcc -ErrorAction SilentlyContinue
    if ($null -eq $found) { throw "gcc not found ($Gcc); pass -Gcc <path to gcc.exe>" }
    $Gcc = $found.Source
}
$env:PATH = (Split-Path -Parent $Gcc) + ";" + $env:PATH
$out = Join-Path $src "mule_engine.dll"
# a running simulation keeps the old library open: Windows lets it be renamed
# (not overwritten), so it is moved aside and removed by a later build
Get-ChildItem $src -Filter "mule_engine.*.old.dll" | ForEach-Object {
    try { Remove-Item $_.FullName -ErrorAction Stop } catch { }
}
if (Test-Path $out) {
    try { Remove-Item $out -ErrorAction Stop }
    catch { Rename-Item $out ("mule_engine." + (Get-Date -Format "yyyyMMddHHmmss") + ".old.dll") }
}
$sources = @("auction.c", "traders.c", "planner.c", "genome.c", "ai.c" | ForEach-Object { Join-Path $src $_ })
# -static-libgcc: the DLL needs nothing from the MinGW folder at run time
& $Gcc -O2 -std=c11 -Wall -Wextra -Wno-unused-parameter -shared -static-libgcc `
    -o $out $sources
if ($LASTEXITCODE -ne 0) { throw "gcc failed ($LASTEXITCODE)" }
Write-Host "built $out"
