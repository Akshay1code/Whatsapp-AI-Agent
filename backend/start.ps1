$ErrorActionPreference = "Stop"
$python = Join-Path $PSScriptRoot "venv/Scripts/python.exe"
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Backend virtual environment missing at $python. Follow OPERATIONS.md to install backend dependencies."
}

Push-Location -LiteralPath $PSScriptRoot
try {
    & $python -E -s app.py
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
