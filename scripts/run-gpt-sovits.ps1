$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$EngineRoot = Join-Path $ProjectRoot "vendor\GPT-SoVITS"
$EnginePython = Join-Path $env:USERPROFILE "miniforge3\envs\dtts-gpt-sovits\python.exe"
$InferenceConfig = Join-Path $ProjectRoot "services\ai\config\gpt-sovits-v2pro.yaml"

if (-not (Test-Path -LiteralPath $EngineRoot)) {
    throw "GPT-SoVITS가 없습니다. scripts/setup-gpt-sovits.ps1을 먼저 실행하세요."
}

if (-not (Test-Path -LiteralPath $EnginePython)) {
    throw "GPT-SoVITS Python 런타임을 찾지 못했습니다. scripts/install-gpt-sovits-korean.ps1을 먼저 실행하세요."
}
if (-not (Test-Path -LiteralPath $InferenceConfig)) {
    throw "DTTS V2Pro 추론 설정을 찾지 못했습니다: $InferenceConfig"
}

Push-Location $EngineRoot
try {
    # GTX 16xx(Turing, 비 RTX)에서는 일부 GPT-SoVITS FP16 디코더 연산이
    # 오류 없이 무음으로 끝날 수 있으므로 안정적인 FP32 추론을 사용합니다.
    $env:is_half = "False"
    # GPT-SoVITS는 한국어 G2P 중 생성되는 현대/옛한글 자모와 음소를 콘솔에
    # 출력합니다. Windows의 기본 cp949 콘솔에서는 일부 문자를 표현하지 못해
    # 합성 요청 자체가 UnicodeEncodeError로 중단되므로 UTF-8 출력을 강제합니다.
    $env:PYTHONUTF8 = "1"
    $env:PYTHONIOENCODING = "utf-8"
    & $EnginePython api_v2.py -a 127.0.0.1 -p 9880 -c $InferenceConfig
}
finally {
    Pop-Location
}
