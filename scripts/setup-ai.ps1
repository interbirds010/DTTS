$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$Requirements = Join-Path $ProjectRoot "services\ai\requirements.txt"

$Python310 = Get-Command py -ErrorAction SilentlyContinue
if (-not $Python310) {
    throw "Python launcher(py.exe)를 찾지 못했습니다. README의 Python 3.10 설치 명령을 먼저 실행하세요."
}

$Python310Path = & py -3.10 -c "import sys; print(sys.executable)" 2>$null
if ($LASTEXITCODE -ne 0 -or -not $Python310Path) {
    throw "Python 3.10을 찾지 못했습니다. winget install --exact --id Python.Python.3.10"
}

if (-not (Test-Path -LiteralPath $VenvPython)) {
    & py -3.10 -m venv (Join-Path $ProjectRoot ".venv")
}

& $VenvPython -m pip install --upgrade pip setuptools wheel
& $VenvPython -m pip install --requirement $Requirements

# CUDA 런타임을 포함한 공식 PyTorch wheel을 설치합니다.
& $VenvPython -m pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu121

& $VenvPython (Join-Path $ProjectRoot "services\ai\scripts\verify_environment.py")
