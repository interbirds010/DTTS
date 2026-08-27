param(
    [string]$DatasetRoot = "C:\Users\user\Documents\DTTS\133.감성 및 발화 스타일 동시 고려 음성합성 데이터\01-1.정식개방데이터\Training"
)

$ErrorActionPreference = "Stop"

$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$labelRoot = Join-Path $DatasetRoot "02.라벨링데이터"
$sourceRoot = Join-Path $DatasetRoot "01.원천데이터"
$voicesRoot = Join-Path $projectRoot "services\ai\prompts\voices"

$voiceDefinitions = @(
    [ordered]@{
        Id = "minjun"
        DisplayName = "민준"
        Description = "AI Hub 기반의 자연스러운 20대 남성 대화 음성"
        Gender = "male"
        Tags = @("대화형", "한국어", "남성", "20대")
        LabelZip = "TL_대화체_001.zip"
        SourceZip = "TS_대화체_001.zip"
        PreferredPrompts = [ordered]@{
            angry = @(
                "D-A2-C-001-0518.wav",
                "D-A2-C-001-0122.wav",
                "D-A2-C-001-0489.wav"
            )
        }
    }
    [ordered]@{
        Id = "seoa"
        DisplayName = "서아"
        Description = "AI Hub 기반의 자연스러운 20대 여성 대화 음성"
        Gender = "female"
        Tags = @("대화형", "한국어", "여성", "20대")
        LabelZip = "TL_대화체_007.zip"
        SourceZip = "TS_대화체_007.zip"
        PreferredPrompts = [ordered]@{
            happy = @(
                "D-H3-A-007-0603.wav",
                "D-H3-A-007-0576.wav",
                "D-H3-A-007-0542.wav"
            )
            sad = @(
                "D-S3-A-007-0253.wav",
                "D-S3-A-007-0661.wav",
                "D-S3-A-007-0765.wav"
            )
            angry = @(
                "D-A3-A-007-0193.wav",
                "D-A3-A-007-0466.wav",
                "D-A3-A-007-0148.wav"
            )
        }
    }
    [ordered]@{
        Id = "yuna"
        DisplayName = "유나"
        Description = "AI Hub 기반의 차분한 20대 여성 독백 음성"
        Gender = "female"
        Tags = @("내레이션", "한국어", "여성", "20대")
        LabelZip = "TL_독백체_008.zip"
        SourceZip = "TS_독백체_008.zip"
        PreferredPrompts = [ordered]@{
            happy = @(
                "M-H3-F-008-0341.wav",
                "M-H3-F-008-0593.wav",
                "M-H3-F-008-0435.wav"
            )
            sad = @(
                "M-S3-F-008-0519.wav",
                "M-S3-F-008-0224.wav",
                "M-S3-F-008-0665.wav"
            )
        }
    }
    [ordered]@{
        Id = "haram"
        DisplayName = "하람"
        Description = "AI Hub 기반의 성인 성우가 연기한 남아 캐릭터 음성"
        Gender = "character"
        Tags = @("캐릭터", "남아", "한국어", "애니체")
        LabelZip = "TL_애니체_009.zip"
        SourceZip = "TS_애니체_009.zip"
        PreferredPrompts = [ordered]@{
            happy = @(
                "A-H2-A-009-0233.wav",
                "A-H2-A-009-0186.wav",
                "A-H2-A-009-0148.wav"
            )
        }
    }
    [ordered]@{
        Id = "jihoon"
        DisplayName = "지훈"
        Description = "AI Hub 기반의 부드러운 30대 남성 친절 음성"
        Gender = "male"
        Tags = @("친절형", "한국어", "남성", "30대")
        LabelZip = "TL_친절체_011.zip"
        SourceZip = "TS_친절체_011.zip"
        # 친절체 데이터의 감정 라벨만 따라가면 대사 내용이 감정과 반대로
        # 들릴 수 있어, 제로샷 프롬프트에는 의미도 일치하는 샘플을 우선합니다.
        PreferredPrompts = [ordered]@{
            happy = @(
                "K-H2-C-011-0375.wav",
                "K-H2-C-011-0263.wav",
                "K-H2-C-011-0205.wav"
            )
            angry = @(
                "K-A3-C-011-0464.wav",
                "K-A3-C-011-0421.wav",
                "K-A3-C-011-0227.wav"
            )
            sad = @(
                "K-S3-C-011-0125.wav",
                "K-S3-C-011-0209.wav",
                "K-S3-C-011-0264.wav"
            )
        }
    }
)

$emotionMap = [ordered]@{
    normal = "무감정"
    happy = "기쁨"
    sad = "슬픔"
    angry = "분노"
}

function Read-LabelRows {
    param([Parameter(Mandatory = $true)][string]$ZipPath)

    $archive = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
    try {
        $rows = [System.Collections.Generic.List[object]]::new()
        foreach ($entry in $archive.Entries) {
            if (-not $entry.Name.EndsWith(".json", [StringComparison]::OrdinalIgnoreCase)) {
                continue
            }

            $reader = [System.IO.StreamReader]::new($entry.Open(), [Text.Encoding]::UTF8)
            try {
                $items = @($reader.ReadToEnd() | ConvertFrom-Json)
            }
            finally {
                $reader.Dispose()
            }

            foreach ($item in $items) {
                foreach ($sentence in @($item.sentences)) {
                    $votes = @($sentence.votes)
                    $score = if ($votes.Count -gt 0) {
                        [double](($votes | Measure-Object likert_scale -Average).Average)
                    }
                    else {
                        0.0
                    }

                    $rows.Add([pscustomobject]@{
                        SessionId = [string]$item.id
                        Emotion = [string]$sentence.style.emotion
                        Duration = [double]$sentence.voice_piece.duration
                        Score = $score
                        Wav = [string]$sentence.voice_piece.filename
                        Text = ([string]$sentence.voice_piece.tr).Trim()
                    })
                }
            }
        }
        return $rows
    }
    finally {
        $archive.Dispose()
    }
}

function Select-PromptRows {
    param(
        [Parameter(Mandatory = $true)][object[]]$Rows,
        [Parameter(Mandatory = $true)][string]$Emotion,
        [string[]]$PreferredWavs = @()
    )

    if ($PreferredWavs.Count -gt 0) {
        $preferred = @(
            foreach ($wav in $PreferredWavs) {
                $row = $Rows | Where-Object { $_.Emotion -eq $Emotion -and $_.Wav -eq $wav } | Select-Object -First 1
                if (-not $row) {
                    throw "Preferred prompt '$wav' was not found for emotion '$Emotion'."
                }
                $row
            }
        )
        if ($preferred.Count -ge 3) {
            return $preferred[0..2]
        }
    }

    $candidates = @(
        $Rows |
            Where-Object {
                $_.Emotion -eq $Emotion -and
                $_.Duration -ge 3.2 -and
                $_.Duration -le 6.8 -and
                $_.Score -ge 4.5 -and
                $_.Text.Length -ge 12 -and
                $_.Text.Length -le 70 -and
                $_.Text -notmatch '[A-Za-z0-9]'
            } |
            Sort-Object -Property @(
                @{ Expression = "Score"; Descending = $true },
                @{ Expression = { [Math]::Abs($_.Duration - 4.6) }; Descending = $false },
                @{ Expression = { [Math]::Abs($_.Text.Length - 32) }; Descending = $false }
            )
    )

    if ($candidates.Count -lt 3) {
        throw "Not enough clean prompt candidates for emotion '$Emotion'."
    }

    $selected = [System.Collections.Generic.List[object]]::new()
    $usedSessions = [System.Collections.Generic.HashSet[string]]::new()
    foreach ($candidate in $candidates) {
        if ($usedSessions.Add($candidate.SessionId)) {
            $selected.Add($candidate)
        }
        if ($selected.Count -eq 3) {
            break
        }
    }

    if ($selected.Count -lt 3) {
        foreach ($candidate in $candidates) {
            if ($selected.Wav -notcontains $candidate.Wav) {
                $selected.Add($candidate)
            }
            if ($selected.Count -eq 3) {
                break
            }
        }
    }

    return $selected
}

function Copy-ZipEntry {
    param(
        [Parameter(Mandatory = $true)]$Entry,
        [Parameter(Mandatory = $true)][string]$Destination
    )

    $inputStream = $Entry.Open()
    $outputStream = [System.IO.File]::Create($Destination)
    try {
        $inputStream.CopyTo($outputStream)
    }
    finally {
        $outputStream.Dispose()
        $inputStream.Dispose()
    }
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
New-Item -ItemType Directory -Force -Path $voicesRoot | Out-Null

foreach ($voice in $voiceDefinitions) {
    $labelPath = Join-Path $labelRoot $voice.LabelZip
    $sourcePath = Join-Path $sourceRoot $voice.SourceZip
    if (-not (Test-Path -LiteralPath $labelPath)) {
        throw "Missing label archive: $labelPath"
    }
    if (-not (Test-Path -LiteralPath $sourcePath)) {
        throw "Missing source archive: $sourcePath"
    }

    $rows = @(Read-LabelRows -ZipPath $labelPath)
    $sourceArchive = [System.IO.Compression.ZipFile]::OpenRead($sourcePath)
    try {
        $sourceEntries = @{}
        foreach ($entry in $sourceArchive.Entries) {
            if ($entry.Name) {
                $sourceEntries[$entry.Name] = $entry
            }
        }

        $voiceDir = Join-Path $voicesRoot $voice.Id
        New-Item -ItemType Directory -Force -Path $voiceDir | Out-Null

        foreach ($emotionEntry in $emotionMap.GetEnumerator()) {
            $emotionId = $emotionEntry.Key
            $datasetEmotion = $emotionEntry.Value
            $preferredWavs = @()
            if ($voice.Contains("PreferredPrompts") -and $voice.PreferredPrompts.Contains($emotionId)) {
                $preferredWavs = @($voice.PreferredPrompts[$emotionId])
            }
            $selected = @(
                Select-PromptRows -Rows $rows -Emotion $datasetEmotion -PreferredWavs $preferredWavs
            )
            $emotionDir = Join-Path $voiceDir $emotionId
            New-Item -ItemType Directory -Force -Path $emotionDir | Out-Null

            $outputNames = @("reference.wav", "auxiliary-1.wav", "auxiliary-2.wav")
            for ($index = 0; $index -lt $selected.Count; $index++) {
                $row = $selected[$index]
                if (-not $sourceEntries.ContainsKey($row.Wav)) {
                    throw "Source WAV '$($row.Wav)' was not found in $($voice.SourceZip)."
                }
                Copy-ZipEntry -Entry $sourceEntries[$row.Wav] -Destination (Join-Path $emotionDir $outputNames[$index])
            }

            $promptConfig = [ordered]@{
                prompt_text = $selected[0].Text
                prompt_lang = "ko"
                reference_file = "reference.wav"
                auxiliary_files = @("auxiliary-1.wav", "auxiliary-2.wav")
                source_ids = @($selected | ForEach-Object Wav)
            }
            $promptConfig | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $emotionDir "prompt.json") -Encoding utf8

            Write-Host "$($voice.DisplayName) / $emotionId : $($selected[0].Text)"
        }

        $voiceConfig = [ordered]@{
            display_name = $voice.DisplayName
            description = $voice.Description
            language = "ko"
            gender = $voice.Gender
            tags = $voice.Tags
        }
        $voiceConfig | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $voiceDir "voice.json") -Encoding utf8
    }
    finally {
        $sourceArchive.Dispose()
    }
}

Write-Host "Imported $($voiceDefinitions.Count) AI Hub voice profiles into $voicesRoot"
