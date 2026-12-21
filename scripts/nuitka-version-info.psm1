Set-StrictMode -Version Latest

function Get-NuitkaVersionInfoArguments {
    param(
        [Parameter(Mandatory = $true)]
        [string] $ProjectRoot,
        [Parameter(Mandatory = $true)]
        [string] $Target,
        [string] $PythonExe = 'python',
        [string] $ApplicationInfoPath = ''
    )

    $Tool = Join-Path $ProjectRoot 'tools\nuitka_version_info.py'
    $ToolArguments = @('-B', $Tool, '--target', $Target)
    if ($ApplicationInfoPath) {
        $ToolArguments += @('--application-info', $ApplicationInfoPath)
    }
    $Arguments = @(& $PythonExe @ToolArguments)
    if ($LASTEXITCODE -ne 0) {
        throw "Cannot make the Windows version information of the $Target exe (tools\nuitka_version_info.py exit code $LASTEXITCODE); see the error above."
    }
    return $Arguments
}

Export-ModuleMember -Function Get-NuitkaVersionInfoArguments
