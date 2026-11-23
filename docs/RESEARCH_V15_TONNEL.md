# Tonnel v1.5: публичные события, история и границы подключения

Проверка HOME-PC 23.11.2026, 11:01–11:04 UTC. Изолированная временная browser-сессия Playwright CLI `v15-tonnel`; собственные/чужие профили, Telegram login/initData, cookies/token extraction, Telegram user-client и финансовые методы не использовались. После первого HTTP403 официального market UI браузер закрыт. Код приложения не изменён. Новое задание v1.5 (flipping PAPER / craft PAUSED) имеет приоритет над старым craft priority17.11 в AGENTS.md.

## Проверенный результат

| Возможность | Статус | Что действительно проверено |
|---|---|---|
| Public replay completed sales | HISTORY_ONLY / READ_ONLY | 18 REST200 всего: 16 sale pages + по одной странице listing/offer; sale.completed7997, replay до terminal page |
| Live event stream | READ_ONLY | WSS открылся без авторизации; 35.005s:4 события, errors0; gift.indexed3, auction.created1; новых sales/listing/buy_offer в этом коротком окне0 |
| Текущие executable asks/bids/depth | UNVERIFIED | Начальные listing/offer replay — исторические; события без начального актуального snapshot не доказывают существование лота сейчас |
| Official market UI / detail | ACCESS_BLOCKED | https://market.tonnel.network/ HTTP403 Cloudflare challenge, 11:04:05UTC; без обхода, браузер закрыт |
| Canonical Telegram slug / exact listing URL / exact photo | UNVERIFIED | Этих полей нет в проверенном PublicGift/event schema; не генерировать URL из guessed gift_name/gift_id |
| Полные fees / executable FX / transfer route | UNVERIFIED | Public event contract не даёт полной fee schedule либо fee-inclusive basis обычной sale.price |
| 14/30d backfill | UNAVAILABLE | Документировано7d retention; собственной непрерывной14/30d истории здесь нет |
| Automated purchase / balance | NO_APPROVED_API / manual_buy_only | Public stream строго read-only; подтверждённый санкционированный buy/balance контракт не установлен; PAPER не снимает этот блокер |

### Измеренная история

16 запросов `GET /api/marketplace/events?types=sale.completed&limit=500`, далее точный `after=nextAfter`. После первой страницы пауза между последовательными страницами >=1.1s; это pagination одного refresh, не polling цикла. Достигнут конец:15 страниц по500 + последняя497 = **7997 завершённых sales**.

- Первая запись: `2026-11-16T11:02:59.496Z`.
- Последняя запись: `2026-11-23T11:00:32.741Z`.
- Последовательная пагинация11:02:18.540–11:02:40.619UTC; начальная страница11:01:45.436UTC.
- В additional pages2–16:7497 unique eventId; TON7452, TONNEL32, USDT13. В первой500 такжеTON иTONNEL, но отдельные currency counts не сохранялись. Поэтому полные totals по валютам для7997 здесь не объявлены.
- Это полный доступный replay-to-tail для указанного фильтра в данном наблюдении, **не гарантия глобальной полноты рынка**, не атомарный snapshot и не7997 comparable sales для одного gift.
- 7d:7997 наблюдаемых market-wide records в доступном окне; применять `occurredAt` и дополнительно точный cutoff на момент расчёта. TTL может удалять записи немного позднее7d.
- 14d /30d: **нет полного покрытия / нет данных за полный период**. Те же7997 могут технически лежать внутри14/30d, но представлять их как полные14/30d статистики запрещено.
- Mean/median по всем7997 не считались: разные коллекции/traits/assets не сопоставимы. Для конкретной карточки нужны отдельные same-collection/traits/native-currency группы, coverage и n.

Исследовательский summary `v15-tonnel-sales-pagination-2026-11-23.txt` сохраняет `next_after` предыдущей полной страницы: в bounded исследовательском JS выход сделан до обновления cursor последней страницы. **Этот summary-cursor не является checkpoint для production ingestion.** В воспроизводимом исследовательском JS порядок присваивания cursor исправлен после сохранения исходного evidence; повторный сетевой scan ради этого не запускался. Application adapter не менялся; у него next_after проверяется по последнему eventId страницы. Чтобы продолжить ingestion, нужен transactional cursor от реально обработанной terminal page.

## Происхождение и официальное разрешение

Первичная цепочка: [официальный канал Tonnel](https://t.me/s/tonnel_en?before=2144) / [пост2134](https://t.me/tonnel_en/2134) публикует бесплатный fair-usage event API и ссылается на [MARKETPLACE_EVENTS.md](https://gifts.coffin.meme/MARKETPLACE_EVENTS.md). Документ успешно скачан обычной навигацией браузера; локальная копия `data/secure-discovery/v15-tonnel-public-contract-2026-11-23.md`. HTTP status скачивания CLI отдельно не вывел; не путать это с18 явно зафиксированными REST200.

Контракт разрешает анонимное получение публичных marketplace events: `wss://gifts.coffin.meme/api/marketplace/ws`, `GET https://gifts.coffin.meme/api/marketplace/events`; auth и client WS messages не требуются. Replay limit1..500/default100,120requests/min/IP, retention7d TTL. Это основание для узкого public read-only consumer; оно не доказывает разрешение закрытого frontend API, покупок или массового index/scraping других страниц. Полные отдельные marketplace Terms/API trading agreement в этой проверке не установлены.

[tonnel.netlify.app](https://tonnel.netlify.app/) прямо объявляет независимость от Tonnel, демонстрационную simulated tape и illustrative gift grid. Это полезная ссылка на тот же event contract, **не официальный источник provenance/current quotes**. Его утверждения об on-chain природе всех upgrades/sales и описания traits не приняты как факты о Telegram. Визуальные числа этого сайта не использованы.

## Точная схема и семантика

Envelope: `eventId:string`, `version:1`, `type`, `occurredAt:ISO8601UTC`, `data`. Replay envelope: `status='success'`, `events`, `nextAfter`.

PublicGift ровно в наблюдаемом subset: `gift_id:int`, `gift_num:int`, `gift_name:string`, `model:string`, `backdrop:string`, `symbol:string`. `gift_id` — native public gift identifier источника, не доказанный Telegram unique ID и не пользователь. `gift_num`/gift_name не дают права угадать canonical slug. Sale payload: `gift`, `price:number`, `asset:string`, `source` (`LISTING`/`DUTCH`/`BUY_OFFER`/`AUCTION` по документу). Факт sale идентифицируется eventId; отдельного sale_id/tx hash в обычном sale payload нет.

`sale.completed` — канонический completed trade. Auction дополнительно выдаёт `auction.finished`; складывать оба нельзя. Barter `trade.completed`, premarket, rent/lease не смешивать с обычной продажей одного gift. Cross-market dedup нельзя строить только на gift_id+price+time: повторная продажа того же gift возможна; общего trade ID между площадками не установлено.

`listing.created` и `listing.price_changed` дают историю ask; `buy_offer.created` — **индивидуальные** direct offers, не collection orders. Нет current status, offer expiry/depth, owner/self-trade, transfer/unlock, точной fee quote. Dutch цены меняются по отдельной кривой и не равны начальной цене события. Восстановление всех lifecycle events за7d без initial snapshot всё равно пропускает активные лоты/ордера, созданные до retention boundary. Для executable source необходим официальный current snapshot/detail и повторная проверка перед preflight.

Наблюдаемые trait display strings неоднородны: в первой sale `UFC Octagon`, а в listing того же gift `UFC Octagon (3%)`; backdrop/symbol включают проценты. Нельзя слепо объявлять сырые строки canonical cross-market attributes. Сохранять raw, отдельно каноническое значение только после проверенного сопоставления; неизвестные rarities не выдумывать.

Assets реально встречаютсяTON,TONNEL,USDT. JSON decimal number хранить через Decimal-preserving parse; float не источник точной денежной арифметики. Native asset не заменятьGRAM/Stars, TONNEL не считатьTON. Нет подтверждённого исполнимого FX.

### Часы и свежесть

Отдельный handshake: local start11:04:03.163Z, received11:04:03.452Z, `serverTime=11:04:29.409Z`; server minus local **25957ms**, handshake RTT289ms. Это разница часов источника и машины, а не измеренная торговая задержка. Во время35s stream некоторые occurredAt обгоняли локальные часы. Точное место неверных часов здесь не установлено; Windows time settings не менялись.

Существующий `_occurred_at` отвергает future timestamp. Поэтому применение его к только что пришедшему WS событию может дать schema_error из-за clock skew. Не подменять source time received time. Рекомендация: явно CLOCK_SKEW/временный quarantine, сохранять обе временные метки и повторно проверять; политика допустимого skew должна быть видимой. Нельзя молча объявлять такие записи свежими или ослаблять fail-closed profitability.

## Комиссии и законная покупка

[Официальный пост2249](https://t.me/tonnel_en/2249) ранее зафиксирован в docs/RESEARCH_MARKET_FOLLOWUP.md с датой27.09.2026:0.5%=0.25%protocol+0.25%referral. Это историческое публичное заявление, **не runtime fee quote этой серии**; payer/скидки/route costs не подтверждены. [Пост1710](https://t.me/tonnel_en/1710) и [1711](https://t.me/tonnel_en/1711) содержат старые условные gift-return fees и free-transfer threshold. Хардкод0.1/0.25 или перенос ставки на все маршруты неприемлем.

Официальный manual entrypoint — [Tonnel Marketplace](https://t.me/tonnel_network_bot/gifts). Это общая mini-app ссылка, **не точная ссылка текущего лота**. Точного lot link в этой проверке нет; в карточке нельзя выдавать эту ссылку за exact listing.

Для future LIVE требуются отдельно подтверждённые: официальное разрешение автоматизации и contract/method version; собственная штатная авторизация; точный listing/detail/preflight; native balance/funding route; buyer/seller/offer/gift-return/money-withdraw/network fees; nonce/idempotency/reconciliation. Публичный поток не авторизует ни одну write operation. Неофициальные wrappers и reverse-engineered authenticated calls не заменяют официальное разрешение.

Отдельные старые [официальные сообщения](https://t.me/s/tonnel_en/969) описывают marketplace balance и buy orders, но не устанавливают текущий approved third-party balance/buy API. Deposit address, memo, договор, fee-inclusive quote и привязкаTON Connect к конкретной покупке **не проверены**. Connecting wallet не означает, что каждая gift purchase — on-chain; никаких seed/private keys/подписей/пополнений не запрашивалось. До официального контракта адаптер `manual_buy_only`, PAPER preflight возвращает конкретные missing capabilities; financial POST=0.

## Архитектура, reuse и рекомендации планировщику

Python>=3.12, текущий проект pin Telethon1.45.0; Playwright optional1.62.0; pytest9.2.0/Ruff0.17.5. Никакой новый пакет для проверки не устанавливался. Primary browser owner — Playwright CLI, одна именованная временная сессия.

- `src/craft_hunter/tonnel_market.py:TonnelEventAdapter`: уже строгий одностраничный replay reader, caller-owned cursor, trade completed; historical asks/bids status+depth0, fees unavailable. Reuse parser/evidence checks, не писать второй loose parser.
- `src/craft_hunter/markets.py:Quote/FeeSchedule/MarketSnapshot/MarketAdapter/MarketCache/paper_profit`: существующий контракт и fail-closed экономика. `MarketCache` persistent key refresh>=30s + общий1s market gate; не выставлять replay quotes executable.
- `markets.py:TonnelAdapter` остаётся stub с устаревшим reason `event_schema_unverified`: event schema уже проверена; точнее current_snapshot_unverified / public_events_only.
- `src/craft_hunter/browser_market.py:BrowserGet` и `market_read.py:validate_read_url/public_get` **Portals-only**, не использовать для Tonnel расширением общего произвольного GET/POST. Нужен отдельный узкий transport allowlist ровно public replay/WSS, без токенов.
- `TonnelEventAdapter` сейчас находится только в модуле и tests; `rg` не показал production consumer. Наличие класса не равно активному подключению.
- Новый durable consumer: transaction events(eventId unique)+cursor, parse JSON Decimal, stream buffer → replay recovery → dedup → atomic cursor; backoff+jitter; bounded queues, ping/pong30s, close1013 recovery; expired cursor400 означает retention gap и coverage reset, не бессрочное восстановление.
- Сохранять общий market capability status отдельно от доступности функции. История7d и live events реально работают; текущий стакан/карточка/прямой lot URL/buy API пока недоступны.14/30d требуют собственного непрерывного накопления и маркировки реального coverage после рестартов/пропусков.
- Необходимые official facts после снятия внешнего блокера: snapshot+lot lifecycle, canonical slug/photo/deeplink, full fee config, approved buy/balance access. Не обещать полное three-market executable coverage на основании этого исследования.

## Проверки и локальные доказательства

`python -m pytest tests/test_tonnel_market.py -q`: **24passed in0.09s**. Проверяют canonical sale-only, historical depth0, schema/cursor/time rejection, invalid numeric/currency, conflicting duplicate eventId,1page GET-only, HTTP400/403,30s cache gate, safe transport errors. Это offline adapter tests, не full-suite/long-runtime acceptance.

Локальные evidence (не публиковать автоматически вместе с source export):

- `data/secure-discovery/v15-tonnel-public-contract-2026-11-23.md`
- `data/secure-discovery/v15-tonnel-sale-probe-2026-11-23.txt`
- `data/secure-discovery/v15-tonnel-sales-pagination-2026-11-23.txt`
- `data/secure-discovery/v15-tonnel-asks-bids-ws-2026-11-23.txt`
- `data/secure-discovery/v15-tonnel-clock-check-2026-11-23.txt`
- `data/secure-discovery/v15-tonnel-current-ui-2026-11-23.txt`
- Воспроизводимые bounded public-only research JS `v15-tonnel-sales-pagination.js`, `v15-tonnel-asks-bids-ws.js` в той же папке; это evidence scripts, не production ingestion/checkpoints.

Новых real purchases0, financial POST0, manual support messages0; токены/DPAPI/SQLite/Telegram sessions не открывались и не менялись.
