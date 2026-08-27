$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $VenvPython)) {
    throw ".venv가 없습니다. scripts/setup-ai.ps1을 먼저 실행하세요."
}

Push-Location $ProjectRoot
try {
    & $VenvPython -m uvicorn services.ai.app.main:app --host 127.0.0.1 --port 8001 --reload
}
finally {
    Pop-Location
}
