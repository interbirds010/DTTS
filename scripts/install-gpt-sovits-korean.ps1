$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$EngineRoot = Join-Path $ProjectRoot "vendor\GPT-SoVITS"
$CondaExe = Join-Path $env:USERPROFILE "miniforge3\Scripts\conda.exe"
$EnvironmentName = "dtts-gpt-sovits"
$EnginePython = Join-Path $env:USERPROFILE "miniforge3\envs\$EnvironmentName\python.exe"
$VsDevCmd = "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\Common7\Tools\VsDevCmd.bat"

if (-not (Test-Path -LiteralPath $CondaExe)) {
    throw "Miniforge를 찾지 못했습니다. CondaForge.Miniforge3를 먼저 설치하세요."
}

if (-not (Test-Path -LiteralPath $EngineRoot)) {
    throw "GPT-SoVITS 소스를 찾지 못했습니다. scripts/setup-gpt-sovits.ps1을 먼저 실행하세요."
}

if (-not (Test-Path -LiteralPath $EnginePython)) {
    & $CondaExe create -y -n $EnvironmentName python=3.10
}

Push-Location $EngineRoot
try {
    & $EnginePython -m pip install torch torchcodec --index-url https://download.pytorch.org/whl/cu126
    if ($LASTEXITCODE -ne 0) { throw "CUDA PyTorch 설치에 실패했습니다." }
    & $EnginePython -m pip install -r extra-req.txt --no-deps
    if ($LASTEXITCODE -ne 0) { throw "GPT-SoVITS extra-req 설치에 실패했습니다." }

    # 아래 패키지는 일본어/중국어 전용이며 Windows에서 MSVC 컴파일을 요구합니다.
    # 현재 서비스는 한국어 전용이므로 제외하고 g2pk2/ko_pron은 그대로 설치합니다.
    $ExcludedPrefixes = @("pyopenjtalk", "jieba_fast", "opencc")
    $Requirements = Get-Content -LiteralPath "requirements.txt" | Where-Object {
        $Line = $_.Trim()
        $IsExcluded = $false
        foreach ($Prefix in $ExcludedPrefixes) {
            if ($Line.StartsWith($Prefix)) {
                $IsExcluded = $true
                break
            }
        }
        $Line -and -not $Line.StartsWith("#") -and -not $IsExcluded
    }
    & $EnginePython -m pip install --quiet @Requirements
    if ($LASTEXITCODE -ne 0) { throw "GPT-SoVITS 한국어 의존성 설치에 실패했습니다." }

    if (-not (Test-Path -LiteralPath $VsDevCmd)) {
        throw "Microsoft Visual Studio 2022 C++ Build Tools를 찾지 못했습니다."
    }
    $NativeInstall = (
        "`"$VsDevCmd`" -arch=x64 && " +
        "`"$EnginePython`" -m pip install pyopenjtalk jieba_fast opencc eunjeon"
    )
    & cmd.exe /d /s /c $NativeInstall
    if ($LASTEXITCODE -ne 0) { throw "GPT-SoVITS Windows 네이티브 의존성 설치에 실패했습니다." }

    # eunjeon 0.4.0은 setuptools가 제공하던 pkg_resources API를 사용합니다.
    & $EnginePython -m pip install --quiet "setuptools<81"
    if ($LASTEXITCODE -ne 0) { throw "eunjeon 호환 setuptools 설치에 실패했습니다." }

    # faster-whisper의 메타데이터는 GPU 배포판과 별개로 onnxruntime 패키지를 요구합니다.
    & $EnginePython -m pip install --quiet "onnxruntime>=1.14,<2"
    if ($LASTEXITCODE -ne 0) { throw "ONNX Runtime 설치에 실패했습니다." }

    # 한국어 문장 안에 섞인 영단어의 품사를 판별할 때 GPT-SoVITS가 사용합니다.
    & $EnginePython -c "import nltk; nltk.download('averaged_perceptron_tagger_eng', quiet=True, raise_on_error=True); nltk.download('cmudict', quiet=True, raise_on_error=True); nltk.data.find('taggers/averaged_perceptron_tagger_eng'); nltk.data.find('corpora/cmudict')"
    if ($LASTEXITCODE -ne 0) { throw "영어 혼합 문장용 NLTK 품사 사전 설치에 실패했습니다." }
}
finally {
    Pop-Location
}
