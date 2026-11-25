param()
$ErrorActionPreference = 'Stop'
$work = Split-Path $PSScriptRoot -Parent
$layout = Split-Path $work -Parent
$target = Join-Path $layout '2_github'
if ((Split-Path $work -Leaf) -ne '1_working') { throw 'Run from desktop 1_working only' }
$previousPythonPath = [Environment]::GetEnvironmentVariable('PYTHONPATH', 'Process')
Push-Location $work
try {
    [Environment]::SetEnvironmentVariable('PYTHONPATH', (Join-Path $work 'src'), 'Process')
    & "$work\.venv\Scripts\python.exe" -m craft_hunter.release_layout --source $work --target $target
    if ($LASTEXITCODE -ne 0) { throw 'Source export failed; do not commit' }
    & git -C $target status --short
} finally {
    [Environment]::SetEnvironmentVariable('PYTHONPATH', $previousPythonPath, 'Process')
    Pop-Location
}
