param(
    [string]$EnvironmentName = "dtts-chatterbox",
    [string]$StatePath = ""
)

$ErrorActionPreference = "Stop"

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Conda = Join-Path $env:USERPROFILE "miniforge3\Scripts\conda.exe"
$ChatterboxRoot = Join-Path $ProjectRoot "vendor\Chatterbox"
$ChatterboxRepository = "https://github.com/resemble-ai/chatterbox.git"
$ChatterboxRevision = "5de7a54aa4e5e2baadb0182dde554908b48b85c2"
$ModelCache = Join-Path $ProjectRoot "storage\models\chatterbox\huggingface"
$ModelMarker = Join-Path $ProjectRoot "storage\models\chatterbox\model.download.complete.json"
$InstallMarker = Join-Path $ProjectRoot "storage\models\chatterbox\install.complete.json"
$Downloader = Join-Path $ProjectRoot "services\ai\scripts\download_chatterbox_v3.py"
if ([string]::IsNullOrWhiteSpace($StatePath)) {
    $StatePath = Join-Path $ProjectRoot "storage\run\chatterbox-install.json"
}
$StatePath = [System.IO.Path]::GetFullPath($StatePath)
$CurrentProgress = 0
$CurrentStageLabel = "설치를 준비하고 있습니다"

function Write-InstallState {
    param(
        [string]$Status,
        [int]$Progress,
        [string]$StageLabel,
        [AllowNull()][string]$ErrorMessage = $null
    )
    $script:CurrentProgress = $Progress
    $script:CurrentStageLabel = $StageLabel
    $stateDirectory = Split-Path -Parent $StatePath
    New-Item -ItemType Directory -Force -Path $stateDirectory | Out-Null
    $state = [ordered]@{
        status = $Status
        progress = $Progress
        stage_label = $StageLabel
        error = $ErrorMessage
        pid = $PID
        updated_at = [DateTimeOffset]::Now.ToString("o")
    }
    $temporary = "$StatePath.$PID.tmp"
    [System.IO.File]::WriteAllText(
        $temporary,
        ($state | ConvertTo-Json -Depth 3),
        [System.Text.UTF8Encoding]::new($false)
    )
    if (Test-Path -LiteralPath $StatePath) {
        [System.IO.File]::Replace($temporary, $StatePath, $null)
    }
    else {
        [System.IO.File]::Move($temporary, $StatePath)
    }
}

function Write-InstallMarker {
    $markerDirectory = Split-Path -Parent $InstallMarker
    New-Item -ItemType Directory -Force -Path $markerDirectory | Out-Null
    $temporary = "$InstallMarker.$PID.tmp"
    $marker = [ordered]@{
        engine = "chatterbox-multilingual-v3"
        environment = $EnvironmentName
        chatterbox_revision = $ChatterboxRevision
        perth_revision = "ce86c49d029f42272c1902eccb675556b9ed2330"
        completed_at = [DateTimeOffset]::Now.ToString("o")
    }
    [System.IO.File]::WriteAllText(
        $temporary,
        ($marker | ConvertTo-Json -Depth 3),
        [System.Text.UTF8Encoding]::new($false)
    )
    if (Test-Path -LiteralPath $InstallMarker) {
        [System.IO.File]::Replace($temporary, $InstallMarker, $null)
    }
    else {
        [System.IO.File]::Move($temporary, $InstallMarker)
    }
}

function Ensure-ChatterboxSource {
    $projectFile = Join-Path $ChatterboxRoot "pyproject.toml"
    if (Test-Path -LiteralPath $projectFile -PathType Leaf) {
        return
    }
    if (Test-Path -LiteralPath $ChatterboxRoot) {
        throw "vendor\Chatterbox 폴더가 이미 있지만 공식 소스가 완전하지 않습니다. 기존 파일을 보호하기 위해 자동으로 삭제하거나 덮어쓰지 않았습니다: $ChatterboxRoot"
    }
    $gitCommand = Get-Command git -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if (-not $gitCommand) {
        throw "Chatterbox 공식 소스가 없고 Git 실행 파일도 찾지 못했습니다. Git for Windows를 설치한 뒤 다시 시도해 주세요."
    }

    Write-InstallState -Status "installing" -Progress 5 -StageLabel "Chatterbox 공식 소스를 준비하고 있습니다"
    $vendorDirectory = Split-Path -Parent $ChatterboxRoot
    New-Item -ItemType Directory -Force -Path $vendorDirectory | Out-Null
    & $gitCommand.Source clone --no-checkout $ChatterboxRepository $ChatterboxRoot
    if ($LASTEXITCODE -ne 0) {
        throw "Chatterbox 공식 저장소 clone에 실패했습니다. 네트워크와 Git 설정을 확인해 주세요. 자동 생성된 폴더는 삭제하지 않았습니다: $ChatterboxRoot"
    }
    & $gitCommand.Source -C $ChatterboxRoot checkout --detach $ChatterboxRevision
    if ($LASTEXITCODE -ne 0) {
        throw "Chatterbox 호환 commit checkout에 실패했습니다. 기존 clone 폴더는 삭제하거나 덮어쓰지 않았습니다: $ChatterboxRoot"
    }
    $checkedOutRevision = (& $gitCommand.Source -C $ChatterboxRoot rev-parse HEAD).Trim()
    if ($LASTEXITCODE -ne 0 -or $checkedOutRevision -ne $ChatterboxRevision) {
        throw "Chatterbox 소스 commit 검증에 실패했습니다. 기대값: $ChatterboxRevision, 실제값: $checkedOutRevision"
    }
    if (-not (Test-Path -LiteralPath $projectFile -PathType Leaf)) {
        throw "clone한 Chatterbox 소스에 pyproject.toml이 없습니다. 폴더를 자동 변경하지 않았습니다: $ChatterboxRoot"
    }
}

try {
    Write-InstallState -Status "installing" -Progress 2 -StageLabel "설치 조건을 확인하고 있습니다"
    if (-not (Test-Path -LiteralPath $Conda -PathType Leaf)) {
        throw "Miniforge Conda를 찾지 못했습니다: $Conda"
    }
    Ensure-ChatterboxSource

    $environmentExists = & $Conda env list --json |
        ConvertFrom-Json |
        Select-Object -ExpandProperty envs |
        Where-Object { (Split-Path $_ -Leaf) -eq $EnvironmentName }
    if (-not $environmentExists) {
        Write-InstallState -Status "installing" -Progress 8 -StageLabel "독립 Python 환경을 만들고 있습니다"
        & $Conda create -n $EnvironmentName python=3.11 pip -y
        if ($LASTEXITCODE -ne 0) { throw "Chatterbox Conda 환경 생성에 실패했습니다." }
    }

    $ChatterboxPython = Join-Path $env:USERPROFILE "miniforge3\envs\$EnvironmentName\python.exe"
    if (-not (Test-Path -LiteralPath $ChatterboxPython -PathType Leaf)) {
        throw "Chatterbox Python 실행 파일을 찾지 못했습니다: $ChatterboxPython"
    }

    Write-InstallState -Status "installing" -Progress 15 -StageLabel "CUDA 실행 환경을 설치하고 있습니다"
    & $ChatterboxPython -m pip install --disable-pip-version-check `
        --index-url https://download.pytorch.org/whl/cu124 `
        torch==2.6.0 torchaudio==2.6.0
    if ($LASTEXITCODE -ne 0) { throw "Chatterbox CUDA PyTorch 설치에 실패했습니다." }

    Write-InstallState -Status "installing" -Progress 38 -StageLabel "한국어 V3 최소 의존성을 설치하고 있습니다"
    & $ChatterboxPython -m pip install --disable-pip-version-check `
        "numpy>=1.24,<2" librosa==0.11.0 transformers==5.2.0 diffusers==0.29.0 `
        conformer==0.3.2 safetensors==0.5.3 omegaconf einops onnx tqdm `
        huggingface-hub scipy soundfile PyYAML
    if ($LASTEXITCODE -ne 0) { throw "Chatterbox 최소 런타임 의존성 설치에 실패했습니다." }
    & $ChatterboxPython -m pip install --disable-pip-version-check --no-deps s3tokenizer==0.3.0
    if ($LASTEXITCODE -ne 0) { throw "S3Tokenizer 설치에 실패했습니다." }
    & $ChatterboxPython -m pip install --disable-pip-version-check --no-deps `
        "resemble-perth @ git+https://github.com/resemble-ai/Perth.git@ce86c49d029f42272c1902eccb675556b9ed2330"
    if ($LASTEXITCODE -ne 0) { throw "Perth 워터마커 설치에 실패했습니다." }

    Write-InstallState -Status "installing" -Progress 55 -StageLabel "Chatterbox 공식 패키지를 설치하고 있습니다"
    & $ChatterboxPython -m pip install --disable-pip-version-check --no-deps --editable $ChatterboxRoot
    if ($LASTEXITCODE -ne 0) { throw "Chatterbox 패키지 설치에 실패했습니다." }

    Write-InstallState -Status "installing" -Progress 65 -StageLabel "V3 모델 6개를 다운로드하고 있습니다"
    & $ChatterboxPython $Downloader --cache-dir $ModelCache --marker $ModelMarker
    if ($LASTEXITCODE -ne 0) { throw "Chatterbox Multilingual V3 모델 다운로드에 실패했습니다." }

    Write-InstallState -Status "installing" -Progress 96 -StageLabel "설치 결과를 확인하고 있습니다"
    $env:HF_HOME = $ModelCache
    & $ChatterboxPython -c "import torch; from chatterbox.mtl_tts import ChatterboxMultilingualTTS; assert torch.cuda.is_available(); print('chatterbox-v3-ready')"
    if ($LASTEXITCODE -ne 0) { throw "Chatterbox import 및 CUDA 검사에 실패했습니다." }

    Write-InstallMarker
    Write-InstallState -Status "installed" -Progress 100 -StageLabel "설치 완료"
    Write-Host "[ready] Chatterbox Multilingual V3 선택 설치 완료" -ForegroundColor Green
}
catch {
    $message = $_.Exception.Message
    Write-InstallState -Status "failed" -Progress $CurrentProgress -StageLabel $CurrentStageLabel -ErrorMessage $message
    Write-Error $message
    exit 1
}
