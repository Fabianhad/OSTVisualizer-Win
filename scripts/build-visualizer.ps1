Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$ActivateScript = Join-Path $ProjectRoot 'venv\Scripts\Activate.ps1'
$MainScript = Join-Path $ProjectRoot 'Visualizer.py'
$OutDir = Join-Path $ProjectRoot 'dist_visualizer'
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

if (-not (Test-Path $SecretsPublicKeyPath)) {
    Write-Host "ERROR: Missing bundled license public key: $SecretsPublicKeyPath" -ForegroundColor Red
    Write-Host "Copy the server public key to .secrets\license_public_key.pem before building." -ForegroundColor Yellow
    exit 1
}

. $ActivateScript

Import-Module (Join-Path $PSScriptRoot 'nuitka-version-info.psm1') -Force
$VisualizerVersionInfoArgs = Get-NuitkaVersionInfoArguments -ProjectRoot $ProjectRoot -Target visualizer

Import-Module (Join-Path $PSScriptRoot 'native-module-build.psm1') -Force
Invoke-NativeModuleBuild -ProjectRoot $ProjectRoot

$CpuCores = $env:NUMBER_OF_PROCESSORS
$NuitkaArgs = @(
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
Write-Host "OST Visualizer - Desktop Release Build" -ForegroundColor Cyan
Write-Host "  Parallel Jobs: $CpuCores" -ForegroundColor Green
Write-Host "Building desktop app..." -ForegroundColor Cyan

& nuitka @NuitkaArgs
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: Nuitka failed while building the desktop app." -ForegroundColor Red
    exit $LASTEXITCODE
}

$Duration = (Get-Date) - $StartTime
Write-Host "Desktop build completed in $($Duration.ToString('hh\:mm\:ss'))" -ForegroundColor Green
