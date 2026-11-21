# Публичная активность и последовательные опыты —22.11.2026

**Главная цель OPEN:0 подтверждённых свежих неизвестных крафтов.** Новый rolling
код проверен офлайн. Живой rolling-тест пока НЕ выполнен: очередь ждёт текущий
часовой процесс. Смена выборки — гипотеза повышения отдачи, не доказанное ускорение.

## Реальные данные и новый режим

Текущий active-hour-20261122 наблюдает1профиль/3native-positive входа. Промежуточный
срез1759.643s:65RPC/57follow-up pages/0fresh/0errors. Это почти30минут, не завершённый
час. Предыдущий завершённый Tonnel час3600.048s/259RPC/0fresh/0errors описан в
NATIVE_INPUT_REPORT.md. Исходники текущего hour worker не менялись.

scripts/activity_profile_hunt.py переиспользует _source/_select/_watch и ProfileHunt.
Только новые native Message правильного публичного peer, positive int ID,
timezone-aware date в [now-120s,now+5s]. Первая страница<=50, дедупликация IDs,
не более1024. Это activity-driven polling, не push и не доказательство крафта.

Максимум24разных автора за опыт, каждый проверяется один раз;<=2selected профиля
одновременно. Native positive chance/ordinary/unburned/raw-owner match прежние.
Когорта наблюдается<=90s, профиль>=30s после ответа; источник>=60s после предыдущего
source completion. Baseline переиспользуется без нового RPC. Затем проверяются
новые авторы. Default600s, exact120..900s, hard timeout seconds+30,150explicitRPC,
one attempt/shared reader>=2s/FloodWait gate. Из-за окна/страницы/лимитов возможны
пропуски. Отсутствие новых сообщений не доказывает отсутствия крафтов.

Authors_considered отделены от завершённых profile reads; прерывание не завышает
authors_sampled. distinct_baseline_inputs считает уникальные instance IDs только
положительных входов baseline выбранных когорт, а не все увиденные NFT. Передача
между авторами не удваивает счётчик. Первое crafted историческое, чужой baseline
не становится своим ordinary-before. Native direct-проверка переходов прежняя.

Только штатный _rolling даёт deadline/author_cap. Сетевой/внешний TimeoutError
даёт timed_out и блокирует следующий этап. Partial metrics сохраняются. Trade
alerts выключены, FREE не заявлен, listingUNKNOWN, craft_timeNULL.

## Автоматическая очередь

Приватный bounded coordinator на HOME-PC:

1. Ждёт выхода hour PID, проверяя executable/creation timestamp/commandline и
   SHA исходников. До этого нового MTProto-клиента нет.
2. Проверяет настоящий summary правильного источника/старта/status/quick_check
   без ошибок. Несовпадение останавливает очередь.
3. Запускает rolling600s. После нормального окончания без ошибок — отдельный
   Calendar/Bells native-departure600s через существующий TransitionHunt.
   Эти2collection IDs получены из каталога; номера экземпляров не перебираются.
   Уход из resale первой страницы только триггер чтения; burn не успешный craft.
4. Каждый run ограничен и владеет обычными instance locks; предыдущий полностью
   disconnect/return перед следующим. Агрегаты отправляются в собственное «Управление».

Ожидание<=65min, далее два ограниченных опыта. Ошибки до попытки запуска:
stopped_before_launch. После попытки: launch_uncertain, известный PID сохраняется;
нет kill/retry и ложного not_started. Неопределённая доставка не повторяется.

Hidden Windows PowerShell5 отказал на Get-FileHash до клиента. Отдельный hidden
readonly probe воспроизвёл отказ; тот же probe в PowerShell7.5.4 прошёл. Теперь
используется PS7, системные настройки не менялись. Начальный отказ доставлен в
control message21. Исправленная очередь действительно waiting_for_predecessor;
queued не выдаётся за observing. Личные данные/сырые ответы остаются локально.

## Проверки

17новых activity pytest PASS: окна/peer/date/повторы, vault/duration preflight,
один connect/disconnect, cadence, исторический crafted, cross-cohort transfer,
partial seed/watch counters, connect timeout. Независимый review127scoped tests
и adversarial caps приняты. Два Important terminal-state исправлены по RED→GREEN,
повторный статический review GO. Дополнительно4PowerShell fault scenarios с mock
Start-Process/Get-Cim на отдельном временном root: прежние статусы провалили2,
исправленные прошли2. Реальных Telegram/child launches в этих тестах0. Fixtures
оставлены; рабочие данные не тронуты. Aislop0.18.1/scripts81,errors0/security0/
lint0/format0/fixable0. Новый advisory — число параметров _rolling; новый фреймворк
ради него не вводился.773pytest PASS в разработке и чистом source export;
Ruff check/format111files и pip check PASS. GitHub CI проверяется при публикации.
Основная БД199snapshots/quick_check=ok, bot quick_check=ok/3readytopics.52installed
module hashes совпали; runtime wheel не заменялся: изменения только в экспериментальном
CLI/tests/docs, ядро бота не менялось. Command listener listening.

## Событийный следующий шаг

[Официальные Updates](https://core.telegram.org/api/updates)
описывают пассивные Updates публичного канала/супергруппы без вступления через
updates.getChannelDifference и обновление по server timeout, до10таких источников.
Это конкретный способ уменьшить задержку обнаружения публичной активности,
который не раскрывает чужие приватные craft service messages.

Следующий pilot: один проверенный публичный peer, native pts из getHistory,
строгий read-only difference request, ограниченные timeout renewals и Raw handler,
отбрасывающий чужие/private updates до хранения. Измерять passive/difference
messages, gaps, eligible authors и post-delivery latency отдельно от craft_time.
Подписка в текущей серии ещё НЕ активирована. Глобальный craft stream/90%/1–5s
не доказаны. MRKT и новый FREE owner в этой серии не приняты.

## Воспроизводимость

```powershell
.\.venv\Scripts\python.exe scripts/activity_profile_hunt.py --channel PodarokDurovaChat --seconds 600 --database data/secure-discovery/new-activity-trial.sqlite3
```

Нужны прежний protected vault и новый app-owned path. Не запускать одновременно
с hour/другим user-session процессом. Отдельный command bot listener совместим.
Ручных действий не требуется. Финансовых операций, офферов и ownerDM нет.
