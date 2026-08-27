$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VendorRoot = Join-Path $ProjectRoot "vendor"
$EngineRoot = Join-Path $VendorRoot "GPT-SoVITS"
$PretrainedRoot = Join-Path $EngineRoot "GPT_SoVITS\pretrained_models"
$G2PwRoot = Join-Path $EngineRoot "GPT_SoVITS\text\G2PWModel"
$PretrainedArchive = Join-Path $EngineRoot "pretrained_models.zip"
$G2PwArchive = Join-Path $EngineRoot "G2PWModel.zip"
$RequiredPretrainedModels = @(
    "chinese-roberta-wwm-ext-large\config.json",
    "chinese-roberta-wwm-ext-large\pytorch_model.bin",
    "chinese-hubert-base\config.json",
    "chinese-hubert-base\pytorch_model.bin",
    "gsv-v2final-pretrained\s1bert25hz-5kh-longer-epoch=12-step=369668.ckpt",
    "gsv-v2final-pretrained\s2G2333k.pth",
    "s1v3.ckpt",
    "v2Pro\s2Gv2Pro.pth",
    "sv\pretrained_eres2netv2w24s4ep4.ckpt"
)

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    throw "git.exe를 찾지 못했습니다."
}

if (-not (Test-Path -LiteralPath $EngineRoot)) {
    New-Item -ItemType Directory -Path $VendorRoot -Force | Out-Null
    git clone --depth 1 https://github.com/RVC-Boss/GPT-SoVITS.git $EngineRoot
}

$MissingPretrainedModels = @($RequiredPretrainedModels | Where-Object {
    $ModelPath = Join-Path $PretrainedRoot $_
    -not (Test-Path -LiteralPath $ModelPath) -or (Get-Item -LiteralPath $ModelPath).Length -eq 0
})
if ($MissingPretrainedModels.Count -gt 0) {
    Write-Output "공식 사전학습 모델을 다운로드합니다(약 4.6GB)..."
    Invoke-WebRequest `
        -Uri "https://huggingface.co/XXXXRT/GPT-SoVITS-Pretrained/resolve/main/pretrained_models.zip" `
        -OutFile $PretrainedArchive
    Expand-Archive -LiteralPath $PretrainedArchive -DestinationPath (Join-Path $EngineRoot "GPT_SoVITS") -Force
    Remove-Item -LiteralPath $PretrainedArchive -Force
}

$MissingPretrainedModels = @($RequiredPretrainedModels | Where-Object {
    $ModelPath = Join-Path $PretrainedRoot $_
    -not (Test-Path -LiteralPath $ModelPath) -or (Get-Item -LiteralPath $ModelPath).Length -eq 0
})
if ($MissingPretrainedModels.Count -gt 0) {
    throw "GPT-SoVITS 필수 모델을 찾지 못했습니다: $($MissingPretrainedModels -join ', ')"
}

if (-not (Test-Path -LiteralPath $G2PwRoot)) {
    Write-Output "공식 G2PW 보조 모델을 다운로드합니다..."
    Invoke-WebRequest `
        -Uri "https://huggingface.co/XXXXRT/GPT-SoVITS-Pretrained/resolve/main/G2PWModel.zip" `
        -OutFile $G2PwArchive
    Expand-Archive -LiteralPath $G2PwArchive -DestinationPath (Join-Path $EngineRoot "GPT_SoVITS\text") -Force
    Remove-Item -LiteralPath $G2PwArchive -Force
}

Write-Output "GPT-SoVITS 소스가 준비되었습니다: $EngineRoot"
Write-Output "한국어 Windows 의존성 설치: scripts/install-gpt-sovits-korean.ps1"
