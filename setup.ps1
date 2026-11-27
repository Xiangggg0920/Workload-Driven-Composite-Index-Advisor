[CmdletBinding()]
param(
    [string]$Acceptance,
    [switch]$PythonOnly
)

$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        & py -3.11 -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python 3.11 environment.' }
    }
    . (Join-Path $PSScriptRoot 'benchmark/workflow.ps1')
    Invoke-ProjectPython -c 'import sys, struct; assert sys.version_info[:2] == (3, 11) and struct.calcsize(chr(80)) == 8, sys.version'
    Invoke-ProjectPython -m pip install -r dataset/requirements.txt -r analysis/requirements-3c.txt
    if ($PythonOnly) { return }

    if (-not (Test-Path -LiteralPath '.env' -PathType Leaf)) {
        # File.Copy without overwrite also protects a file created concurrently.
        [IO.File]::Copy((Join-Path $PSScriptRoot '.env.example'), (Join-Path $PSScriptRoot '.env'))
        Write-Host 'Created .env. Fill in the PostgreSQL settings and run setup.ps1 again.'
        return
    }

    $setupArgs = @('-m', 'dataset.setup_environment')
    if ($Acceptance) { $setupArgs += @('--acceptance', $Acceptance) }
    Invoke-ProjectPython @setupArgs
}
finally {
    Pop-Location
}
