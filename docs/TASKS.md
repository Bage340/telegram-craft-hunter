# Задачи v1.5

## Этап 8 · допуск Tonnel и MRKT

- [x] Принять PR №28, сверить установленную версию и базы.
- [x] Проверить контракты Swift, See.tg и Gift Asset, восемь SDK и агрегаторы.
- [x] Подготовить отдельную CLI-приёмку с исчерпываемой квотой и DPAPI.
- [x] Принять контекстные ссылки официальных публикаций MRKT.
- [x] Отправить запрос Swift с разрешения владельца и подготовить
      локальную сверку списка и точного лота без расхода квоты.
- [x] Сверить фактическое наполнение рабочих архивов Tonnel и MRKT.
- [ ] Получить бесплатный trial и провести точную сверку новых текущих лотов.
- [ ] Подключить подтверждённый источник к торговым стратегиям PAPER.
  [Матрица](TONNEL_MRKT_ACCESS_MATRIX.md) · [Отчёт](FLIPPING_STAGE8.md).

## Этап 7 · Portals и PAPER

- [x] Принять PR №27 и проверить рабочую 0.1.16.
- [x] Ускорить точную проверку и добавить измерение задержки очереди.
- [x] Сравнить пять хронологических оценок на неизменяемых продажах.
- [x] Показать причины по двум стратегиям для владельца.
- [x] Подготовить ручной запуск до 72 часов и восстановление сканера.
- [x] Завершить 4 read-only цикла CLI и 8 циклов из Telegram на HOME-PC.
- [x] Проверить настоящий снимок подарка, точную ссылку и два пути PAPER на контрольных примерах.
- [ ] Подтвердить полноценные read-only источники MRKT и Tonnel.
- [ ] Получить естественный подтверждённый сигнал PAPER.
  [Приёмка этапа 7](FLIPPING_STAGE7.md).

- [x] Read-only адаптеры и явные capability blockers трёх рынков.
- [x] Сбор ограниченной выборки, хранение completed sales и неполного coverage.
- [x] Демо sendPhoto, два доставленных callback и один PAPER_DEMO.
- [x] Portals: точное фото Telegram, exact lot URL и классификация wallet после 500.
- [x] Portals: изоляция bundle в истории, комиссия коллекции, экономика
      внутреннего маршрута и повторная проверка реальных пар в PAPER.
- [ ] Portals: положительная запись bundle и контракт распределения цены,
      исполнение после приобретения и server rounding.
- [ ] Tonnel: восстановление публичного replay, live consumer и current quotes.
- [ ] MRKT: одобренный интерфейс чтения Gifts.
- [x] Portals: полный каталог API, очередь обхода, курсоры, дедуп и цены.
- [x] Массовый расчёт Portals, фильтры и пороги, защищённая доставка PAPER.
- [x] Tonnel: проверенный канал объявлений отдельно от текущих котировок.
- [x] Длительная приёмка Portals на HOME-PC, возобновление и Telegram-панель.
- [x] MRKT: публичные публикации продаж вынесены в диагностический источник.
- [x] Этап 2: общерыночные и дешёвые выборки, проверка перекрытий и
      независимых продаж, живой запуск и пауза из панели.
- [x] Этап 3: независимые BID и прогноз перепродажи, цена конкуренции,
      резерв риска, независимые аналоги и проверка цены связанных продаж.
- [x] Этап 3: сохранённая приоритетная очередь и разные метрики PAPER
      на мобильной панели. [Журнал этапа 3](FLIPPING_STAGE3.md).
- [x] Этап 4: раздельные сравнения A–D и проверка прогноза по времени поступления.
- [x] Этап 4: price_update с курсором, точной перепроверкой и явным разрывом.
- [x] Этап 4: категории PAPER и отдельный WATCHLIST в Telegram-панели.
      [Приёмка этапа 4](FLIPPING_STAGE4.md).
- [x] Этап 5 · Воронки двух стратегий, качество A–D и разделение
      отложенной калибровки от исследовательской выборки.
- [x] Этап 5 · Возобновление адресных курсоров и повторная проверка
      WATCHLIST по независимым подтверждённым продажам.
- [x] Этап 5 · Checkpoint, heartbeat, backoff и метрики мониторинга.
      [Приёмка этапа 5](FLIPPING_STAGE5.md).
- [x] Этап 6 · Отображение 7/30, сравнения по наблюдавшимся лотам модели
      и точная проверка с учётом времени получения.
- [x] Этап 6 · Разбор конкурентов, гостевая серия MRKT и спецификация
      ключевых сценариев приёмки сторонних API.
- [x] Этап 6 · Приёмка 0.1.16, проверка Telegram и три серии
      [в отчёте](FLIPPING_STAGE6.md).
- [ ] Разрешённый рыночный ключ и фактическая сверка asks, bids,
      сделок и комиссий Tonnel/MRKT. Гостевые события отдельно.
- [ ] Полные проверенные окна 7/30 в торгующихся коллекциях и
      доставленная прибыльная карточка при наличии кандидата.
      [Журнал этапа 2](FLIPPING_STAGE2.md).

Крафт-охота на паузе. Нижние записи сохраняют историю.

# Задачи и критерии приёмки

## Продолжение 23.11 днём — исчезнувшие положительные входы

- [x] Приняты6серий второй когорты:3569.236s controller/3496.130s watch,
      367explicitRPC/233profile reads/0fresh/0errors, control33 SENT.
- [x] Optional `--probe-missing`, только continuous;2initial probes/cycle,
      8/run, independent second read и общий180RPC gate.
- [x] Missing direct proof не выдан за profile-after; prior pending provenance
      исправлена RED→GREEN.883tests/Ruff/pip, independent116tests GO.
- [x] Принят итог нового600s live trial:62RPC/39profile reads/0fresh/0errors,
      4неподходящих исчезновения, actual missing-positive probes0.
- [x] Live API helper control:искусственный trigger,5RPC/2direct ordinary/events0;
      не выдан за естественное исчезновение или свежий craft.
- [ ] Естественный missing-positive craft в live пока не наблюдался.
- [x] Другая public EN-когорта:24автора/28RPC/2selected profiles/22potential inputs,
      отличны от двух RU-наборов. Readiness audit22UNKNOWN, не craftability proof.
- [ ] Принять итог её отдельного bounded long-watch, начатого12:54:29 23.11.
- [ ] Главная цель — реальный свежий неизвестный craft, остаётся OPEN.

Последний отчёт: [MISSING_INPUT_REPORT](MISSING_INPUT_REPORT.md). Пока живой trial
не завершён, core не изменять. Новый API, покупки, ownerDM и торговые сигналы не нужны.

## Продолжение 23.11 — сохраняемые baselines

- [x] DPAPI checkpoint с привязкой observer/source/DB, пределами размера и проверкой committed snapshots.
- [x] Resume: первый переход после разрыва — RESTART_GAP_UNKNOWN; fresh только после нового ordinary read.
- [x] ClockGuard; отдельные UUID summary и cumulative/new event counters.
- [x] Настоящий separate-process resume:100observations/2profiles/7inputs.
- [x] Четыре600s серии:252explicitRPC/160profile reads/0fresh; пятая честно interrupted.
- [x] Публичный seed CLI реально проверен23.11:51.281s/26RPC/22authors/7selected inputs.
- [x] 863tests/Ruff/pip; независимый финальный review22tests GO.
- [ ] Реальный свежий неизвестный craft остаётся главным непрошедшим критерием.
- [x] Принят UUID summary нового600s опыта23.11:600.035s watch/63RPC/40profile reads/0fresh.
- [x] Проверен другой публичный cohort с исключением двух прежних владельцев;
      не считать повторный отбор тех же7inputs расширением охвата.
- [x] Другой cohort:2profiles/3inputs/58restored,120.025s watch/15RPC/0fresh/0errors.
- [x] Принят итог bounded long-watch второй когорты23.11:6серий/367RPC/0fresh.
- [x] Реализован ограниченный direct-after при исчезновении положительного input;
      disappearance/burn/смена владельца сами по себе не craft.

Core любого активного опыта не менять до подтверждённого завершения процесса. Старое
`observing` в JSON не означает живой процесс: сверять PID/creation/heartbeat.
Отчёт: [CONTINUITY_REPORT](CONTINUITY_REPORT.md). Торговые уведомления выключены.

## Текущий приоритет22.11 — крафт-охота

- [x] Native departure hunt30min/162RPC,4 фактически unlisted inputs,0fresh.
- [x] Поздний кандидат завершён отдельно:484.224s/18RPC, повторный листинг без крафта.
- [x] Независимый community seed без join:2 новых автора/51 profile gifts,
  один ordinary input наблюдён190.703s/9RPC,0fresh.
- [x] Batch-проверка public profiles и ранний выход при0supported inputs,23 targeted tests; полный набор705 PASS.
- [ ] Подтверждённый переход неизвестного пользователя: цель остаётся открытой.

- [x] Второй native30min/92RPC завершён,1 admission/0fresh; control summary доставлен.
- [x] Tonnel public EN/RU по600s/63RPC:6 разных target gifts/4 новых к локальным
  наборам owners,0fresh; reproducible CLI, source/vault/duration preflight.
- [x] Counter/linked-discussion/third-collection гипотезы реально проверены.
- [x] Часовой профильный опыт завершён:3600.048s watch/259RPC/0fresh/0errors;
  CPU/RAM измерены, own control19 SENT.
- [x] Native craft_chance_permille вместо двухтипного allowlist; дополнительные
  crafted-модели Calendar/Bells подтверждены,756 tests/independent review.
- [x] Ограниченный public-chat text search, положительные контроли и новые
  кандидаты2+3 у разных владельцев;600s/30s watch без переходов.
- [x] active-hour-20261122 честно классифицирован interrupted:3370.672s checkpoint/
  118RPC/0fresh, final summary нет; старые файлы сохранены.

- [x] Rolling-public-activity код/17targeted tests/independent review; source/dedup/
  caps/partial counters/timeout и launch uncertainty проверены офлайн.
- [x] Rolling603.436s/48RPC/16авторов/2positive inputs/0fresh; Calendar/Bells
  600.003s/21RPC/0departures/0fresh, обе серии без ошибок и приняты по summary.
- [x] Native public non-member Updates реально приняты; TooLong воспроизведён,
  gap-aware600s завершён604.877s/37RPC/50posts/12profiles/3inputs/0fresh.
- [x] Ошибка clock-based admission воспроизведена и заменена immutable native
  message-ID boundary;62targeted tests/independent review GO,835full tests PASS.
- [x] Live120s ID-checkpoint версия:125.013s/16RPC/47posts/7profiles/4positive
  inputs/0fresh/0errors; historical2 отделены. Message ages не delivery latency.

Последнее продолжение: [PUBLIC_UPDATES_REPORT](PUBLIC_UPDATES_REPORT.md).

- [x] Восемь owner-статусов; только HUMAN_CONTACTABLE_FREE проходит дальше.
- [x] Account/owner/price/TTL повторно проверяются перед native HTTP dispatch.
- [x] Временные сетевые/server ошибки сохраняют pending до истечения fresh-окна.
- [x] Новый server-filtered discovery:109RPC/600s,10 historical/0 fresh; без перебора ID.
- [x] Живой strict owner audit:5gifts,0 free owners; платный человек/wallet исключены.
- [x] Обычный MRKT WebView испытан; пустой DOM, котировки не приняты. Portals cache измерен.
- [x] Официальный global hashtag posts/stories discovery без списка ID/пользователей:
  3 bounded серии,24RPC,420 записей с повторами;0gift refs/0fresh.8 исторических
  gift controls проверены отдельно. [Результаты](PUBLIC_DISCOVERY_REPORT.md).
- [x] Персистентный physical search gate>=30s, запрет paid/query, защищённая
  experiment DB, общий inspection cap;640 tests и независимый review приняты.
- [ ] Независимый свежий craft неизвестного пользователя и измеримое покрытие — #1.
- [ ] Живой положительный FREE owner и принятые listing/valuation evidence — #2/#3.
- [ ] MRKT Gifts DOM/условия автоматического чтения — #5.

Активная разработка флиппинга приостановлена; код сохранён. Ниже — сохранённая
приёмка предыдущего этапа. Полный текущий [отчёт](CRAFT_PRIORITY_REPORT.md).

Дата: 17.11.2026. Статусы описывают доказанный результат, не обещание дохода.

## Выполнено локально

- [x] Выделенный @Craft_Hunter_bot, приватный форум и три темы, реальная доставка.
- [x] Сохранённая защищённая авторизация Telegram и owner-only панель.
- [x] Бесплатный собственный ключ Portals в DPAPI; GET-only reader; 20/20/20 live ask/bid/purchase.
- [x] Scope-aware paper-проверка с явным отказом при неполной экономике.
- [x] Второй источник: Tonnel public replay, исторические записи отдельно от текущих quotes.
- [x] 100 реальных model/backdrop комбинаций, 84 изображения, локальный palette lookup.
- [x] Три папки на рабочем столе, сохранность 199 снимков, девяти БД и защищённых файлов.
- [x] Отдельная среда запуска из wheel, start/status/stop/restart и live market smoke.
- [x] Чистый экспорт исходников, secret preflight, manifest, CI и шаблоны задач.

## GitHub

- [x] Приватный [репозиторий](https://github.com/Bage340/telegram-craft-hunter) создан, privacy и владелец проверены.
- [x] [6 задач](https://github.com/Bage340/telegram-craft-hunter/issues) с критериями, milestone и assignee оформлены.
- [x] Коммиты отправлены в main, дополнительное право workflow подтверждено.
- [x] Первый серверный CI завершился success: pytest, Ruff, pip check.

## Открыто: исследовательская приёмка

Актуальное завершение доступных опытов: [SECOND_TASK_FINAL_REPORT](SECOND_TASK_FINAL_REPORT.md).
Часть результатов ниже — внешние критерии продукта, не утверждение о сломанном коде.

1. **Свежий craft с независимым временем.** Нужен разрешённый бесплатный/внешний
   контроль без покупки от нашего аккаунта. Проверить detection/verification/owner/alert;
   время craft не восстанавливать из времени первого наблюдения.
2. **Контактируемые владельцы-люди.** Найден1 реальный человек у4 подарков,
   условия связи100 Stars; ещё1 wallet-only. Раздельно unlisted/listed/public-profile/wallet/host;
   известный канал и display name не считать человеком с доступным DM.
3. **Исполнимая экономика Portals.** Подтвердить подходящий scope, depth, owner/self-trade,
   unlock, все комиссии и маршрут; сравнимые продажи и confidence. До этого NEEDS_REVIEW.
4. **Калибровка визуальных классов.** Нужны проверенные High/Medium/Low/Combo labels;
   100 вычисленных палитр без калибровки остаются UNKNOWN, денежную премию не задаём.
5. **MRKT и текущий стакан Tonnel.** Поддержка MRKT17.11 отказала личному проекту:
   сейчас API только для публичных проектов от5000 подписчиков. Replay Tonnel
   не является текущим стаканом и не даёт owner identity. Обходов нет.
6. **Ограниченная стабильность — выполнено.**20-minute baseline и3-minute restart:
   164+25RPC,0errors,0new events, CPU/RAM и DB checks сохранены. Это не24–72h SLA;
   ошибки/FloodWait проверены тестами, реальные сбои не провоцировались.

Этим пунктам соответствуют GitHub Issues #1–#6 в том же порядке. Задачи нельзя закрывать
по синтетическому PASS или отсутствию свежих событий в маленькой выборке.
