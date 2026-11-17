param([string]$Message = 'chore: сохранить проверенный этап Craft Hunter')
$ErrorActionPreference = 'Stop'
$repo = 'Bage340/telegram-craft-hunter'
$work = Split-Path $PSScriptRoot -Parent
$target = Join-Path (Split-Path $work -Parent) '2_github'
& gh auth status --hostname github.com
if ($LASTEXITCODE -ne 0) { throw 'GitHub CLI login required: gh auth login --web --git-protocol https' }
$login = & gh api user --jq '.login'
if ($LASTEXITCODE -ne 0 -or $login -ne 'Bage340') { throw 'Expected the approved Bage340 account' }
& "$PSScriptRoot\publish_source.ps1"
if (-not (Test-Path -LiteralPath (Join-Path $target '.git'))) {
    & git -C $target init -b main
    if ($LASTEXITCODE -ne 0) { throw 'Git initialization failed' }
}
& git -C $target config user.name Bage340
& git -C $target config core.autocrlf false
& git -C $target config user.email '132162833+Bage340@users.noreply.github.com'
& git -C $target config --replace-all credential.https://github.com.helper ''
& git -C $target config --add credential.https://github.com.helper '!gh auth git-credential'
$remote = & git -C $target remote get-url origin 2>$null
if ($remote -and $remote -ne "https://github.com/$repo.git") { throw 'Unexpected origin; refusing publication' }
$metadata = & gh repo view $repo --json nameWithOwner,isPrivate,viewerPermission 2>$null
if ($LASTEXITCODE -eq 0) {
    $info = $metadata | ConvertFrom-Json
    if (-not $info.isPrivate -or $info.nameWithOwner -ne $repo -or $info.viewerPermission -notin @('ADMIN','MAINTAIN','WRITE')) { throw 'Repository must already be private and writable; visibility will not be changed' }
} else {
    & gh repo create $repo --private --description 'Craft Hunter: исследование крафтов Telegram, read-only рынок и paper-оценка. Без секретов и финансовых операций.'
    if ($LASTEXITCODE -ne 0) { throw 'Private repository creation failed' }
}
$info = (& gh repo view $repo --json nameWithOwner,isPrivate | ConvertFrom-Json)
if ($LASTEXITCODE -ne 0 -or -not $info.isPrivate -or $info.nameWithOwner -ne $repo) { throw 'Private visibility was not confirmed; no push' }
if (-not $remote) { & git -C $target remote add origin "https://github.com/$repo.git" }
& git -C $target add --all
if ($LASTEXITCODE -ne 0) { throw 'Git staging failed' }
& git -C $target diff --cached --quiet
if ($LASTEXITCODE -eq 1) {
    & git -C $target commit -m $Message
    if ($LASTEXITCODE -ne 0) { throw 'Commit failed' }
} elseif ($LASTEXITCODE -ne 0) { throw 'Git diff failed' }
& git -C $target push -u origin HEAD
if ($LASTEXITCODE -ne 0) { throw 'Push failed; local commits preserved' }
$tasks = @(
    @('Свежий craft: независимый контроль времени и задержек', 'Нужен независимо подтверждённый успешный craft без платной операции нашего аккаунта. Измерить craft/detected/verified/owner/notification timestamps. Не выдавать first_seen за craft_time. Критерии: docs/TASKS.md, пункт 1.'),
    @('Владельцы: отдельная приёмка людей, wallet и hosted', 'Подтвердить публичный owner ID/username и доступность контакта по контекстам. Канал и display name не считать контактируемым человеком. Никакого обхода приватности. Критерии: docs/TASKS.md, пункт 2.'),
    @('Portals: подтвердить исполнимость и полную экономику', 'Live ask/bid/purchase уже читаются; paper pass не дал принятых возможностей. Нужны корректный scope/depth, self-trade, unlock, полный маршрут/fees и реальные сравнимые продажи. До приёмки реальные покупки и офферы запрещены.'),
    @('Визуальные классы: калибровка 100 реальных сочетаний', '100 комбинаций и 84 изображения собраны; палитры предрассчитаны. Все UNKNOWN до проверки независимых High/Medium/Low/Combo labels. Не придумывать денежные премии по цвету или номеру.'),
    @('Источники: официальный MRKT и текущие quotes Tonnel', 'Tonnel public replay принят как исторический источник, не текущий стакан. MRKT unavailable. Проверить бесплатные официальные read-only контракты; не использовать чужие токены или платные индексаторы.'),
    @('Длительная приёмка и измерение покрытия', 'Провести ограниченную реальную серию с CPU/RAM, restart, дедупликацией и классификацией ошибок. Не провоцировать FloodWait. Без независимой совокупности глобальный recall остаётся неизвестным.')
)
$existing = & gh issue list --repo $repo --state all --limit 100 --json title,number,state
if ($LASTEXITCODE -ne 0) { throw 'Could not inspect existing tasks; no duplicate issues created' }
$titles = @($existing | ConvertFrom-Json | ForEach-Object { $_.title })
$bodyFile = Join-Path $work 'data\github-issue-body.md'
foreach ($task in $tasks) {
    if ($task[0] -in $titles) { continue }
    [IO.File]::WriteAllText($bodyFile, ($task[1] + "`n`nСвязь с планом: docs/TASKS.md и docs/STAGE_13_REPORT.md.`n"), [Text.UTF8Encoding]::new($false))
    & gh issue create --repo $repo --title $task[0] --body-file $bodyFile
    if ($LASTEXITCODE -ne 0) { throw 'Task creation failed; completed steps preserved' }
}
& gh repo view $repo --json nameWithOwner,isPrivate,url,defaultBranchRef
& git -C $target log -1 --format='%h %s'
