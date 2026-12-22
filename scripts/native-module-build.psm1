Set-StrictMode -Version Latest
Import-Module (Join-Path $PSScriptRoot 'native-dependency-install.psm1') -Force

# The .pyd files are not tracked: a release build first brings every native
# module up to date with its source, then checks that each one exposes what its
# nanobind source binds, so a stale binary never ships.
function Invoke-NativeModuleBuild {
    param(
        [Parameter(Mandatory = $true)]
        [string] $ProjectRoot
    )

    $NativeBuildDir = Join-Path $ProjectRoot 'cpp_extensions\build'
    if (-not (Test-Path $NativeBuildDir)) {
        throw "Native build directory not found: $NativeBuildDir. Run scripts\setup-cpp.ps1 first."
    }

    Assert-QtInstallation -ProjectRoot $ProjectRoot | Out-Null

    Write-Host "Building native modules..." -ForegroundColor Cyan
    cmake --build $NativeBuildDir --config Release --parallel
    if ($LASTEXITCODE -ne 0) {
        throw "Native module build failed (cmake exit code $LASTEXITCODE)."
    }

    Write-Host "Checking native modules against their sources..." -ForegroundColor Cyan
    Push-Location $ProjectRoot
    try {
        python -m unittest tests.architecture.test_native_binding_contract
        $ContractExitCode = $LASTEXITCODE
    }
    finally {
        Pop-Location
    }
    if ($ContractExitCode -ne 0) {
        throw "A native module does not match its source; see the test output above."
    }
}

Export-ModuleMember -Function Invoke-NativeModuleBuild
