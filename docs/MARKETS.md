# Read-only рынки: проверка 16 ноября 2026

**Дополнение17.11:** [новое primary-source исследование MRKT/Tonnel](RESEARCH_MARKET_FOLLOWUP.md).
После приёма обращения поддержка MRKT17.11 отказала личному проекту: API для
личного использования приостановлен, рассматриваются публичные проекты от5000
подписчиков. Ключа нет. Подробный итог: [SECOND_TASK_FINAL_REPORT](SECOND_TASK_FINAL_REPORT.md).

**Обновление 17.11:** разделы ниже сохранены как прежний результат до входа.
Теперь собственный бесплатный ключ Portals сохранён в DPAPI: config/ask20/bid20/
purchase20 HTTP200. Текущий кандидат основного источника — Portals, но полнота
комиссий/исполняемость не приняты и сравнительная ликвидность не доказана.
[Актуальные результаты](STAGE_13_COMPLETION.md), [Tonnel replay](TONNEL_LIVE.md).
MRKT остаётся unavailable. Новые серии не используют старые403 как успешные quotes.

Исследование выполнено отдельно от MTProto и уведомлений. Авторизации на рынках,
получения mini-app handshake, извлечения токенов и финансовых вызовов не было.
Старый бот другого проекта и его конфигурация не использовались.

## Вывод и выбор источника

**Основной ценовой источник пока не принят.** Portals — наиболее обоснованный
кандидат для следующей проверки: есть официальный бесплатный Partner API,
документированные asks, collection bids, completed purchases и комиссии.
Однако живых котировок в этом испытании не получено. Ликвидность и доступность
конкретного подарка не измерены. Поэтому MRKT нельзя автоматически считать
основным источником, а рекламный floor — исполняемой ценой продажи.

| Рынок | Подтверждено первичными источниками | Реальный доступ в этой серии | Решение |
|---|---|---|---|
| Portals | Partner REST API, бесплатный план 1 req/s, пользовательский ключ; asks/bids/activity/config | Публичный GET без ключа остановлен HTTP 403 / edge 1010 | Адаптер может быть подготовлен по контракту; котировки недоступны |
| Tonnel | Официально объявлен бесплатный market event API с fair usage; сайт показывает protocol/referral fees | Документ и bounded events GET остановлены HTTP 403 / 1010 | Не включать непроверенный парсер feed автоматически |
| MRKT | Официальный канал и публичное приложение существуют; проверенной официальной спецификации API здесь нет | Contest collections GET остановлен HTTP 403 / 1010 | Не включать угаданные endpoints и не получать initData |

Канал Tonnel отдельно рекламирует **платный MCP**, примерно 0.002 TON за сообщение.
Он не использовался и не является бесплатным event API. См. [официальное объявление
MCP](https://t.me/s/tonnel_en?before=2246) и [объявление бесплатного event API](https://t.me/tonnel_en/2134).

## Portals: воспроизводимый официальный контракт

[Partner API](https://docs.portals.tg/developers/api/) имеет base
`https://portal-market.com/partners`; каждый запрос требует заголовок
`Authorization: partners <key>`. Пользователь сам получает ключ в mini-app:
профиль → Partner API. Free plan — 1 запрос/с; это общий лимит методов аккаунта.
Платные планы не нужны для прототипа. Данные сумм — decimal strings. Ответы 429
нужно учитывать вместе с `X-RateLimit-Limit/Remaining/Reset`. Другие user ID API не
раскрывает. Ни один write endpoint не нужен read-only модулю.

### Asks

[GET `/partners/nfts/search`](https://docs.portals.tg/developers/api/get-nfts-search):
`collection_id` — UUID площадки, `status=listed`, `sort_by=price asc`, `limit`,
`offset`; доступны фильтры моделей/фонов/символов. Ответ содержит `results` и
`total_count`. В элементе: `id`, `collection_id`, `name`,
`external_collection_number`, `price`, `status`, `listed_at`, `attributes`,
`tg_id`, `unlocks_at`. `price` — строка **GRAM**, `listed_at/unlocks_at` — ISO time.
`tg_id` может быть slug **или owned-gift ID**: формат требуется проверить.
`floor_price` — floor коллекции, а не bid и не персональная оценка редкого подарка.
Только `status=listed` и валидная положительная цена дают ask-кандидат.

### Bids

[GET `/partners/collection-offers/{collection_id}/all`](https://docs.portals.tg/developers/api/get-collection-offers-collection-id-all):
`limit` default 20/max 100, `scope=broad|trait`. Документирован ответ-массив групп с
`offers` и `total_count`. Offer: `id`, `collection_id`, `amount` (decimal GRAM),
`created_at`, `updated_at`, `expires_at` (nullable), `status`, `scope`,
`max_nfts`, `current_nfts`. Оставшаяся глубина — `max_nfts-current_nfts`.
В расчёт допускается только pending, неистёкший, не собственный и подходящий
по collection/trait scope bid с положительной глубиной. Коллекционный bid
не означает пригодность любого NFT. `sender_id` доступен лишь для владельца ключа.

### Исполненные сделки

[GET `/partners/market/actions/`](https://docs.portals.tg/developers/api/get-market-actions):
`action_types=purchase`, `collection_id`, `limit=1..20`, `offset=0..700`;
`period=seven_days|fourteen_days|one_month`. Ответ `actions`: `type`, `amount`
(decimal GRAM), `created_at` (RFC3339), `nft`; могут присутствовать `offer_id`,
`old_price`. Listing/offer/price_update/delist нельзя считать purchase.
`sort_by=price asc` не поддерживается (422); ошибка feed может быть
503 `MARKET_FEED_UNAVAILABLE`. Наличие истории не гарантирует текущего bid.

### Комиссии и валюта

[GET `/partners/market/config`](https://docs.portals.tg/developers/api/get-market-config)
возвращает `commission` — строковую **долю** цены, удерживаемую у продавца,
`cooldown`, `deposit_wallet`, `rub_course`, `usd_course`, `user_cashback`.
Не интерпретировать `commission=0.02` как 0.02 процента.

[Таблица fees](https://docs.portals.tg/marketplace/fees) на дату чтения:

| Операция | Указано документацией | Граница |
|---|---|---|
| Продажа | 2% с продавца | Отдельные коллекции освобождены; проверять runtime config/исключения |
| Покупка listing | Покупатель платит listing price | Не прибавлять seller fee повторно |
| Создание/изменение offer | 0.01 GRAM; collection offer — за предмет | Невозвратно даже при отмене; в read-only режиме не вызывается |
| Вывод подарка | 0.35 GRAM/предмет | Отдельно от вывода денег |
| Внутренняя отправка/ввод подарка | Без комиссии | Не доказывает бесплатность межплощадочного маршрута |
| Ввод/вывод GRAM | Комиссия сети TON | Точная сумма не получена; unknown, не ноль |

Fiat checkout добавляет markup/provider fee и временный запрет передачи;
он исключён из немедленного paper-arbitrage. Cashback/referrals сейчас paused —
не прибавлять ожидаемый cashback к P&L.

В [балансе](https://docs.portals.tg/getting-started/your-balance) и
[депозитах/выводах](https://docs.portals.tg/getting-started/deposits-and-withdrawals)
официально написано **GRAM** и TON blockchain. Некоторые API descriptions
сохраняют название TON. Подтверждения единицы/идентичности ticker в реальном
ответе не получено: модуль должен сохранить исходную валюту GRAM и блокировать
сравнение с TON/XTR без отдельного подтверждения совместимости. Stars автоматически
в TON/GRAM не пересчитываются.

## Tonnel

Первичный [пост 2134](https://t.me/tonnel_en/2134), читаемый в
[контексте канала](https://t.me/s/tonnel_en?before=2144), ссылается на
`https://gifts.coffin.meme/MARKETPLACE_EVENTS.md` как на бесплатный fair-usage
market event API. Веб-инструмент не смог разобрать его content-type
`application/octet-stream`; локальный GET получил 403/1010. Поэтому schema,
лимиты, retention и timestamp feed **не подтверждены первичным документом**.
Предполагаемые websocket/replay paths не являются разрешённым контрактом адаптера.
Рыночные события в любом случае не равны глобальным craft events Telegram.

[Сайт](https://market.tonnel.network/) показывает 0.25% protocol и 0.25% referral.
Старые [официальные объявления](https://t.me/s/tonnel_en/2115) говорили 0% + 0.5%.
Сторона удержания и все текущие transfer/withdraw/network/offer расходы не
проверены. Их нельзя безусловно заменить ни на 0%, ни на одну старую ставку.
Полная fee schedule остаётся unknown, точный P&L заблокирован.

## MRKT

Проверен [официальный канал](https://t.me/s/official_mrkt). Официальная свободная
спецификация ask/bid/trade API с условиями использования в этой серии не
установлена. Поиском найдены неофициальные описания `api.tgmrkt.io` и
`contest.tgmrkt.io`; они не дают основания включать неподтверждённые методы.
Один bounded read contest collections без ключа дал 403/1010. Не выполнялись
POST auth, RequestAppWebView, перехват handshake и чтение существующих токенов.
SEO-сайты с обещанием 0% не приняты за официальный fee schedule. Marketplace,
buyer markup, gift withdraw, денежный withdraw и network fees — unknown.

## Реальные bounded HTTP-пробы

HOME-PC, 2026-11-16, Python urllib, без Authorization и cookies. Время — локальный
wall RTT одного запроса; это **отказ edge**, не задержка получения котировок.

| GET | HTTP | Тело отказа | RTT |
|---|---:|---|---:|
| `https://portal-market.com/partners/market/config` | 403 | `error code: 1010` | 209.2 ms |
| `https://gifts.coffin.meme/api/marketplace/events?limit=1` | 403 | `error code: 1010` | 137.7 ms |
| `https://contest.tgmrkt.io/contest/v1/gifts-collections` | 403 | `error code: 1010` | 140.7 ms |
| `https://gifts.coffin.meme/MARKETPLACE_EVENTS.md` | 403 | `error code: 1010` | 163.7 ms |

Официальные страницы Portals прочитаны веб-инструментом; это не live market API
ответы. Edge403 не доказывает, что API отклоняет корректный ключ, и не следует
ошибочно подписывать его `auth_required` вместо `access_blocked`. Обход защиты,
fingerprint spoofing и повторный массовый polling не выполнялись.

## Контракт для реализации и приёмки

- Независимые adapters: каждый отключён/недоступен до подтверждения его read
  transport; никакого универсального guessed JSON parser.
- Единая quote: market, collection/slug/attributes, side ask/bid/trade,
  Decimal price, source currency, observed_at, source_at (nullable), depth,
  status, source evidence, source confidence, fee schedule и unknown reasons.
- Цена запроса и timestamp источника различаются. Missing timestamp не
  превращается во время сделки; пустой ответ и network/schema error различаются.
- SQLite quote/cache: default refresh >=30s; повторный запуск и конкурентные
  запросы не должны обходить период. Неудачная попытка также ограничена по частоте.
  Старый кэш можно показывать с stale, но нельзя выдавать за свежий executable bid.
- Paper-profit требует matching gift/traits, актуальные ask и bid/depth,
  подтверждённый маршрут/transfer unlock, одну валюту либо проверенный FX,
  известные buyer/seller/transfer/delivery/withdraw/network/slippage/other costs.
  Отсутствующие комиссии и недоступный bid блокируют точный profit/ROI.
- Snapshot profit условен даже при полном входе: между buy и sell bid может
  исчезнуть. Название «исполняемость» здесь означает проверку предпосылок,
  а не гарантию атомарной сделки.

Следующая ограниченная приёмка: пользовательский **официальный Portals Partner
key** с выбранным бесплатным планом, успешные GET config/search/offers/purchase
history; затем проверка одного межплощадочного маршрута и его расходов. Получение
ключа не поручено этому исследованию. До этого precise-profit signals должны
возвращать понятные причины отказа. Торговые/финансовые действия отключены.
