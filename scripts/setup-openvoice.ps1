param(
    [string]$EnvironmentName = "dtts-openvoice"
)

$ErrorActionPreference = "Stop"

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Conda = Join-Path $env:USERPROFILE "miniforge3\Scripts\conda.exe"
$OpenVoiceRoot = Join-Path $ProjectRoot "vendor\OpenVoice"
$CheckpointRoot = Join-Path $OpenVoiceRoot "checkpoints_v2"
$ConverterConfig = Join-Path $CheckpointRoot "converter\config.json"
$ConverterCheckpoint = Join-Path $CheckpointRoot "converter\checkpoint.pth"
$DownloadRoot = Join-Path $ProjectRoot "storage\downloads"
$ConverterConfigUrl = "https://huggingface.co/myshell-ai/OpenVoiceV2/resolve/main/converter/config.json"
$ConverterCheckpointUrl = "https://huggingface.co/myshell-ai/OpenVoiceV2/resolve/main/converter/checkpoint.pth"

if (-not (Test-Path -LiteralPath $Conda)) {
    throw "Miniforge Conda를 찾지 못했습니다: $Conda"
}
if (-not (Test-Path -LiteralPath (Join-Path $OpenVoiceRoot "openvoice\api.py"))) {
    throw "OpenVoice 공식 소스가 없습니다: $OpenVoiceRoot"
}

$environmentExists = & $Conda env list --json |
    ConvertFrom-Json |
    Select-Object -ExpandProperty envs |
    Where-Object { (Split-Path $_ -Leaf) -eq $EnvironmentName }
if (-not $environmentExists) {
    Write-Host "[install] OpenVoice Python 3.9 독립 환경" -ForegroundColor Yellow
    & $Conda create -n $EnvironmentName python=3.9 pip -y
    if ($LASTEXITCODE -ne 0) { throw "OpenVoice Conda 환경 생성에 실패했습니다." }
}

$OpenVoicePython = Join-Path $env:USERPROFILE "miniforge3\envs\$EnvironmentName\python.exe"
if (-not (Test-Path -LiteralPath $OpenVoicePython)) {
    throw "OpenVoice Python 실행 파일을 찾지 못했습니다: $OpenVoicePython"
}

Write-Host "[install] CPU PyTorch와 최소 음색 변환 의존성" -ForegroundColor Yellow
& $OpenVoicePython -m pip install --disable-pip-version-check `
    --index-url https://download.pytorch.org/whl/cpu torch==2.2.2
if ($LASTEXITCODE -ne 0) { throw "CPU PyTorch 설치에 실패했습니다." }

& $OpenVoicePython -m pip install --disable-pip-version-check `
    numpy==1.23.5 librosa==0.9.1 soundfile==0.12.1 `
    eng_to_ipa==0.0.2 inflect==7.0.0 unidecode==1.3.7 `
    pypinyin==0.50.0 cn2an==0.5.22 jieba==0.42.1
if ($LASTEXITCODE -ne 0) { throw "OpenVoice 최소 의존성 설치에 실패했습니다." }

& $OpenVoicePython -m pip install --disable-pip-version-check `
    --no-deps --editable $OpenVoiceRoot
if ($LASTEXITCODE -ne 0) { throw "OpenVoice 패키지 설치에 실패했습니다." }

if (-not (Test-Path -LiteralPath $ConverterConfig) -or
    -not (Test-Path -LiteralPath $ConverterCheckpoint)) {
    New-Item -ItemType Directory -Path $DownloadRoot -Force | Out-Null
    New-Item -ItemType Directory -Path (Split-Path $ConverterConfig -Parent) -Force |
        Out-Null
    if (-not (Test-Path -LiteralPath $ConverterConfig)) {
        Write-Host "[download] OpenVoice V2 converter 설정" -ForegroundColor Yellow
        Invoke-WebRequest -UseBasicParsing -Uri $ConverterConfigUrl -OutFile $ConverterConfig
    }
    if (-not (Test-Path -LiteralPath $ConverterCheckpoint)) {
        Write-Host "[download] OpenVoice V2 converter 모델" -ForegroundColor Yellow
        $partialPath = "$ConverterCheckpoint.partial"
        if (Test-Path -LiteralPath $partialPath) {
            Remove-Item -LiteralPath $partialPath -Force
        }
        Invoke-WebRequest -UseBasicParsing -Uri $ConverterCheckpointUrl -OutFile $partialPath
        Move-Item -LiteralPath $partialPath -Destination $ConverterCheckpoint
    }
}

if (-not (Test-Path -LiteralPath $ConverterConfig)) {
    throw "OpenVoice converter 설정 파일을 찾지 못했습니다: $ConverterConfig"
}
if (-not (Test-Path -LiteralPath $ConverterCheckpoint)) {
    throw "OpenVoice converter 모델 파일을 찾지 못했습니다: $ConverterCheckpoint"
}

& $OpenVoicePython -c "import torch; from openvoice.api import ToneColorConverter; print('python-ok'); print('torch=' + torch.__version__); print('cuda=' + str(torch.cuda.is_available()))"
if ($LASTEXITCODE -ne 0) { throw "OpenVoice import 검사에 실패했습니다." }

$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $ConverterCheckpoint).Hash.ToLowerInvariant()
Write-Host "[ready] OpenVoice V2 CPU 변환 환경" -ForegroundColor Green
Write-Host "checkpoint_sha256=$hash"
