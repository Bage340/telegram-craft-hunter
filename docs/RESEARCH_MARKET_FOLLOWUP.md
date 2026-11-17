# MRKT / current Tonnel: первичные источники и границы доступа

**Последующее действие основного агента17.11:** через сохранённую собственную
Telegram-сессию официальному support bot отправлена заявка на бесплатный read-only
API: цель проекта, project volume0, Telegram contact; пройдена служебная форма.
Во вложении только реальный снимок публичного поста598, без сессий/ключей/кода.
После приёма обращения получен ответ поддержки17.11: выдача API для личного
использования приостановлена; рассматриваются активные публичные проекты с
аудиторией от5000 подписчиков. Наш доступ не предоставлен, ключ не получен.
Это актуальный результат собственной заявки, а не публичная гарантия условий
для всех заявителей. Полный ответ сохранён только локально в DPAPI.
Ниже — исходный research snapshot,
когда исследователь не выполнял авторизацию или переписку.

Проверка 17.11.2026. Это дополнение к MARKETS.md, TONNEL_LIVE.md и
STAGE_13_COMPLETION.md. Старые replay-пробы не повторялись. Пользовательские
Telegram-сессии, vault, ключи и приватные логи исследователь не открывал.
Авторизации, API POST, торговых операций и обращений в поддержку не выполнял.

## Результат

Официальный MRKT Gifts frontend найден, методы чтения и часть схем извлечены
из публичного кода. **Это frontend contract, а не принятый Partner API и не
проверенные live quotes.** Публичный анонс06.03 описывает бесплатный API после
рассмотрения; более свежий ответ поддержки17.11 ограничивает доступ публичными
проектами от5000 подписчиков и исключает личные заявки. Точный утверждённый
режим автоматизации для нашего проекта не установлен.
Current ask/bid/depth Tonnel по-прежнему не принят: публичный frontend вернул
403 в обычном Chrome. Реплей не переименовывается в стакан.

## Проверенные официальные приложения

| Рынок | Первичный источник | Bot / shortname |
|---|---|---|
| MRKT | [Официальный пост 1036](https://t.me/official_mrkt/1036), 16.11.2026 13:18:21 UTC, ссылка в публичном HTML канала | [@mrkt/app](https://t.me/mrkt/app), bot `mrkt`, shortname `app` |
| MRKT, прежняя ссылка | [Официальный канал, прежние посты](https://t.me/s/official_mrkt?before=783) | [@main_mrkt_bot/app](https://t.me/main_mrkt_bot/app); другой username, идентичность bot ID здесь не проверялась |
| Tonnel | [Официальный канал](https://t.me/s/tonnel_en), ссылка Tonnel Marketplace; также [пост 1710](https://t.me/tonnel_en/1710) | [@tonnel_network_bot/gifts](https://t.me/tonnel_network_bot/gifts), shortname `gifts` |

Root отдельно сообщил о проверке официальных bot aliases и безопасного origin
через собственный read-only RequestAppWebView: MRKT
`https://cdn.tgmrkt.io/index.html`, Tonnel `https://market.tonnel.network/`.
Исследователь получил только эти origin/path без query и независимо прочитал
MRKT index/config/assets публичными GET. Telegram handshake исследователю не
передавался; URL с initData не посещался.

## MRKT: официальный API действительно существует, доступ по заявке

[Пост 598](https://t.me/official_mrkt/598), **06.03.2026 12:09:30 UTC**:
API предоставляется бесплатно после рассмотрения запроса через официальный
`@mrkt_help_service_bot`; заявлен срок рассмотрения в пределах недели.
В заявке просят Telegram contact, цель использования, подробное описание/
ссылку на проект и торговый объём. Проверено публичным поиском канала
[`q=API`](https://t.me/s/official_mrkt?q=API), HTTP200 обычным Chrome.

Не установлены публичные rate limits, approved read-only scope, стабильность
версий, формат партнёрского ключа и официальное разрешение длительного polling
frontend API. Бесплатность не означает доступ без аутентификации или одобрения.
На момент этого исходного public-only исследования поддержке ничего не отправлялось.
Последующая разрешённая заявка и актуальный отказ личному проекту описаны выше.
Остальные модули не зависят от одобрения MRKT.

## MRKT Gifts: точные публичные frontend contracts

Проверенные static sources, HTTP200, JavaScript **не исполнялся**:

- [index.html](https://cdn.tgmrkt.io/index.html).
- [config.js](https://cdn.tgmrkt.io/config.js): `RELEASE_VERSION='53184'`,
  `API_URL='api.tgmrkt.io'`, `WS_URL='ws.tgmrkt.io'`.
- [app-shared-DHB19cVL.js](https://cdn.tgmrkt.io/js/app-shared-DHB19cVL.js).
- [auth-preflight-BlhmXOCo.js](https://cdn.tgmrkt.io/js/auth-preflight-BlhmXOCo.js),
  [preflight-Dz1yCar4.js](https://cdn.tgmrkt.io/js/preflight-Dz1yCar4.js).
- [orders.queries-D21cdooq.js](https://cdn.tgmrkt.io/js/orders.queries-D21cdooq.js),
  [orders-DCwE3tO5.js](https://cdn.tgmrkt.io/js/orders-DCwE3tO5.js),
  [isOrderFinished-BtfnTtAN.js](https://cdn.tgmrkt.io/js/isOrderFinished-BtfnTtAN.js),
  [FeedEvent-Cfvmlr5_.js](https://cdn.tgmrkt.io/js/FeedEvent-Cfvmlr5_.js).

Base URL в текущей конфигурации: `https://api.tgmrkt.io`.
Штатный frontend делает POST `/api/v1/auth` с `{data: Telegram.WebApp.initData,
appId:null}` и optional `photo`; из ответа берёт `token`. Последующие HTTP
запросы получают `Authorization: <raw token>`, **без** префикса Bearer.
Axios настроен с `withCredentials:true`. Websocket использует отдельные
Bearer/auth-token параметры, их нельзя переносить на HTTP по аналогии.
Никакая авторизация или использование опубликованных fallback-значений не
проводились. Предмет утверждённого API-доступа по посту 598 остаётся отдельным
от пользовательской авторизации mini-app.

| Чтение по frontend-коду | Метод и точный path | Установленный формат |
|---|---|---|
| Текущие listings | **POST** `/api/v1/gifts/saling` | Body `{count,cursor,...filters}`; default count20/cursor empty string. Ответ содержит `gifts`; frontend исключает локально недавно проданные ID. Типы/обязательность всех полей ответа не доказаны |
| Один gift | GET `/api/v1/gifts/gift/{id}` | Возвращается `response.data`; полноценного schema validator в исследованном участке нет |
| Item offers | GET `/api/v1/offers/by-gift/{id}` | Query `count=20`, optional `cursor`; возвращается data, строгая envelope schema не принята |
| Public buy orders | **POST** `/api/v1/orders` | Body `{...filters,cursor,count}`; response `orders`, `cursor`; frontend продолжает страницу, если orders.length>=20 |
| Top подходящего scope | **POST** `/api/v1/orders/top` | Body передаётся из фильтров; наличие метода не доказывает исполнимую цену для конкретного gift |
| Collection tops | GET `/api/v1/orders/all-collection-top` | Метод определён в frontend; live JSON в этой серии не получен |
| Market history | **POST** `/api/v1/feed` | Body `{count:20,cursor,...filters}`; response `items`, `cursor`; UI читает `type`, `date`, `amount`, `gift` |
| Коллекции | GET `/api/v1/gifts/collections` | Возвращается data; это не доказательство bid/depth |
| Общие настройки | GET `/api/v1/configs` | Имена настроек установлены из frontend; реальные значения не получены |
| Статус льгот вывода | GET `/api/v1/gifts/special-gift-benefit` | Схема ниже; user-specific, в этой серии не вызывался |

Наличие read POST требует отдельного allowlist транспорта по методу/path и body.
Существующий GET-only `BrowserGet` эти POST не поддерживает. Нельзя открывать
произвольные POST ради совместимости: в том же bundle есть финансовые методы.

Listings filters из текущего default: `collectionNames/modelNames/backdropNames/
symbolNames` — массивы; `minPrice/maxPrice/number/isPremarket/isNew/luckyBuy/
luckybuyCashback/giftType/craftable/isCrafted/tgCanBeCraftedFrom/removeSelfSales/
isTransferable/availableForStaking/forGame` — nullable значения default.
Дополнительно `ordering` (`None`, `Price`, `ModelRarity`, `BackgroundRarity`,
`SymbolRarity`, `Number`), `lowToHigh`, nullable `query`.
Это default shapes, не подтверждённые ограничения сервера.

Order filters: массивы `collectionNames/modelNames/backdropNames/symbolNames`,
nullable `minPrice/maxPrice/availableForStaking`, pagination/sort.
UI использует у order `collectionName`, `collectionTitle`, `backdropName`,
`isMine`, `totalQuantity`, `completedQuantity`, `finishedAt`, `endAt`,
**`priceMinNanoTONs`, `priceMaxNanoTONs`**. Remaining depth кандидат равен
totalQuantity-completedQuantity, но нужно валидировать целочисленные границы.
Frontend считает order завершённым при completedQuantity==totalQuantity либо
now>finishedAt/endAt. Верхняя граница диапазона **не является доказанной ценой
немедленной продажи**. Необходимо знать matching traits, фактическую цену
исполнения, ownership/unlock и статус; lifecycle races также сохраняются.

Frontend formatter `formatNanotons` делит денежное значение на 10^9; order fields
явно названы NanoTONs. Gift listing использует `salePrice`. До реального JSON
нельзя утверждать, что тип `salePrice` — строго number/string, что он эквивалентен
offer amount, или что TON/GRAM других площадок можно автоматически объединить.
History enum включает `Sale`, `Listing`, `PremarketSale`, `PremarketListing`,
`ChangePrice`, `LuckyBuySale`, `LuckyBuy`, `Crafting`, `PlinkoWin`; только подтверждённый
тип завершённой сделки и соответствующий payload могут стать trade. `Crafting`
внутри marketplace feed не доказывает глобальный Telegram craft stream.

### Строгая схема статуса льгот на gift withdrawal

В shared frontend есть Zod validator (live response **не получен**):

| Поле | Проверка frontend |
|---|---|
| `serverUtcNow` | datetime string |
| `promoAvailable` | boolean |
| `tier` | `None` / `Unlisted` / `Listed` |
| `benefitPercent` | integer 0..100 |
| `standardFeeNanoTons`, `discountedFeeNanoTons` | safe nonnegative integer, преобразуемый в string, либо digits-only string |
| `userLimit`, `userUsed`, `userRemaining`, `availableDiscountedGifts` | integer >=0 |
| `userWindowStart`, `userWindowEnd` | datetime string либо null |
| `collections` | array `{collectionName:nonempty string, listed:qualification, unlisted:qualification}` |
| qualification | `{threshold:int>0, qualifiedCount:int>=0, totalInSection:int>=0, unlockAtUtc:datetime|null}` |

Frontend получает сырой text и оборачивает numeric JSON tokens этих двух fee
полей в строки **до JSON.parse**, сохраняя точность больших сумм. Python reader
может сохранять целые JSON числа точно; float для NanoTONs недопустим.
В frontend config также есть `ReturnGiftPrice`, `SalesFee`, `SalesFeeVip`,
`RegularGiftsSalesFee`, `OrderPriceNanoTONs`, `OfferPriceNanoTONs`,
`MinNanoTonsWithdraw`. Названия не доказывают значения или сторону удержания.
Unknown network/transfer/funds-withdraw costs не заменяются нулями.

## Первичные заявления о комиссиях, с датами

Даты прочитаны из `time datetime` публичного HTML Telegram, UTC. Это датированные
заявления, не живая персональная fee quote 17.11.2026.

| Источник | Дата UTC | Что подтверждено и граница |
|---|---|---|
| [MRKT 440](https://t.me/official_mrkt/440) | 05.11.2025 11:00:39 | Объявлена 0% commission для gifts/collections; не полный all-leg fee schedule |
| [MRKT 578](https://t.me/official_mrkt/578) | 09.02.2026 07:45:21 | Официально включена торговля crafted gifts с 0% trading fee |
| [MRKT 699](https://t.me/official_mrkt/699) | 06.05.2026 17:23:18 | Названа withdrawal fee0.17 TON; короткий пост не специфицирует все leg/условия |
| [MRKT 913](https://t.me/official_mrkt/913) | 25.09.2026 09:41:56 | Plush Pepe:50%/100% gift-withdraw discount при условиях хранения/listing, лимиты кампании; финальная fee пересчитывается перед подтверждением |
| [MRKT 937](https://t.me/official_mrkt/937) | 09.10.2026 17:11:15 | >=5 Lucky Lockets дают50% gift-withdraw discount после required period, в пределах campaign limits |
| [MRKT 948](https://t.me/official_mrkt/948) | 13.10.2026 14:44:03 | Resistance Dog: hold3→50%, list5→100%, required period/campaign limits |
| [Tonnel 2249](https://t.me/tonnel_en/2249) | 27.09.2026 14:13:57 | total0.5%=0.25% referral+0.25% protocol; payer, discounts и полный маршрут этим постом не доказаны |
| [Tonnel 1710](https://t.me/tonnel_en/1710) | 14.12.2025 11:54:20 | До5 gift returns/day по0.1 TON, далее standard0.25 TON; историческое условие |
| [Tonnel 1711](https://t.me/tonnel_en/1711) | 14.12.2025 11:59:49 | Free transfer to own account при purchased gift>16 TON и выключенном Internal Purchase; не бесплатный межплощадочный маршрут |

## Ограниченные публичные эксперименты

Изолированный новый Chrome context, установленный обычный channel Chrome,
существующий proxy сохранён, scripts disabled, service workers blocked.
Route разрешал только точный текущий GET; Cookie/Authorization удалялись.
Профили/чужие вкладки/storage/traces/screenshots не читались и не сохранялись.

- `https://market.tonnel.network/`: HTTP403, HTML6168 символов; static JS не
  получен. `https://gifts.coffin.meme/`: HTTP403, body564 символа. После отказов
  альтернативные обходные paths/fingerprints/proxies/challenge solvers не применялись.
- `https://cdn.tgmrkt.io/index.html`, config и перечисленные assets: HTTP200;
  код изучался как text, auth-preflight не исполнялся.
- Один анонимный GET строго известного frontend path
  `https://api.tgmrkt.io/api/v1/orders/all-collection-top`: navigation Error,
  HTTP status/JSON не получены. Это **не доказанный 401**, не auth_required и
  не успешный bid. Повторной серии запросов к нему не было.
- Публичные `t.me/s/official_mrkt?q=API`, `q=fee`, `q=withdraw`,
  `q=withdrawal%20fee` и контекст страниц Tonnel: HTTP200. Извлекались только
  публичные посты/ссылки/время. Поиск не доказывает полноту всех объявлений.

### Отдельный CS2 frontend

[MRKT771](https://t.me/official_mrkt/771) официально объявляет перенос
mrkt.xyz→mrkt.land. Публичный [mrkt.land/en](https://www.mrkt.land/en) и его Next
chunks доступны HTTP200, runtime API=`https://api.mrkt.land`, CDN=`https://cdn.mrkt.land`.
Найденные там `/api/v1/steam/*` и guest CAPTCHA/credentials flow относятся к
CS2 web frontend. Эти пути и цены **не подставлены** вместо MRKT Gifts API.
Ни CAPTCHA, ни соответствующие POST не выполнялись.

## Рекомендации для следующего этапа

1. MRKT остаётся unavailable для принятых live executable quotes до
   подтверждённого режима API-доступа и bounded чтений с настоящими ответами.
   Настоящие method/path уже найдены; guessed универсальный парсер не нужен.
2. Перед adapter принять схемы gifts/orders/offers/history/config, units,
   ограничения/TTL/rate limit и body allowlist. Оценочный диапазон order отделять
   от проверенной цены конкретного fill. Защищённый auth flow принадлежит root.
3. Reuse `Quote`, `FeeSchedule`, `MarketSnapshot`, `MarketCache`, `paper_profit`
   из `src/craft_hunter/markets.py`; сохранять persistent refresh>=30s и reasons.
   `BrowserGet` остаётся GET-only. Read POST может потребовать отдельный узкий
   transport; не расширять его до произвольных путей или исполнения frontend.
4. `TonnelEventAdapter` в `tonnel_market.py` уже читает публичный historical
   replay. Current source требует нового независимо проверенного контракта;
   tests/test_tonnel_market.py фиксирует historical/depth0 и fees_unavailable.
   Общий `TonnelAdapter.reason=event_schema_unverified` можно уточнить в отдельной
   правке: replay schema уже изучена, не принят именно current orderbook.
5. Fee discounts/runtime source полезнее устаревшей фиксированной withdrawal
   константы. Полная межплощадочная экономика, валюта, unlock и ownership остаются
   непроверенными. Комиссии из постов не превращать в полностью заполненный FeeSchedule.

Код не изменялся; pytest/lint для этой исследовательской заметки не запускались.
