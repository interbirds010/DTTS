param(
    [ValidateSet("start", "status", "stop", "restart")]
    [string]$Action = "start",
    [ValidateRange(10, 600)]
    [int]$ReadyTimeoutSeconds = 180
)

$ErrorActionPreference = "Stop"

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RuntimeRoot = Join-Path $ProjectRoot "storage\run"
$LogRoot = Join-Path $ProjectRoot "storage\logs"
$StatePath = Join-Path $RuntimeRoot "dtts-processes.json"
$AiPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$EngineRoot = Join-Path $ProjectRoot "vendor\GPT-SoVITS"
$EnginePython = Join-Path $env:USERPROFILE "miniforge3\envs\dtts-gpt-sovits\python.exe"
$InferenceConfig = Join-Path $ProjectRoot "services\ai\config\gpt-sovits-v2pro.yaml"
$ChatterboxUri = "http://127.0.0.1:9881/health"
$WebRoot = Join-Path $ProjectRoot "apps\web"
$WebServerEntry = Join-Path $WebRoot ".output\server\index.mjs"

$Services = @(
    [pscustomobject]@{ Name = "GPT-SoVITS"; Port = 9880; Uri = "http://127.0.0.1:9880/openapi.json" },
    [pscustomobject]@{ Name = "AI API"; Port = 8001; Uri = "http://127.0.0.1:8001/health" },
    [pscustomobject]@{ Name = "Web"; Port = 3000; Uri = "http://127.0.0.1:3000" }
)

function Get-ListenerPid([int]$Port) {
    $connection = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Where-Object { $_.LocalAddress -in @("127.0.0.1", "0.0.0.0", "::") } |
        Select-Object -First 1
    if ($connection) { return [int]$connection.OwningProcess }
    return $null
}

function Test-Http([string]$Uri) {
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri $Uri -TimeoutSec 3
        return $response.StatusCode -ge 200 -and $response.StatusCode -lt 500
    }
    catch {
        return $false
    }
}

function Wait-Http([string]$Name, [string]$Uri, [int]$TimeoutSeconds) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-Http $Uri) {
            Write-Host "[ready] $Name" -ForegroundColor Green
            return $true
        }
        Start-Sleep -Milliseconds 500
    }
    Write-Warning "$Name 준비 시간이 초과되었습니다. storage/logs 로그를 확인하세요."
    return $false
}

function Read-ManagedRecords {
    if (-not (Test-Path -LiteralPath $StatePath)) { return @() }
    try {
        $state = Get-Content -LiteralPath $StatePath -Raw | ConvertFrom-Json
        return @($state.services)
    }
    catch {
        Write-Warning "이전 실행 상태 파일을 읽지 못했습니다: $StatePath"
        return @()
    }
}

function Save-ManagedRecords([array]$Records) {
    New-Item -ItemType Directory -Path $RuntimeRoot -Force | Out-Null
    @{ services = @($Records) } | ConvertTo-Json -Depth 4 |
        Set-Content -LiteralPath $StatePath -Encoding utf8
}

function Start-ManagedProcess {
    param(
        [string]$Name,
        [int]$Port,
        [string]$FilePath,
        [string[]]$ProcessArguments,
        [string]$WorkingDirectory,
        [string]$Marker,
        [hashtable]$Environment = @{}
    )

    $listenerPid = Get-ListenerPid $Port
    if ($listenerPid) {
        Write-Host "[running] $Name (port $Port, PID $listenerPid)" -ForegroundColor Cyan
        $existing = Get-CimInstance Win32_Process -Filter "ProcessId = $listenerPid" -ErrorAction SilentlyContinue
        if ($existing -and [string]$existing.CommandLine -like "*$Marker*") {
            $alreadyRecorded = @($script:ManagedRecords | Where-Object {
                $_.name -eq $Name -and (Get-Process -Id ([int]$_.pid) -ErrorAction SilentlyContinue)
            }).Count -gt 0
            if (-not $alreadyRecorded) {
                $script:ManagedRecords += [pscustomobject]@{
                    name = $Name
                    pid = $listenerPid
                    executable = [IO.Path]::GetFullPath([string]$existing.ExecutablePath)
                    marker = $Marker
                    started_at = if ($existing.CreationDate) { ([datetime]$existing.CreationDate).ToString("o") } else { (Get-Date).ToString("o") }
                }
                Write-Host "[managed] $Name 기존 DTTS 프로세스를 실행 상태에 반영했습니다." -ForegroundColor DarkCyan
            }
        }
        return
    }

    if (-not (Test-Path -LiteralPath $FilePath)) {
        throw "$Name 실행 파일을 찾지 못했습니다: $FilePath"
    }
    New-Item -ItemType Directory -Path $LogRoot -Force | Out-Null
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $slug = $Name.ToLowerInvariant().Replace(" ", "-")
    $stdout = Join-Path $LogRoot "$slug-$stamp.out.log"
    $stderr = Join-Path $LogRoot "$slug-$stamp.err.log"

    $previousEnvironment = @{}
    foreach ($key in $Environment.Keys) {
        $previousEnvironment[$key] = [Environment]::GetEnvironmentVariable($key, "Process")
        [Environment]::SetEnvironmentVariable($key, [string]$Environment[$key], "Process")
    }
    try {
        $process = Start-Process `
            -FilePath $FilePath `
            -ArgumentList $ProcessArguments `
            -WorkingDirectory $WorkingDirectory `
            -RedirectStandardOutput $stdout `
            -RedirectStandardError $stderr `
            -WindowStyle Hidden `
            -PassThru
    }
    finally {
        foreach ($key in $Environment.Keys) {
            [Environment]::SetEnvironmentVariable(
                $key,
                $previousEnvironment[$key],
                "Process"
            )
        }
    }

    $startedProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $($process.Id)" -ErrorAction SilentlyContinue
    $actualExecutable = if ($startedProcess -and $startedProcess.ExecutablePath) {
        [IO.Path]::GetFullPath([string]$startedProcess.ExecutablePath)
    } else {
        (Resolve-Path -LiteralPath $FilePath).Path
    }
    $script:ManagedRecords += [pscustomobject]@{
        name = $Name
        pid = $process.Id
        executable = $actualExecutable
        marker = $Marker
        started_at = (Get-Date).ToString("o")
    }
    Write-Host "[started] $Name (PID $($process.Id))" -ForegroundColor Yellow
}

function Ensure-WebProductionBuild {
    $watchRoots = @("app", "server", "shared", "public") |
        ForEach-Object { Join-Path $WebRoot $_ } |
        Where-Object { Test-Path -LiteralPath $_ }
    $sourceFiles = @(
        foreach ($root in $watchRoots) {
            Get-ChildItem -LiteralPath $root -Recurse -File
        }
        foreach ($name in @("nuxt.config.ts", "package.json", "package-lock.json", "tsconfig.json")) {
            $path = Join-Path $WebRoot $name
            if (Test-Path -LiteralPath $path) { Get-Item -LiteralPath $path }
        }
    )
    $buildRequired = -not (Test-Path -LiteralPath $WebServerEntry)
    if (-not $buildRequired -and $sourceFiles.Count -gt 0) {
        $latestSource = $sourceFiles | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
        $buildOutput = Get-Item -LiteralPath $WebServerEntry
        $buildRequired = $latestSource.LastWriteTimeUtc -gt $buildOutput.LastWriteTimeUtc
    }
    if (-not $buildRequired) {
        Write-Host "[ready] Web production build" -ForegroundColor Green
        return
    }

    $npm = (Get-Command npm.cmd -ErrorAction SilentlyContinue).Source
    if (-not $npm) { throw "npm.cmd를 찾지 못했습니다." }
    Write-Host "[build] Web production" -ForegroundColor Yellow
    Push-Location $WebRoot
    try {
        & $npm run build
        if ($LASTEXITCODE -ne 0) {
            throw "웹 프로덕션 빌드에 실패했습니다."
        }
    }
    finally {
        Pop-Location
    }
}

function Stop-ManagedProcesses {
    $records = Read-ManagedRecords
    if ($records.Count -eq 0) {
        Write-Host "통합 실행기가 시작한 프로세스가 없습니다."
        return
    }

    foreach ($record in $records) {
        $process = Get-CimInstance Win32_Process -Filter "ProcessId = $($record.pid)" -ErrorAction SilentlyContinue
        if (-not $process) {
            Write-Host "[stopped] $($record.name) (이미 종료됨)"
            continue
        }
        $expectedExecutable = [IO.Path]::GetFullPath([string]$record.executable)
        $actualExecutable = if ($process.ExecutablePath) {
            [IO.Path]::GetFullPath([string]$process.ExecutablePath)
        } else { "" }
        $commandMatches = [string]$process.CommandLine -like "*$($record.marker)*"
        if ($actualExecutable -ne $expectedExecutable -or -not $commandMatches) {
            Write-Warning "$($record.name) PID가 기록과 달라 종료하지 않았습니다: $($record.pid)"
            continue
        }
        $children = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
            Where-Object { $_.ParentProcessId -eq [int]$record.pid })
        foreach ($child in $children) {
            $childCommand = [string]$child.CommandLine
            if ($childCommand -like "*$ProjectRoot*" -or $childCommand -like "*$($record.marker)*") {
                Stop-Process -Id ([int]$child.ProcessId) -ErrorAction SilentlyContinue
                Write-Host "[stopped] $($record.name) child (PID $($child.ProcessId))" -ForegroundColor Yellow
            }
        }
        Stop-Process -Id ([int]$record.pid)
        Write-Host "[stopped] $($record.name) (PID $($record.pid))" -ForegroundColor Yellow
    }
    Remove-Item -LiteralPath $StatePath -Force -ErrorAction SilentlyContinue
}

function Show-Status {
    $allReady = $true
    foreach ($service in $Services) {
        $listenerPid = Get-ListenerPid $service.Port
        $httpReady = if ($listenerPid) { Test-Http $service.Uri } else { $false }
        if ($listenerPid -and $httpReady) {
            Write-Host "[ready] $($service.Name) port=$($service.Port) pid=$listenerPid" -ForegroundColor Green
        }
        elseif ($listenerPid) {
            Write-Host "[starting] $($service.Name) port=$($service.Port) pid=$listenerPid" -ForegroundColor Yellow
            $allReady = $false
        }
        elseif ($service.Name -eq "GPT-SoVITS" -and (Test-Http $ChatterboxUri)) {
            Write-Host "[switched] Chatterbox V3가 GPU를 사용 중입니다." -ForegroundColor Cyan
        }
        else {
            Write-Host "[down] $($service.Name) port=$($service.Port)" -ForegroundColor Red
            $allReady = $false
        }
    }

    try {
        $tts = Invoke-RestMethod -Uri "http://127.0.0.1:8001/api/tts/status" -TimeoutSec 3
        if ($tts.ready) {
            Write-Host "[ready] PC 고품질 합성" -ForegroundColor Green
        }
        else {
            Write-Host "[not ready] PC 고품질 합성" -ForegroundColor Red
            $allReady = $false
        }
    }
    catch {
        Write-Host "[not ready] PC 고품질 합성 상태 확인 실패" -ForegroundColor Red
        $allReady = $false
    }
    return $allReady
}

if ($Action -eq "stop" -or $Action -eq "restart") {
    Stop-ManagedProcesses
    if ($Action -eq "stop") { exit 0 }
    Start-Sleep -Milliseconds 500
}

if ($Action -eq "status") {
    if (Show-Status) { exit 0 }
    exit 1
}

New-Item -ItemType Directory -Path $RuntimeRoot -Force | Out-Null
New-Item -ItemType Directory -Path $LogRoot -Force | Out-Null
$script:ManagedRecords = @(Read-ManagedRecords | Where-Object {
    Get-Process -Id ([int]$_.pid) -ErrorAction SilentlyContinue
})

$node = (Get-Command node -ErrorAction SilentlyContinue).Source
if (-not $node) { throw "Node.js를 찾지 못했습니다." }
if (-not (Test-Path -LiteralPath (Join-Path $WebRoot "node_modules"))) {
    throw "웹 의존성이 없습니다. apps/web 폴더에서 npm install을 먼저 실행하세요."
}

if (-not (Get-ListenerPid 3000)) {
    Ensure-WebProductionBuild
}

if (Test-Http $ChatterboxUri) {
    Write-Host "[switch] 통합 시작을 위해 Chatterbox V3를 내리고 GPT-SoVITS를 준비합니다." -ForegroundColor Cyan
    Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:9881/control?command=exit" -TimeoutSec 5 | Out-Null
    $switchDeadline = (Get-Date).AddSeconds(30)
    while ((Get-Date) -lt $switchDeadline -and (Test-Http $ChatterboxUri)) {
        Start-Sleep -Milliseconds 250
    }
    if (Test-Http $ChatterboxUri) {
        throw "Chatterbox V3를 안전하게 종료하지 못해 GPT-SoVITS를 시작하지 않았습니다."
    }
}

Start-ManagedProcess `
    -Name "GPT-SoVITS" `
    -Port 9880 `
    -FilePath $EnginePython `
    -ProcessArguments @("api_v2.py", "-a", "127.0.0.1", "-p", "9880", "-c", $InferenceConfig) `
    -WorkingDirectory $EngineRoot `
    -Marker "api_v2.py" `
    -Environment @{ is_half = "False"; PYTHONUTF8 = "1"; PYTHONIOENCODING = "utf-8" }

Start-ManagedProcess `
    -Name "AI API" `
    -Port 8001 `
    -FilePath $AiPython `
    -ProcessArguments @("-m", "uvicorn", "services.ai.app.main:app", "--host", "127.0.0.1", "--port", "8001") `
    -WorkingDirectory $ProjectRoot `
    -Marker "services.ai.app.main:app"

Start-ManagedProcess `
    -Name "Web" `
    -Port 3000 `
    -FilePath $node `
    -ProcessArguments @($WebServerEntry) `
    -WorkingDirectory $WebRoot `
    -Marker ".output\server\index.mjs" `
    -Environment @{ NITRO_HOST = "127.0.0.1"; PORT = "3000"; NODE_ENV = "production" }

Save-ManagedRecords $script:ManagedRecords

$ready = $true
foreach ($service in $Services) {
    if (-not (Wait-Http $service.Name $service.Uri $ReadyTimeoutSeconds)) { $ready = $false }
}
if (-not (Show-Status)) { $ready = $false }

if ($ready) {
    Write-Host "DTTS가 준비되었습니다: http://127.0.0.1:3000" -ForegroundColor Green
    exit 0
}
Write-Warning "일부 서비스가 준비되지 않았습니다. .\scripts\dtts.ps1 status 또는 storage/logs를 확인하세요."
exit 1
