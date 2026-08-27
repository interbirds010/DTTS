$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$webRoot = Join-Path $projectRoot "apps\web"

if (-not (Test-Path -LiteralPath (Join-Path $webRoot "node_modules"))) {
    throw "웹 의존성이 없습니다. apps/web 폴더에서 npm install을 먼저 실행하세요."
}

Push-Location $webRoot
try {
    npm run dev
}
finally {
    Pop-Location
}
