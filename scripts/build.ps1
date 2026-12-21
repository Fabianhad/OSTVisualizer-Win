Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$ActivateScript = Join-Path $ProjectRoot 'venv\Scripts\Activate.ps1'
$MainScript = Join-Path $ProjectRoot 'Visualizer.py'
$McpScript = Join-Path $ProjectRoot 'McpServer.py'
$TakeoffScript = Join-Path $ProjectRoot 'McpTakeoffServer.py'
$OutDir = Join-Path $ProjectRoot 'dist_visualizer'
$McpOutDir = Join-Path $ProjectRoot 'dist_mcp'
$TakeoffOutDir = Join-Path $ProjectRoot 'dist_takeoff_mcp'
$IconPath = Join-Path $ProjectRoot 'ost_visualizer\resources\icon.ico'
$TemplatePath = Join-Path $ProjectRoot 'ost_visualizer\presentation\visualization\renderers\threejs\templates\viewer.html'
$IconsDir = Join-Path $ProjectRoot 'ost_visualizer\resources\icons'
$TowerCraneModelsDir = Join-Path $ProjectRoot 'ost_visualizer\resources\models'
$SecretsPublicKeyPath = Join-Path $ProjectRoot '.secrets\license_public_key.pem'
$CommonNofollowArgs = @(
    "--nofollow-import-to=aifc,antigravity,asynchat,asyncore,audioop,cgitb,chunk,codeop,crypt,doctest,ensurepip,faulthandler,ftplib,genericpath,idlelib,imaplib,imghdr,lib2to3,mailbox,mailcap,modulefinder,msilib,nis,nntplib,nt,opcode,ossaudiodev,pickletools,pipes,poplib,posix,pydoc_data"
    "--nofollow-import-to=quopri,rlcompleter,sched,shelve,smtpd,smtplib,sndhdr,spwd,sqlite3,sre_compile,sre_constants,sre_parse,sunau,symtable,syslog,tabnanny,telnetlib,test,this,token,trace,tty,turtle,turtledemo,uu,venv,wave,winsound,wsgiref,xdrlib,zipapp,Nuitka"
)
$DesktopTrimArgs = @(
    '--noinclude-qt-plugins=tls'
    '--nofollow-import-to=pywin,win32ui'
    '--noinclude-dlls=PySide6/qt-plugins/platforms/qdirect2d.dll'
    '--noinclude-dlls=PySide6/qt-plugins/platforms/qminimal.dll'
    '--noinclude-dlls=PySide6/qt-plugins/platforms/qoffscreen.dll'
)

if (-not (Test-Path $ActivateScript)) {
    Write-Host "ERROR: Virtual environment not found. Run scripts\setup.ps1 first." -ForegroundColor Red
    exit 1
}

. $ActivateScript

Import-Module (Join-Path $PSScriptRoot 'nuitka-version-info.psm1') -Force
$VisualizerVersionInfoArgs = Get-NuitkaVersionInfoArguments -ProjectRoot $ProjectRoot -Target visualizer
$McpVersionInfoArgs = Get-NuitkaVersionInfoArguments -ProjectRoot $ProjectRoot -Target mcp
$TakeoffVersionInfoArgs = Get-NuitkaVersionInfoArguments -ProjectRoot $ProjectRoot -Target takeoff-mcp

$CpuCores = $env:NUMBER_OF_PROCESSORS
Write-Host "OST Visualizer - Release Build" -ForegroundColor Cyan
Write-Host "  Parallel Jobs: $CpuCores" -ForegroundColor Green

if (-not (Test-Path $SecretsPublicKeyPath)) {
    Write-Host "ERROR: Missing bundled license public key: $SecretsPublicKeyPath" -ForegroundColor Red
    Write-Host "Copy the server public key to .secrets\license_public_key.pem before building." -ForegroundColor Yellow
    exit 1
}

Import-Module (Join-Path $PSScriptRoot 'native-module-build.psm1') -Force
Invoke-NativeModuleBuild -ProjectRoot $ProjectRoot

$nuitkaArgs = @(
    '--standalone'
    '--windows-console-mode=disable'
    "--output-dir=$OutDir"
    '--enable-plugin=pyside6'
    '--include-windows-runtime-dlls=no'
    "--windows-icon-from-ico=$IconPath"
    "--include-data-file=$IconPath=ost_visualizer/resources/icon.ico"
    "--include-data-file=$SecretsPublicKeyPath=ost_visualizer/config/license_public_key.pem"
    "--include-data-file=$TemplatePath=ost_visualizer/presentation/visualization/renderers/threejs/templates/viewer.html"
    "--include-data-dir=$IconsDir=ost_visualizer/resources/icons"
    "--include-data-dir=$TowerCraneModelsDir=ost_visualizer/resources/models"
) + $CommonNofollowArgs + $DesktopTrimArgs + $VisualizerVersionInfoArgs + @(
    '--assume-yes-for-downloads'
    '--lto=yes'
    "--jobs=$CpuCores"
    '--low-memory'
    $MainScript
)

$StartTime = Get-Date

function Invoke-NuitkaBuild {
    param(
        [Parameter(Mandatory = $true)]
        [string] $Label,
        [Parameter(Mandatory = $true)]
        [string[]] $Arguments
    )

    Write-Host $Label -ForegroundColor Cyan
    & nuitka @Arguments
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: Nuitka failed while $($Label.ToLowerInvariant())" -ForegroundColor Red
        exit $LASTEXITCODE
    }
}

Invoke-NuitkaBuild -Label "Building desktop app..." -Arguments $nuitkaArgs

$mcpNuitkaArgs = @(
    '--standalone'
    '--windows-console-mode=force'
    "--output-dir=$McpOutDir"
    '--output-filename=ostv-mcp.exe'
    '--include-windows-runtime-dlls=no'
    "--nofollow-import-to=PySide6,ost_visualizer.config.di_config"
) + $CommonNofollowArgs + $McpVersionInfoArgs + @(
    '--assume-yes-for-downloads'
    '--lto=yes'
    "--jobs=$CpuCores"
    '--low-memory'
    $McpScript
)

Invoke-NuitkaBuild -Label "Building lightweight MCP helper..." -Arguments $mcpNuitkaArgs

$takeoffNuitkaArgs = @(
    '--standalone'
    '--windows-console-mode=force'
    "--output-dir=$TakeoffOutDir"
    '--output-filename=ostv-takeoff-mcp.exe'
    '--include-windows-runtime-dlls=no'
    "--nofollow-import-to=PySide6,shiboken6,ost_visualizer.presentation,ost_visualizer.config.di_config,ost_visualizer.mcp_server"
) + $CommonNofollowArgs + $TakeoffVersionInfoArgs + @(
    '--assume-yes-for-downloads'
    '--lto=yes'
    "--jobs=$CpuCores"
    '--low-memory'
    $TakeoffScript
)

Invoke-NuitkaBuild -Label "Building AI takeoff MCP proxy..." -Arguments $takeoffNuitkaArgs

$McpBuildDir = Join-Path $McpOutDir 'McpServer.dist'
$McpHelperExe = Join-Path $McpBuildDir 'ostv-mcp.exe'
$TakeoffBuildDir = Join-Path $TakeoffOutDir 'McpTakeoffServer.dist'
$TakeoffHelperExe = Join-Path $TakeoffBuildDir 'ostv-takeoff-mcp.exe'
$DesktopBuildDir = Join-Path $OutDir 'Visualizer.dist'
if (-not (Test-Path $McpHelperExe)) {
    Write-Host "ERROR: MCP helper build did not produce $McpHelperExe" -ForegroundColor Red
    exit 1
}
if (-not (Test-Path $TakeoffHelperExe)) {
    Write-Host "ERROR: AI takeoff MCP build did not produce $TakeoffHelperExe" -ForegroundColor Red
    exit 1
}
if (Test-Path $DesktopBuildDir) {
    Copy-Item (Join-Path $McpBuildDir '*') -Destination $DesktopBuildDir -Recurse -Force
    Copy-Item (Join-Path $TakeoffBuildDir '*') -Destination $DesktopBuildDir -Recurse -Force
    Write-Host "Copied MCP helpers and runtime files into desktop distribution." -ForegroundColor Green
}
else {
    Write-Host "ERROR: Desktop distribution directory not found: $DesktopBuildDir" -ForegroundColor Red
    exit 1
}

$Duration = (Get-Date) - $StartTime
Write-Host "Build completed in $($Duration.ToString('hh\:mm\:ss'))" -ForegroundColor Green
