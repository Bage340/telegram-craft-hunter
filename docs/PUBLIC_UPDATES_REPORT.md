# Публичные Updates: реальные испытания22.11.2026

Свежий успешный крафт неизвестного пользователя пока **не найден**. Исторический
crafted, публичное заявление, исчезновение из листинга и burn не считаются успехом.
Основная задача остаётся открытой; флиппинг приостановлен.

## Восстановление после перезапуска HOME-PC

При продолжении22.11 в20:30МСК прежних Python/coordinator процессов уже не было;
LastBootUpTime=20:13:08МСК. У active-hour нет final summary. Последний heartbeat:
3370.672s после выбора когорты,118explicitRPC,1профиль/3positive inputs. Локальная
БД quick_check=ok, только2historical_crafted, свежих событий0. Это прерванный опыт,
не завершённый3600s. Точный момент остановки неизвестен. Старые heartbeat/log/DB
сохранены; отдельный interrupted.json фиксирует границу доказательства.

Оба следующих опыта ещё не создавали своих БД. Проверены отсутствие старого
клиента и очередь; оставшиеся trials запущены последовательно существующим
wrapper. Старый час не повторялся. Обработчик команд бота также восстановлен на
штатные12часов; автозагрузка/служба/туннель не устанавливались.

## Activity-driven polling: завершён

PodarokDurovaChat, rolling_recent_public_authors:

| Метрика | Измерено |
|---|---:|
| Время от запуска до завершения |603.436s|
| Explicit RPC / фактические записи requests за окно |48 /48|
| Полученных first-page rows с повторами |450|
| Новых сообщений внутри120s окна |186|
| Source rounds / разных проверенных авторов |9 /16|
| Когорт / разных positive baseline input IDs |2 /2|
| Fresh transitions / ошибки / trade alerts |0 /0 /0|

Проверка каждого автора один раз, одновременно<=2профиля; каждая выбранная
когорта наблюдалась<=90s. Поэтому603s всего не означают603s наблюдения каждого
из186сообщений или16авторов. Первая profile page может быть неполной. Одно
historical crafted последней когорты не стало fresh. Main DB199снимков сохранена.
Control message24 доставлен. Это новый завершённый опыт, прежние queued-статусы
в ACTIVITY_EXPERIMENT_REPORT.md описывают более ранний срез.

## Calendar/Bells: отдельный native опыт

После rolling завершён существующий TransitionHunt:600.003s/21explicitRPC,
20source pages/400rows с повторами,0departure probes/0fresh/0errors, quick_check=ok.
Две коллекции получены из native catalog. Отсутствие departures означает, что
данный опыт не получил кандидатов для независимой прямой проверки.
Это server-filtered for_craft resale-departure trigger, не поиск дешёвых лотов и
не числовой перебор экземпляров. Сам уход из first page не доказывает craft.

## Новая проверяемая гипотеза

[Официальная документация](https://core.telegram.org/api/updates#subscribing-to-updates-of-channels-supergroups)
описывает passive reception публичных каналов/супергрупп без членства при
регулярном [updates.getChannelDifference](https://core.telegram.org/method/updates.getChannelDifference).
Переопрос по возвращённому timeout, при non-final сразу; максимум10таких peers.
Это публичная активность ограниченного набора сообществ, **не глобальные чужие
приватные craft service messages**. Здесь пилот ограничен одним источником.

Реализован scripts/passive_public_hunt.py:

- Единственная сохранённая защищённая сессия и обычные instance locks.
- Проверенный публичный non-member supergroup, точный username/peer/hash;
  положительный native pts из GetHistory. Значение не угадывается.
- Guarded difference: собственная копия InputChannel и пустого filter, только
  fixed10или100, live pilot после диагностики использует100; force отсутствует.
  Невалидный/регрессирующий/stalled pts останавливает опыт.
- Общий Reader>=2s,180explicitRPC, одна попытка, persisted FloodWait; duration120..600s
  и внешний deadline+30s. Серверные timeout не сокращаются ради скорости.
- Raw handler отбрасывает unrelated/private peers до чтения entities/хранения.
  Публичные тексты не записываются; дедупликация<=2048сообщений/24usable human authors.
- Авторы из новых публичных сообщений дают собственные profile baselines,
  <=2selected/90s когорта/>=30s profile cadence. Подтверждение через прежний
  ordinary-before и независимый getUnique; first crafted остаётся историческим.
- Только native craft service action может дополнительно дать candidate;
  максимум10за весь опыт, существующий direct verifier, доставка выключена.

Catch_up=False отключает намеренный стартовый catch-up. Telethon всё ещё может
сам выполнять update-state/gap RPC: их число отдельно **не измерено** и не входит
в explicit180. Raw handler может получать и восстановленные библиотекой Updates:
метка raw_handler **не доказывает исключительно socket delivery**. Возраст
публичного сообщения хранится отдельно по первому пути raw_handler/difference;
это не craft latency. У Telegram date точность в секундах и возможна разница часов.

## Реальный протокол и восстановление

Первый live run после проверенного выхода serial клиента остановился через68.136s:
7explicitRPC,1новое сообщение/1прочитанный профиль,0positive inputs/0fresh,
локальный ValueError. Содержимое ошибочного ответа тогда не сохранялось, поэтому
его точный тип задним числом не установлен. БД quick_check=ok, control26 SENT.

Отдельная bounded metadata-only проба6RPC увидела штатные ChannelDifferenceEmpty
и два ChannelDifference с final=True/timeout30. Новая инструментированная проба
на37.550s/5RPC воспроизвела конкретный ответ ChannelDifferenceTooLong,final=True,
timeout30. Он не содержит .pts, и старая защита намеренно прекращала опыт.
Это реальная протокольная граница, не FloodWait и не успешное600s наблюдение.

Исправление RED→GREEN: страница100 в рамках официальных10..100 уменьшает риск
слишком короткого окна. При TooLong частичные messages НЕ обрабатываются;
coverage_gaps увеличивается, source_coverage_complete=False. Через тот же Reader
читается first-page GetHistory того же peer, limit10; только положительный native
не регрессирующий pts становится новым состоянием. Сохраняется server timeout.
Такое восстановление не доказывает полноту пропущенного промежутка. Собственные
profile baselines продолжают наблюдаться: доказательство ordinary-before/direct
after не зависит от полноты публичного чата. Итог при разрыве — deadline_with_gaps.
Невалидный resync всё ещё останавливает опыт; общий180RPC бюджет не увеличен.

Повторный gap-aware опыт завершён:604.877s всего/600s после bootstrap,
37explicitRPC и37request rows,20difference responses,50принятых новых сообщений
(first raw_handler2/difference48),12прочитанных авторов,1когорта/3positive inputs,
0fresh/0errors/0gaps, quick_check=ok. Control27 SENT. Новая resync ветка проверена
офлайн; с limit100 в этой живой серии TooLong больше не возник, поэтому живое
восстановление после gap не заявляется.

Actual interpreter:56Win32_Process samples,553.912s измеряемого окна,
CPUdelta3.40625s=0.615% одного ядра, peak WorkingSet74.137MiB. Начальные41.745s и
конец вне health-window не охвачены. RPC processing n37 p50/p90/p95=
159.54/320.54/436.85ms; это обработка явного запроса, не craft latency.

## Ошибка часов и окончательный источник активности

Raw message age оказался отрицательным (например,-4.625s). Локальная причина
каждой временной аномалии не установлена; возраст не является пригодным замером
доставки. Независимый offline контроль воспроизвёл потерю настоящего нового
сообщения при server/host offset±6s. Такая проверка не доказывает постоянство
смещения в прошлой серии. Её50accepted posts остаются измерением старого фильтра,
а230rejections нельзя объявить230пропущенными новыми сообщениями.

Исправление: native max message ID из начальной first page того же публичного
чата — неизменяемая граница. Принимаются только native IDs выше неё. Reorder
Raw/difference разрешён, повторы исключены; boundary НЕ передвигается при
поступлении сообщений или TooLong resync. Даты должны быть timezone-aware, но
host now+5 больше не блокирует реальную активность. Новый ID доказывает лишь
post-bootstrap public activity в пределах опыта, не независимое время крафта и
не абсолютный возраст сообщения. Публичные данные могут задерживаться.
Флаг message_ages_are_uncalibrated=True запрещает использовать эти числа как
принятую delivery latency. Часы Windows не менялись; GetConfig/token не извлекались.

Отдельный120s опыт ID-checkpoint версии **завершён**:125.013s всего,16explicitRPC/
16request rows,4difference responses,47новых сообщений. First raw_handler46,
explicit difference1;32повтора difference исключены.7прочитанных авторов,
2когорты/4разных positive baseline input IDs,0fresh/0errors/0gaps, quick_check=ok.
Два historical_crafted сохранены отдельно и не стали свежими. Это реально
проверенный источник post-bootstrap активности без заранее известных владельцев
или экземпляров. Он не обнаружил ни одного нового успешного крафта.

Числа50posts/3inputs и47posts/4inputs относятся к разным опытам и версиям;
они не складываются в глобально уникальную выборку. Разница не является
контролируемым измерением ускорения: публичная активность между окнами менялась.

Воспроизведение из1_working, только когда другой MTProto-клиент завершён:

```powershell
.\.venv\Scripts\python.exe scripts/passive_public_hunt.py --channel PodarokDurovaChat --seconds 120 --database data/secure-discovery/new-unique-trial.sqlite3
```

Нужен новый путь БД: существующие observations не перезаписываются. Сессия/
настройки уже локальны; ввод кодов или секретов не требуется. Опыты ограничены,
их завершение не означает постоянный24/7 детектор.

## Офлайн-проверки и сохранность

835pytest PASS;62новых целевых tests, включая private/wrong peer/replay,
native pts, request cloning/caps/no-force, candidate limit, worker cancellation и
ошибку на границе deadline, смещение часов/ID checkpoint/reorder/no-guess.
Исправления deadline/TooLong/clock admission воспроизведены RED→GREEN.
Независимый security/acceptance review GO, дополнительно11adversarial resync cases
без сети/сессии. Ruff check/format116files и pip check PASS.
Aislop0.18.1:4изменённых production files,errors0/security0/lint0/format0/fixable0;
6advisories: два списка параметров, длина существующего dispatch и три прежних
предупреждения main. Новый фреймворк ради стилистического score не вводился.

Сессия/main199/топики сохранены. Installed bot wheel не менялся; новый эксперимент
выполняется из1_working dev environment. Изменения main/transport обратно совместимы
с прежними default вызовами; работающий обработчик использует прежний wheel.
Сырые ответы/owner IDs/секреты/БД/logs остаются только в3_run/data.

## Что остаётся неизвестным

Публичный stream может ускорить получение новых **авторов**, но молчаливые крафты
всех остальных пользователей он не раскрывает. Нет независимой совокупности,
craft_time, измеримого global recall/90% или craft p50/p90/p95. Новые FREE owners
в этих trials не проверялись, listingUNKNOWN, торговых уведомлений0. MRKT в этом
продолжении не испытывался; прежний пустой DOM не стал работающей интеграцией.
Профильные интервалы и прежний service verifier пока используют local wall time;
скачок часов в ходе опыта не провоцировался и отдельным guard не принят. При таком
скачке fresh-окно требует повторной проверки. Положительного контролируемого
service-craft события в этом продолжении нет. Это дополнительные ограничения
будущих временных гарантий, не причина объявлять нынешние0событий успешными.

Наиболее перспективный следующий шаг — сохранять непрерывность собственных
ordinary baselines у реально активных craft-авторов между короткими когортами,
выбирать их по фактическим inputs/RPC и поддерживать ограниченный event-seeded
watch. Это локальный индекс, а не global feed; бессмысленный numeric scan не нужен.
Без внешнего ground truth честный global recall всё равно не появится.
Новые/переименованные slug нельзя считать свежими
без связи native instance ID и собственного ordinary-before. Публичные заявления
и сторонние trackers допускаются как seeds, никогда как независимый craft_time.
