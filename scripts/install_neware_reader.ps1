[CmdletBinding()]
param([string]$PythonPath = "python")
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $RepoRoot
try {
    & $PythonPath -m pip install -e ".[neware,dev]"
    if ($LASTEXITCODE -ne 0) { throw "pip install failed: $LASTEXITCODE" }
    & $PythonPath -c "import importlib.metadata, openreadout; print('openreadout', importlib.metadata.version('openreadout'))"
    if ($LASTEXITCODE -ne 0) { throw "OpenReadout import check failed" }
    & $PythonPath -m pytest -q tests/test_neware.py
    if ($LASTEXITCODE -ne 0) { throw "Neware adapter tests failed" }
    Write-Host "INSTALL_SMOKE_TEST_PASSED"
    Write-Host "A real-data parse and BTSDA comparison are still required for the exact local NDC version."
}
finally { Pop-Location }
