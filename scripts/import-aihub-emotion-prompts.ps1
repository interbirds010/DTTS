param(
    [Parameter(Mandatory = $true)]
    [string]$ZipPath,
    [string]$VoiceId = "ari",
    [string]$DisplayName = "아리"
)

$ErrorActionPreference = "Stop"

$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$resolvedZip = (Resolve-Path -LiteralPath $ZipPath).Path
$ffmpeg = Get-Command ffmpeg -ErrorAction Stop
$voiceDir = Join-Path $projectRoot "services\ai\prompts\voices\$VoiceId"

# 각 감정에서 3~5초 길이이며 발화문이 명확한 샘플을 사용합니다.
# AI Hub 원본은 16 kHz, 16-bit, mono signed PCM RAW입니다.
$selections = @(
    @{
        Emotion = "normal"
        Folder = "neu_3000_16000Hz"
        References = @(
            @{ Base = "acriil_neu_00000005"; File = "reference.wav" }
            @{ Base = "acriil_neu_00000027"; File = "auxiliary-1.wav" }
            @{ Base = "acriil_neu_00000002"; File = "auxiliary-2.wav" }
        )
    }
    @{
        Emotion = "happy"
        Folder = "hap_3000_16000Hz"
        References = @(
            @{ Base = "acriil_hap_00000011"; File = "reference.wav" }
            @{ Base = "acriil_hap_00000018"; File = "auxiliary-1.wav" }
            @{ Base = "acriil_hap_00000015"; File = "auxiliary-2.wav" }
        )
    }
    @{
        Emotion = "sad"
        Folder = "sad_3000_16000Hz"
        References = @(
            @{ Base = "acriil_sad_00000005"; File = "reference.wav" }
            @{ Base = "acriil_sad_00000027"; File = "auxiliary-1.wav" }
            @{ Base = "acriil_sad_00000032"; File = "auxiliary-2.wav" }
        )
    }
    @{
        Emotion = "angry"
        Folder = "ang_3000_16000Hz"
        References = @(
            @{ Base = "acriil_ang_00000013"; File = "reference.wav" }
            @{ Base = "acriil_ang_00000005"; File = "auxiliary-1.wav" }
            @{ Base = "acriil_ang_00000019"; File = "auxiliary-2.wav" }
        )
    }
)

Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [System.IO.Compression.ZipFile]::OpenRead($resolvedZip)
$temporaryFiles = [System.Collections.Generic.List[string]]::new()

try {
    $entries = @{}
    foreach ($entry in $archive.Entries) {
        $entries[$entry.FullName] = $entry
    }

    foreach ($selection in $selections) {
        $emotionDir = Join-Path $voiceDir $selection.Emotion
        New-Item -ItemType Directory -Force -Path $emotionDir | Out-Null

        $promptText = ""
        $sourceIds = [System.Collections.Generic.List[string]]::new()
        foreach ($reference in $selection.References) {
            $rawName = "$($selection.Folder)/raw/$($reference.Base).raw"
            $textName = "$($selection.Folder)/txt/$($reference.Base).txt"
            if (-not $entries.ContainsKey($rawName) -or -not $entries.ContainsKey($textName)) {
                throw "Required dataset pair is missing: $($reference.Base)"
            }

            $temporaryRaw = [System.IO.Path]::GetTempFileName()
            $temporaryFiles.Add($temporaryRaw)
            $rawInput = $entries[$rawName].Open()
            $rawOutput = [System.IO.File]::Create($temporaryRaw)
            try {
                $rawInput.CopyTo($rawOutput)
            }
            finally {
                $rawOutput.Dispose()
                $rawInput.Dispose()
            }

            $textStream = $entries[$textName].Open()
            $reader = [System.IO.StreamReader]::new(
                $textStream,
                [System.Text.Encoding]::UTF8,
                $true
            )
            try {
                $referenceText = $reader.ReadToEnd().Trim()
            }
            finally {
                $reader.Dispose()
                $textStream.Dispose()
            }

            $wavPath = Join-Path $emotionDir $reference.File
            & $ffmpeg.Source -hide_banner -loglevel error -y `
                -f s16le -ar 16000 -ac 1 -i $temporaryRaw `
                -c:a pcm_s16le -ar 16000 -ac 1 $wavPath
            if ($LASTEXITCODE -ne 0) {
                throw "FFmpeg conversion failed for $($reference.Base)."
            }
            if ($reference.File -eq "reference.wav") {
                $promptText = $referenceText
            }
            $sourceIds.Add($reference.Base)
        }

        $promptConfig = [ordered]@{
            prompt_text = $promptText
            prompt_lang = "ko"
            reference_file = "reference.wav"
            auxiliary_files = @("auxiliary-1.wav", "auxiliary-2.wav")
            source_ids = $sourceIds
        }
        $promptConfig | ConvertTo-Json -Depth 4 | Set-Content `
            -LiteralPath (Join-Path $emotionDir "prompt.json") -Encoding utf8

        Write-Host "Imported $($selection.Emotion): $promptText"
    }

    $voiceConfig = [ordered]@{
        display_name = $DisplayName
        description = "AI Hub 감정 음성합성 데이터셋 기반 한국어 여성 감정 음성"
        language = "ko"
        gender = "female"
        tags = @("감정형", "한국어", "여성")
    }
    $voiceConfig | ConvertTo-Json | Set-Content `
        -LiteralPath (Join-Path $voiceDir "voice.json") -Encoding utf8
}
finally {
    $archive.Dispose()
    foreach ($temporaryFile in $temporaryFiles) {
        if (Test-Path -LiteralPath $temporaryFile) {
            Remove-Item -LiteralPath $temporaryFile -Force
        }
    }
}

Write-Host "Voice profile '$VoiceId' is ready at $voiceDir"
