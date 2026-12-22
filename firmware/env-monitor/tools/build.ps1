param(
    [string]$BuildDir = "build",
    [switch]$Clean
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

# Locate ARM GNU Toolchain
$gcc = Get-ChildItem "C:\Program Files (x86)\Arm GNU Toolchain arm-none-eabi","C:\Program Files\Arm GNU Toolchain arm-none-eabi" -Recurse -Filter "arm-none-eabi-gcc.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $gcc) { throw "arm-none-eabi-gcc not found" }
$gccBin = $gcc.DirectoryName

# Locate CMake / Ninja (allow them to already be on PATH)
$cmake = Get-Command cmake -ErrorAction SilentlyContinue
if (-not $cmake) {
    $cmakeExe = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter "cmake.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmakeExe) { $cmakeDir = $cmakeExe.DirectoryName } else { throw "cmake not found" }
} else { $cmakeDir = Split-Path -Parent $cmake.Source }

$ninja = Get-Command ninja -ErrorAction SilentlyContinue
if (-not $ninja) {
    $ninjaExe = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter "ninja.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($ninjaExe) { $ninjaDir = $ninjaExe.DirectoryName } else { $ninjaDir = $null }
} else { $ninjaDir = Split-Path -Parent $ninja.Source }

$env:PATH = "$gccBin;$cmakeDir;" + ($(if ($ninjaDir) { "$ninjaDir;" } else { "" })) + $env:PATH
Set-Location $root

if ($Clean -and (Test-Path $BuildDir)) { Remove-Item -Recurse -Force $BuildDir }
$genArgs = @("-S", ".", "-B", $BuildDir, "-DCMAKE_TOOLCHAIN_FILE=cmake/arm-none-eabi.cmake")
if ($ninjaDir) { $genArgs += @("-G", "Ninja") }
& cmake @genArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& cmake --build $BuildDir
exit $LASTEXITCODE
