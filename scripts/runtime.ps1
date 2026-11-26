param(
    [ValidateSet('start','stop','status','market')][string]$Action = 'status',
    [ValidateRange(60,259200)][int]$Seconds = 43200
)
$ErrorActionPreference = 'Stop'
$run = $PSScriptRoot
$python = Join-Path $run '.venv\Scripts\python.exe'
$data = Join-Path $run 'data\secure-bot'
$record = Join-Path $data 'runtime-process.json'
$env:HUNTER_HOME = $run

function Owned-Process($state) {
    if (-not $state) { return $null }
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$state.process_id)"
    if (-not $process) { return $null }
    if ($process.ExecutablePath -ne $python -or
        $process.CommandLine -notlike '*-m craft_hunter.bot_setup serve-control*' -or
        $process.CreationDate.ToUniversalTime().Ticks -ne ([datetime]$state.created_at).ToUniversalTime().Ticks) {
        throw 'Process identity changed; refusing to operate on this PID'
    }
    return $process
}

function Stop-VerifiedProcess($snapshot) {
    $current = Get-CimInstance Win32_Process -Filter "ProcessId=$($snapshot.ProcessId)"
    if (-not $current) { return }
    if ($current.CreationDate -ne $snapshot.CreationDate -or
        $current.ExecutablePath -ne $snapshot.ExecutablePath -or
        $current.CommandLine -ne $snapshot.CommandLine) {
        throw 'Process identity changed before stop'
    }
    try { Stop-Process -Id $current.ProcessId -ErrorAction Stop }
    catch {
        $remaining = Get-CimInstance Win32_Process -Filter "ProcessId=$($current.ProcessId)"
        if ($remaining -and $remaining.CreationDate -eq $current.CreationDate) { throw }
    }
}

$state = if (Test-Path -LiteralPath $record) {
    Get-Content -LiteralPath $record -Raw | ConvertFrom-Json
} else { $null }
$owned = Owned-Process $state
switch ($Action) {
    'start' {
        if ($owned) { Write-Output 'Craft Hunter command listener already running'; break }
        $process = Start-Process -FilePath $python -ArgumentList @('-m','craft_hunter.bot_setup','serve-control','--seconds',[string]$Seconds) -WorkingDirectory $run -WindowStyle Hidden -RedirectStandardOutput (Join-Path $data 'runtime.out.log') -RedirectStandardError (Join-Path $data 'runtime.err.log') -PassThru
        $info = Get-CimInstance Win32_Process -Filter "ProcessId=$($process.Id)"
        if (-not $info) { throw 'Command listener failed to start' }
        @{process_id=$process.Id;created_at=$info.CreationDate.ToUniversalTime().ToString('o');started_at=[DateTime]::UtcNow.ToString('o');duration_seconds=$Seconds} | ConvertTo-Json | Set-Content -LiteralPath $record -Encoding utf8
        Write-Output "Craft Hunter command listener started for $Seconds seconds; status is checked separately."
    }
    'stop' {
        if (-not $owned) { Write-Output 'Craft Hunter command listener is stopped'; break }
        $children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$($owned.ProcessId)")
        $pythonHome = Get-Content (Join-Path $run '.venv\pyvenv.cfg') | Where-Object { $_ -like 'home = *' } | ForEach-Object { $_.Substring(7).Trim() }
        $basePython = Join-Path $pythonHome 'python.exe'
        $consoleHost = Join-Path $env:SystemRoot 'System32\conhost.exe'
        foreach ($child in $children) {
            if ($child.ExecutablePath -eq $consoleHost) { continue }
            if ($child.ExecutablePath -notin @($python,$basePython) -or $child.CommandLine -notlike '*craft_hunter.bot_setup*') { throw 'Unexpected child process; no stop performed' }
        }
        foreach ($child in $children) {
            if ($child.ExecutablePath -ne $consoleHost) { Stop-VerifiedProcess $child }
        }
        if ($currentOwner = Owned-Process $state) { Stop-VerifiedProcess $currentOwner }
        Write-Output 'Only the verified Craft Hunter command listener was stopped.'
    }
    'status' {
        Write-Output $(if ($owned) { 'Command listener process: running' } else { 'Command listener process: stopped' })
        Push-Location $run
        try { & $python -m craft_hunter.runtime_status } finally { Pop-Location }
    }
    'market' {
        Push-Location $run
        try {
            & $python -m craft_hunter.flipping_scan
            if ($LASTEXITCODE -ne 0) { throw 'Read-only market diagnostic failed; see local sanitized result' }
        } finally { Pop-Location }
    }
}
