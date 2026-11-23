# Непрерывность наблюдения: 22–23.11.2026

Продолжение днём23.11: итог второй длинной когорты принят (6серий/367RPC/
0fresh/0errors), optional missing-input verifier реализован. Старые ongoing
срезы ниже относятся к прежней публикации. [Новый отчёт](MISSING_INPUT_REPORT.md).

Свежих подтверждённых крафтов неизвестных пользователей в завершённых опытах
по-прежнему0. Реально проверено восстановление100наблюдений двух владельцев и
проведено более длительное ограниченное наблюдение7potential inputs. Это не
глобальный детектор и не приёмка всего проекта.

## Изменение детектора

Опциональный --continuous сохраняет выбранные<=2профиля до конца bounded run,
вместо прежней смены когорт через90s. При свободном месте можно добавить автора
из текущих native public Updates. После заполнения двух мест новые авторы не
вытесняют имеющиеся baselines. Это осознанное ограничение охвата.

Profile checkpoint сохраняется в state выделенной экспериментальной SQLite:
минимальные raw observations и peer access hashes защищены Windows current-user
DPAPI и base64-контейнером. Нет plaintext fallback. Привязки — версия, текущий
observer ID, source username и resolved database path;<=2peers/50rows на каждого,
plaintext<=1MiB. Сессия и основная база не заменяются. Непоследовательные с
committed snapshots строки отбрасываются, а не становятся выдуманным before.

--resume требует существующую marked scout DB и защищённый checkpoint. Исторический
crafted при восстановлении не становится новым крафтом. Если именно первая новая
проверка после рестарта выявила ordinary→crafted и независимый getUnique его
подтвердил, переход учитывается как verified_restart_gap_intervals с
RESTART_GAP_UNKNOWN, не как fresh. Новый ordinary read вновь разрешает приёмку
собственного свежего интервала. Контактируемость при этом автоматически не принята.

ClockGuard сравнивает wall/monotonic elapsed до и после каждого явного read и в
главном цикле. Скачок>1s/невалидный elapsed завершает run как clock_changed;
fresh count становится0 с отдельным untrusted counter. Часы ОС не меняются.
Across-process clock continuity не предполагается, server message age остаётся
некалиброванным. Точный craft_time не восстанавливается из first_seen.

Флаги по умолчанию сохраняют прежний режим. Длительность одного run120..600s,
180explicitRPC/одна попытка/shared>=2s/FloodWait, profile reads>=30s. При resume
event_kinds явно database_cumulative; new_event_kinds исключает ключи, существовавшие
до запуска. Каждая continuous-серия имеет отдельный UUID archive; latest summary
и heartbeat не подменяют архивы. Торговая доставка во всех research runs выключена.

## Завершённые реальные испытания

| Опыт | Время всего | ExplicitRPC | Проверено | Результат |
|---|---:|---:|---|---|
| Continuous public Updates,PodarokDurovaChat |605.448s|30|33new posts/7authors|0supported inputs/0fresh; checkpoint не создан|
| Отдельная native history seed,тот же чат |31.415s|16|12authors из50posts|0supported inputs; без resume|
| Native history seed,Tonnel RU |51.661s|26|22authors из50posts|13positive inputs в first pages; выбраны2профиля/7inputs|
| Другой процесс,тот же Tonnel experiment DB,--resume |124.850s|15|2профиля/100restored observations|100/100,discarded0;7inputs/0fresh/0gap-transitions|

Третий опыт действительно создал DPAPI checkpoint. Две выбранные first pages
показывали по50owned unique: всего99ordinary+1historical crafted. Обе страницы
неполны: reported counts67и556.7positive inputs — потенциальный вклад
craft_chance_permille, не гарантия, что cooldown и прочие условия уже разрешают
крафт. NULL не интерпретируется как доказанная пригодность.

Четвёртый опыт восстановил данные после завершения seed-процесса, сделал новые
profile reads и подтвердил работоспособность read-refresh/save path. New events0,
исторический crafted остался историческим. Primary unknown fresh craft criterion
не выполнен. Первый public-stream run не выдан за успешное восстановление: там
не было подходящего baseline, поэтому автоматический второй этап не запускался.
История и public Updates дали разные когорты в разные моменты; это не A/B-тест.

## Длительное наблюдение: прервано, четыре серии завершены

После принятого120s resume действительно запущен local controller. Максимум1час
работы/600explicitRPC/6последовательных child runs, каждый<=600s. Перед новой
серией резервируется худший180RPC бюджет; FloodWait/нештатный итог/ошибки/подтверждённый
fresh переход прекращают последующие серии. Нет параллельных MTProto клиентов,
account rotation или обхода shared gates. Внутренние update RPC Telethon отдельно
не измерены и не входят в explicit count.

Первый heartbeat принят:restored profiles2/observations100,checkpoint_written,
7baseline input IDs,0fresh. Собственное «Управление» получило сообщение30.
При проверке 23.11 старые процессы отсутствуют, HOME-PC загружен в 07:41.
Четыре серии имеют окончательные архивы: 605.315, 605.192, 604.973 и 605.224s
всего, по63explicitRPC. Итого252RPC/160profile reads/0fresh/0errors.
Пятая серия имеет только heartbeat:9RPC/4profile reads/0fresh на22:49:34
22.11. Итогового summary и завершения контроллера нет. Журнал Windows содержит
событие1074 User32 в22:49:32 и6006 EventLog в22:49:41 — последовательность
соответствует штатному завершению работы HOME-PC во время пятой серии.
Статус — interrupted_without_final_summary, не «час завершён». Старые файлы
сохранены; отдельный reconciliation содержит эту классификацию.

Это обычный процесс на HOME-PC, не автозагрузка/Windows-служба/туннель/24×7SLA.
Runtime records и archived summaries остаются в3_run/data/secure-discovery;
активное состояние проверяется по PID+creation time+heartbeat, не по старому JSON.

## Проверки и воспроизведение

863pytest PASS. Предыдущий независимый review:124scoped tests и3дополнительных сценария
stale/crash/restart/crafted dedup PASS; Critical/Important нет. Реальный DPAPI
roundtrip протестирован на Windows; Linux CI не объявляется проверкой DPAPI.
Дополнительный финальный review seed/checkpoint:22tests PASS, GO.
Ruff check/format120files и pip check PASS. Aislop0.18.1:4production files,
errors0/security0/lint0/format0/fixable0,8advisories о размере/вложенности/параметрах
исследовательских функций. Новый общий фреймворк ради score не создавался.

Из1_working, когда другой клиент завершён, с новым именем experiment DB:

```powershell
.\.venv\Scripts\python.exe scripts/passive_public_hunt.py --continuous --channel tonnel_chat_ru --seconds 600 --database data/secure-discovery/my-new-trial.sqlite3
```

После записи checkpoint и завершения процесса, с тем же путём:

```powershell
.\.venv\Scripts\python.exe scripts/passive_public_hunt.py --continuous --resume --channel tonnel_chat_ru --seconds 120 --database data/secure-discovery/my-new-trial.sqlite3
```

Если новых public authors с подходящими inputs нет, initial run может законно
завершиться без checkpoint. Это no-data, не ошибка Telegram-авторизации и не
доказательство отсутствия крафтов. Существующие чужие/main/bot БД использовать нельзя.
От пользователя не требуются новый ключ, пароль, код входа или работа у HOME-PC.

Альтернативный воспроизводимый seed из50доступных публичных сообщений: новый
`scripts/seed_profile_checkpoint.py`, максимум24автора/40RPC/90s. Он использует
существующие native `_source`/`_select`, проверку настоящего владельца и общий
FloodWait. Выбираются до двух профилей с положительным craft_chance_permille.
Коды/секреты/сообщения владельцам не нужны:

```powershell
.\.venv\Scripts\python.exe scripts/seed_profile_checkpoint.py --channel tonnel_chat_ru --database data/secure-discovery/my-seeded-trial.sqlite3
```

Только после `seed_checkpoint_written` и завершения seed-процесса использовать
`--continuous --resume` с тем же новым путём. Ошибка/пустая выборка не разрешает
объявлять checkpoint созданным.

## Повторный реальный опыт 23.11

Новый публичный CLI действительно выполнен после перезагрузки:51.281s/26RPC,
22автора из50постов; выбраны два профиля с7положительными inputs. Начальная
выборка100owned gifts — все ordinary. Страницы неполные: reported counts67и558.
DPAPI checkpoint записан, SQLite quick_check=ok. Авторы получены из текущей
доступной истории; это не утверждение, что они новые относительно всех прежних
опытов, и не доказательство свежести подарков.

Отдельное локальное сравнение защищённых checkpoints установило: оба выбранных
владельца и все7positive inputs совпадают с предыдущим опытом. Четыре ordinary ID
новые относительно прежней first page, три прежних ordinary отсутствуют; смена
страницы/инвентаря не квалифицирована как craft. Этот опыт не увеличивает число
уникальных наблюдаемых владельцев. Для расширения следующая ограниченная
контрвыборка исключает двух владельцев предыдущего checkpoint до ранжирования
публичных авторов; никаких заранее составленных owner/gift списков не добавлено.

Другой процесс начал600s continuous/resume в07:52:08 23.11 и завершился:
600.035s наблюдения/605.262s всего/63explicitRPC/40profile reads/0fresh/0gap/
0new events/0errors.100наблюдений восстановлены,7inputs сохранились.
Окончательный UUID summary принят, launcher и фактический interpreter завершены.
Это отдельный новый опыт, не продолжение отсутствующего ночного интервала.
Запущенный core-код зафиксирован SHA256 в локальном process record.

В объединённом seed+watch окне62успешных GetSavedStarGifts RPC: response p50
285.324ms/p90 398.590ms/p95 429.880ms (nearest-rank). Это API response без
ожидания shared gate, не craft/detection/notification latency. Всего в окне89RPC,
включая seed26 и watch63; внутренние вызовы Telethon не измерены.
Sampler фактического native interpreter:44точки за431.760s в хвосте run,
peak working set77.973MiB, CPU0.941% одного ядра. Первые минуты до запуска
sampler не покрыты; эти числа не объявлены full-run/hour или24×7приёмкой.

### Контрвыборка других авторов

Приватный локальный harness использовал тот же публичный seed CLI и `_select`,
но перед ранжированием исключил peer IDs двух владельцев предыдущего checkpoint.
Предыдущий checkpoint открыт read-only, DPAPI/observer/source/path bindings
проверены штатным load; IDs не выведены и не заданы вручную. Сам дополнительный
режим отбора пока не является публичным CLI-флагом или принятой scheduler policy.

Реальный seed:49.241s/25RPC,20оставшихся авторов из22доступных; выбраны два
других профиля/3inputs. Из59returned rows58owned unique, все ordinary;
одна страница полна(9), другая неполна(50при reported253). Затем отдельный
процесс принял120.025s watch/125.274s total/15RPC/8profile reads;58restored,
discarded0/fresh0/restart-gap0/new events0/failures{}. UUID summary принят.
Это расширение выбранной когорты относительно прежних двух профилей,
не оценка глобального охвата и не сравнение задержек A/B при реальном craft.

После штатного завершения короткой проверки запущен отдельный bounded controller
этой второй когорты: максимум1час/600explicitRPC, последовательные серии<=600s.
Проверяет SHA256 core перед каждой новой серией; изменение кода прекращает
следующие запуски. Shared session/FloodWait/instance locks сохранены. Сообщает
в собственную тему управления о подтверждённом переходе или завершении.
На момент фиксации это ongoing опыт; часовой итог не выдуман. Состояние и
PID/creation time — в локальных continuity-diverse-long process/STATE records.
Первый heartbeat действительно принят:2profiles/58restored/3inputs/0fresh;
собственное уведомление о начале доставлено в управление, message31.

Управление ботом после перезагрузки восстановлено штатным12h процессом;
heartbeat listening принят. Main199snapshots и bot3ready topics имеют quick_check=ok.

## Повторная проверка официального протокола 23.11

Документация по-прежнему описывает craft service action и повторное использование
ID первого входа при успехе; burn возможен при обоих исходах. Это подтверждает
необходимость собственного ordinary-before и независимого crafted/unburned after.
[Официальный жизненный цикл](https://core.telegram.org/api/gifts#crafting-collectible-gifts).
Схема раскрывает optional owner_id и craft_chance_permille, но отдельного времени
крафта в starGiftUnique нет.
[Официальная структура](https://core.telegram.org/constructor/starGiftUnique).
Глобальная подписка на крафты посторонних аккаунтов этими страницами не описана;
это граница документированного API, а не доказательство отсутствия всех возможных
публичных косвенных источников.

## Границы результата и следующий шаг

Session/main199snapshots/3ready topics и установленный bot wheel сохраняются.
Новые эксперименты работают из dev1_working. Flipping paused, финансовых операций,
owner DM и торговых уведомлений0. FREE owners в этом продолжении не оценивались;
listingUNKNOWN, valuation не запускалась. MRKT здесь не испытывался.

Ни независимого ground truth, ни измеримого global recall/90%, ни craft latency
p50/p90/p95 нет. Profile interval30s сам по себе не даёт1–2s craft detection.
Public posts служат discovery seed;100наблюдений —100видимых first-page gifts,
а не100событий и не полный инвентарь двух пользователей.

Следующий технический кандидат — ограниченная прямая проверка положительных
ordinary IDs при исчезновении из наблюдаемой страницы или скрытии owner. Сейчас
это disappearance_unknown: оно может означать transfer/hide/page shift/burn, а
не успешный craft. Для нового подтверждения нужны actual own before + native
crafted/unburned after; скрытый или платный owner всё равно не допускается в
торговое уведомление. Бессмысленный numeric scan и чужой платный индекс не нужны.
