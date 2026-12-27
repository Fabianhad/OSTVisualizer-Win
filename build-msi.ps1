Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Write-Host "OST Visualizer MSI Builder" -ForegroundColor Cyan

$ScriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { Get-Location }
Write-Host "Script Directory: $ScriptDir" -ForegroundColor Gray

$BuildOutputDir = Join-Path $ScriptDir 'dist_visualizer\Visualizer.dist'
$ApplicationInfoFile = Join-Path $ScriptDir 'ost_visualizer\application\dtos\application_info.py'
$RepoMsiConfigFile = Join-Path $ScriptDir 'installer\ostvisualizer.json'
$LicenseFile = Join-Path $ScriptDir 'installer\License.rtf'
$GeneratorScript = Join-Path $ScriptDir 'tools\build_msi.py'
$PythonExe = Join-Path $ScriptDir 'venv\Scripts\python.exe'
$MsiWorkDir = Join-Path $ScriptDir 'build\msi'

function Stop-Build {
    param([Parameter(Mandatory = $true)] [string[]] $Lines)

    Write-Host "ERROR: $($Lines[0])" -ForegroundColor Red
    foreach ($Line in ($Lines | Select-Object -Skip 1)) {
        Write-Host "  $Line" -ForegroundColor Red
    }
    Read-Host "Press Enter to exit"
    exit 1
}

Write-Host "Step 1/4: Validating prerequisites..." -ForegroundColor Cyan

if (-not (Test-Path $BuildOutputDir)) {
    Stop-Build @("Build output not found.", "Expected: $BuildOutputDir", "Please run scripts\build.ps1 first to compile the application.")
}
Write-Host "  Build output found" -ForegroundColor Green

foreach ($Required in @($RepoMsiConfigFile, $LicenseFile, $GeneratorScript, $PythonExe, $ApplicationInfoFile)) {
    if (-not (Test-Path $Required)) {
        Stop-Build @("Required file not found.", "Expected: $Required")
    }
}
Write-Host "  Installer definition, license, generator and Python found" -ForegroundColor Green

if (-not (Get-Command wix -ErrorAction SilentlyContinue)) {
    Stop-Build @("WiX Toolset 6 not found.", "Install it with: dotnet tool install --global wix", "and its UI extension with: wix extension add --global WixToolset.UI.wixext")
}
Write-Host "  WiX Toolset found" -ForegroundColor Green

Write-Host "`nStep 2/4: Extracting version from source code..." -ForegroundColor Cyan

$VersionPattern = 'APPLICATION_VERSION\s*=\s*"([0-9]+\.[0-9]+(?:\.[0-9]+){0,2})"'
$FileContent = Get-Content $ApplicationInfoFile -Raw

if ($FileContent -match $VersionPattern) {
    $Version = $Matches[1]
    Write-Host "  Version extracted: $Version" -ForegroundColor Green
} else {
    Stop-Build @("Could not extract APPLICATION_VERSION from application_info.py", "Please ensure APPLICATION_VERSION is defined in the format: APPLICATION_VERSION = `"x.x`", `"x.x.x`" or `"x.x.x.x`"")
}

Write-Host "`nStep 3/4: Building MSI package..." -ForegroundColor Cyan
Write-Host "  This may take a few minutes..." -ForegroundColor Gray

$ConsoleEncoding = [Console]::OutputEncoding
try {
    [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
    & $PythonExe -X utf8 -B $GeneratorScript --config $RepoMsiConfigFile --staging $BuildOutputDir --output-dir $MsiWorkDir --version $Version | Tee-Object -Variable BuildOutput | Out-Host
} finally {
    [Console]::OutputEncoding = $ConsoleEncoding
}
if ($LASTEXITCODE -ne 0) {
    Stop-Build @("Failed to build MSI package.", "tools\build_msi.py exited with code $LASTEXITCODE")
}
Write-Host "  MSI build completed successfully" -ForegroundColor Green

Write-Host "`nStep 4/4: Moving MSI to output location..." -ForegroundColor Cyan

$MSIFile = Split-Path -Leaf ($BuildOutput | Select-Object -Last 1)
$SourceMSI = Join-Path $MsiWorkDir $MSIFile
$DestMSI = Join-Path $ScriptDir $MSIFile

if (-not (Test-Path $SourceMSI)) {
    Stop-Build @("MSI file was not created.", "Expected: $SourceMSI")
}

try {
    if (Test-Path $DestMSI) {
        Remove-Item $DestMSI -Force
    }
    Move-Item $SourceMSI $DestMSI -Force
    Write-Host "  MSI moved successfully" -ForegroundColor Green
} catch {
    Write-Host "WARNING: Failed to move MSI file." -ForegroundColor Yellow
    Write-Host "  MSI is available at: $SourceMSI" -ForegroundColor Yellow
    $DestMSI = $SourceMSI
}

Write-Host "MSI Package Created Successfully!" -ForegroundColor Green
Write-Host "" -ForegroundColor Green
Write-Host "  Version:  $Version" -ForegroundColor Cyan
Write-Host "  File:     $MSIFile" -ForegroundColor Cyan
Write-Host "  Location: $DestMSI" -ForegroundColor Cyan
Write-Host "" -ForegroundColor Green
Write-Host "The MSI asks whether to install for all users or only for the current user;" -ForegroundColor Cyan
Write-Host "it includes the .ost and .osp file associations for the chosen scope." -ForegroundColor Cyan

Read-Host "Press Enter to exit"
