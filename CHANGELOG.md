# 0.1.11 · Flipping, этап 3

- Независимый расчёт выхода по заявке и прогноз перепродажи с учётом
  точных продаж, конкурентов, комиссии и резерва.
- Сохранение эпизодов цены, отсев повторов, проверка поддержки целевой
  цены связанными продажами.
- Приоритетная очередь свежих и подешевевших лотов, контроль бюджета
  запросов и отдельные метрики стратегий на мобильной панели.
- Привязка PAPER-подтверждения перепродажи к точному подарку.

# 0.1.10 · Flipping, этап 2

- Выборки новых и дешёвых лотов в общем лимите сканера.
- Сохраняемые контрольные точки истории с проверкой перекрытия страниц.
- Отдельные показатели охвата, независимые сопоставления и продажи того же номера.
- Редкость в карточках. Архив публичных публикаций Tonnel и MRKT.

# 0.1.9 · Приёмка Flipping MVP 24.11.2026

- Раздельные позиции истории и лотов, охват до подтверждённой нижней границы.
- Отмена доставки до отправки при паузе или истечении валидности маршрута.
- Официальный публичный канал продаж MRKT для наблюдений.
- Воспроизводимый ограниченный прогон, кэш базовой комиссии.

# 0.1.8 · Flipping MVP 24.11.2026

- Полный каталог Portals, ограниченные порции обхода и сохранение прогресса.
- Раздельная оценка заявок и перепродажи, сопоставимые продажи и чистый ROI.
- PAPER-карточки с точной ссылкой, фото и повторной проверкой маршрута.
- Пороги, тиры, фильтры, журнал и статистика в управлении.
- Публичные объявления Tonnel отдельно от текущих котировок. MRKT ACCESS_BLOCKED.

# v1.5 PAPER · экономика Portals 23.11.2026

- Раздельное чтение широких и trait-заявок и повторная проверка пары.
- Комиссия коллекции, чистый выход, ROI и безубыточная цена в GRAM.
- Узкое подтверждение цены одиночного подарка, исключение записей bundle.
- Отказ PAPER-подтверждения для bundle и фиатной покупки в процессе.

# v1.5 PAPER · обновление Portals 23.11.2026

- Ссылка на конкретный лот по формату официального мини‑интерфейса.
- Фото точного подарка из Telegram WebPage и проверка реального лота в боте.
- Диагностика wallet по статусу и схеме, безопасный отказ при недостатке средств.

# v1.5 PAPER · 23.11.2026

- Единые read-only адаптеры Portals, Tonnel и MRKT с явными ограничениями.
- SQLite completed sales, replay checkpoints, Decimal-оценки и окна 7/14/30.
- Демонстрационная карточка и защищённое двухшаговое PAPER-подтверждение.
- Управление сканером, интервалом и аварийной паузой в существующем боте.
- Крафт-охота на паузе. Финансовые операции отключены.

# Изменения

## 2026-11-17 — приоритет крафт-охоты

- Разработка флиппинга приостановлена, модули сохранены.
- Строгие owner statuses и account-specific free-contact gate; Stars>=1, bot/community,
  unknown/deleted/stale/mismatched owner исключены до допуска к рыночному решению.
- Повторный guard после rate/worker ожиданий перед HTTP; transient server/network
  errors остаются pending, истёкшие craft windows не вызывают новые RPC.
- Новый bounded craft-model discovery и пятиобъектная динамическая входная выборка:
  109 реальных RPC,0 ошибок,10 исторических crafted ID,0 свежих событий.
- Живой strict profile audit5gifts:4 paid одного человека/1 wallet, free owners0.
- MRKT штатный UI проверен без токенов API:HTTP200/empty DOM; добавлена безопасная диагностика.
- Portals cache:20quotes,2 HTTP за серию, повтор из SQLite0.562ms.
- 574 tests PASS, независимый review и текущие ограничения в CRAFT_PRIORITY_REPORT.md.

## 2026-11-17 — дополнительная исследовательская приёмка

- Run/lifetime metrics разделены; monitor больше не смешивает старые запросы с новым окном.
- Read-only contact assessment через официальный GetRequirementsToContact/GetFullUser.
- TL optional aliases=None и короткие server-linked usernames обработаны; Premium user flag — hint.
- Bounded public owner probe: контекстные owner peer, paid/free/unknown, без сообщений владельцам.
- Защита от stale cached free после ID/owner/wallet/burned противоречия, регрессионные тесты.
- Реальный public-profile срез5 подарков:4user-owner (один человек),1wallet; контакт100 Stars.
-20-minute installed baseline +3-minute same-DB restart,0RPC errors, сохранены ресурсы и scoped counts.
- MRKT/Tonnel primary-source audit; после заявки поддержка MRKT отказала личному проекту:
  API для личного использования приостановлен, порог публичного проекта5000 подписчиков.
-508 tests PASS, независимый source review без открытых Important/Critical; подробный итог второго задания.

### 17.11 — завершение приватной публикации

- Создан приватный Bage340/telegram-craft-hunter, коммиты отправлены в main.
- Оформлены6 исследовательских Issues с критериями, assignee, меткой и milestone v1.3.
- Первый GitHub Actions CI44024893249 прошёл: тесты, Ruff check/format, pip check.
- Повторная настройка локального Git credential helper теперь использует replace-all,
  что предотвращает ошибку multiple values и накопление дубликатов; проверено2 циклами.
- Дополнительных шагов Telegram/Portals от владельца не требуется.

## 2026-11-17 — реальные рынки и рабочий Desktop layout

- Собственный бесплатный Portals Partner key в DPAPI; подтверждённые read-only config/ask/bid/purchase.
- Исправлены live schema: offers/scope-object, входной action_types=buy; scope-aware bid matching.
- Paper pipeline/outbox/ForumRouter, строгая свежесть/fees/route/demand; реальные20 ask дали accepted0.
- Официальная проверка3 текущих рыночных slug/model/backdrop:4 MTProto-чтения.
- Tonnel public replay adapter: исторические события отдельно от текущих цен; MRKT явно unavailable.
- 100 реальных визуальных комбинаций/84 thumbnails, предрасчёт/lookup; без калибровки UNKNOWN.
- Перенос существующего проекта в desktop1_working/2_github/3_run; единый data и совместимые junctions.
- Отдельный wheel runtime, проверенные start/status/stop/restart, bounded monitor65s и market smoke.
- Allowlisted source export, реальные secret checks, manifest hardening по независимому review.
- Локальная Git-история, русские task templates, CI и private-only publish script; remote ждёт GitHub login.
- 488 offline tests PASS после новых регрессий; источник внешних границ и no-go сохранён в отчёте.

## 2026-11-16 — этап по MASTER_PLAN v1.3

- Отдельный @Craft_Hunter_bot, проверка getMe, current-user DPAPI; личный тест доставлен.
- Durable forum routing, три темы, owner-only ControlPanel, phone /connect flow.
- Полный цикл polling >=30s, отдельные gate/attribute intervals, bridge настроек панели.
- Исправлен пропуск цикла для ещё не наступившего срока повторного чтения.
- Owner audit: direct 0/16; profile 100/100 у одного канала, без подтверждённого DM.
- Нормализованный owner resolver и исключительно локальные offer descriptors.
- Read-only рыночные контракты/CLI/кэш, Decimal paper economics, явные unavailable.
- Номера, offline OKLab palettes, lookup и доказательные T1/T2/T3 без придуманных премий.
- Новые регрессионные и интеграционные тесты; фактические ограничения в STAGE_13_REPORT.
- Исправлена прежняя ошибочная атрибуция уведомительного бота; сторонний бот исключён.

### Исправление подключения группы

- Подтверждена причина отказа: basic group, forum off, bot member, остановившийся bounded handler.
- Basic group больше не игнорируется молча; добавлен regression test.
- С отдельного разрешения группа преобразована и настроена; три доставки подтверждены.
- Реальный restart setup без дублей; owner /settings доставил рабочую панель.
- Командный обработчик вынесен в скрытый временный процесс на четыре часа.

Обработчик команд использует официальный Bot API long polling, независимо от
полного gift polling >=30s. Живая кнопка 30s подтвердилась за 2,305s (n=1).
Последний полный запуск: 339 tests PASS, Ruff/pip check PASS. Текущий временный
процесс команд автоматически завершится в 01:40 МСК 17.11.2026.
