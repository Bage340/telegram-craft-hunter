param([switch]$Start)
$ErrorActionPreference = 'Stop'
$work = Split-Path $PSScriptRoot -Parent
if ((Split-Path $work -Leaf) -ne '1_working') { throw 'Use the desktop 1_working checkout' }
$layout = Split-Path $work -Parent
$source = Join-Path $layout '2_github'
$run = Join-Path $layout '3_run'
$python = Join-Path $run '.venv\Scripts\python.exe'
$build = Join-Path $work 'data\build'
$previousPythonPath = [Environment]::GetEnvironmentVariable('PYTHONPATH', 'Process')
try {
    [Environment]::SetEnvironmentVariable('PYTHONPATH', $null, 'Process')
    & (Join-Path $PSScriptRoot 'publish_source.ps1')
    $manifest = Get-Content (Join-Path $source 'SOURCE_MANIFEST.json') -Raw | ConvertFrom-Json
    foreach ($entry in $manifest.sha256.PSObject.Properties) {
        $file = Join-Path $source $entry.Name
        if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.Value) { throw 'Export hash mismatch' }
        if ((Get-FileHash -LiteralPath (Join-Path $work $entry.Name) -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.Value) { throw 'Development source changed after export' }
    }
    & "$work\.venv\Scripts\python.exe" -m pip wheel --no-deps --wheel-dir $build $work
    if ($LASTEXITCODE -ne 0) { throw 'Wheel build failed; running bot was not stopped' }
    $wheel = Get-ChildItem -LiteralPath $build -Filter 'telegram_craft_hunter-*.whl' | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
    if (-not $wheel) { throw 'No built wheel found' }
    foreach ($old in @(Get-ChildItem -LiteralPath $run -Filter 'telegram_craft_hunter-*.whl')) {
        $hash = (Get-FileHash -LiteralPath $old.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        $archive = Join-Path $run ('data\release-backups\' + $hash)
        New-Item -ItemType Directory -Path $archive -Force | Out-Null
        Copy-Item -LiteralPath $old.FullName -Destination (Join-Path $archive $old.Name)
    }
    if (Test-Path -LiteralPath (Join-Path $run 'manage.ps1')) { & "$run\manage.ps1" -Action stop }
    if (-not (Test-Path -LiteralPath $python)) {
        & "$work\.venv\Scripts\python.exe" -m venv "$run\.venv"
        if ($LASTEXITCODE -ne 0) { throw 'Runtime environment creation failed' }
    }
    & $python -m pip install -r (Join-Path $source 'requirements-runtime.lock')
    if ($LASTEXITCODE -ne 0) { throw 'Runtime dependencies failed; data was preserved' }
    & $python -m pip install --no-deps --force-reinstall $wheel.FullName
    if ($LASTEXITCODE -ne 0) { throw 'Runtime installation failed; data was preserved; reinstall the previous saved wheel' }
    $verify = 'import sys; from importlib.metadata import distributions; from pathlib import Path; expected=sys.argv[1].split("-")[1]; matches=[d.version for d in distributions() if d.metadata["Name"]=="telegram-craft-hunter"]; assert matches==[expected], matches; import craft_hunter; assert Path(craft_hunter.__file__).is_relative_to(Path(sys.prefix))'
    $verify | & $python -I - $wheel.Name
    if ($LASTEXITCODE -ne 0) { throw 'Installed wheel or package path does not match; do not start' }
    Copy-Item -LiteralPath $wheel.FullName -Destination (Join-Path $run $wheel.Name)
    Copy-Item -LiteralPath (Join-Path $source 'scripts\runtime.ps1') -Destination "$run\manage.ps1"
    Copy-Item -LiteralPath (Join-Path $source 'docs\DESKTOP_WORKFLOW.md') -Destination "$run\README.md"
    @{installed_at=[DateTime]::UtcNow.ToString('o');wheel=$wheel.Name;wheel_sha256=(Get-FileHash -LiteralPath $wheel.FullName -Algorithm SHA256).Hash.ToLowerInvariant();source_manifest_sha256=(Get-FileHash -LiteralPath (Join-Path $source 'SOURCE_MANIFEST.json') -Algorithm SHA256).Hash.ToLowerInvariant()} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $run 'runtime-release.json') -Encoding utf8
    foreach ($item in @{START='start';STATUS='status';STOP='stop';TEST_MARKET='market'}.GetEnumerator()) {
        $content = '@echo off' + "`r`n" + 'chcp 65001 >nul' + "`r`n" + 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0manage.ps1" -Action ' + $item.Value + "`r`npause`r`n"
        [IO.File]::WriteAllText((Join-Path $run ($item.Key + '.cmd')), $content, [Text.Encoding]::ASCII)
    }
    & $python -m pip check
    if ($LASTEXITCODE -ne 0) { throw 'Runtime dependency check failed; do not start' }
    if ($Start) { & "$run\manage.ps1" -Action start }
    & "$run\manage.ps1" -Action status
} finally {
    [Environment]::SetEnvironmentVariable('PYTHONPATH', $previousPythonPath, 'Process')
}
