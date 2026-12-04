<#
.SYNOPSIS
    Build a standalone Windows executable for SENSYS FGM3D Magnetic Field Analyzer.

.DESCRIPTION
    Runs the automated test suite and packages the application with PyInstaller.
    By default builds a fast-starting folder distribution (`dist\SensysAnalyzer\`).
    Use `-OneFile` to build a single portable `dist\SensysAnalyzer.exe`.

.EXAMPLE
    .\build_exe.ps1
    .\build_exe.ps1 -OneFile
    .\build_exe.ps1 -SkipTests
#>
[CmdletBinding()]
param(
    [switch]$OneFile,
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"

$Python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    $Python = "python"
}

Write-Host "Using Python: $Python" -ForegroundColor Cyan

# Verify PyInstaller is installed
& $Python -m PyInstaller --version *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Error "PyInstaller is not installed. Run: $Python -m pip install -r requirements-build.txt"
    exit 1
}

if (-not $SkipTests) {
    Write-Host "Running automated tests..." -ForegroundColor Cyan
    & $Python -m unittest discover -s tests -v
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Tests failed. Aborting build."
        exit 1
    }
}

if ($OneFile) {
    Write-Host "Building single-file executable (dist\SensysAnalyzer.exe)..." -ForegroundColor Cyan
    & $Python -m PyInstaller `
        --clean `
        --noconfirm `
        --onefile `
        --windowed `
        --name "SensysAnalyzer" `
        --icon "img\icon.ico" `
        --add-data "img\icon.ico;img" `
        --hidden-import "serial.tools.list_ports_windows" `
        --exclude-module tkinter `
        --exclude-module matplotlib `
        --exclude-module PIL `
        --exclude-module PyQt5 `
        --exclude-module PySide6 `
        main.py
} else {
    Write-Host "Building folder distribution (dist\SensysAnalyzer\)..." -ForegroundColor Cyan
    & $Python -m PyInstaller --clean --noconfirm sensys_analyzer.spec
}

if ($LASTEXITCODE -ne 0) {
    Write-Error "PyInstaller build failed."
    exit 1
}

Write-Host ""
if ($OneFile) {
    Write-Host "Build complete: dist\SensysAnalyzer.exe" -ForegroundColor Green
} else {
    Write-Host "Build complete: dist\SensysAnalyzer\SensysAnalyzer.exe" -ForegroundColor Green
    Write-Host "Tip: Zip the entire 'dist\SensysAnalyzer' folder to distribute to other PCs." -ForegroundColor Yellow
}
