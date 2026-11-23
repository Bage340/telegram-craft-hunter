# MRKT v1.5: фактический доступ, 23.11.2026

MRKT **не подключён к текущим Gifts-котировкам**. Итог: `NO_APPROVED_API` и
`UI_EMPTY`; в общей capability matrix — `ACCESS_BLOCKED` с причиной
`no_approved_api_and_empty_official_ui`. Здесь `ACCESS_BLOCKED` обозначает отсутствие
принятого способа доступа, **не новый HTTP403**: native shell вернул HTTP200.
PAPER, financial writes=0. Код приложения не изменялся.

## Что действительно проверено сейчас

| Проверка | Условия и факт | Граница |
|---|---|---|
| Официальный публичный entry | [@mrkt/app](https://t.me/mrkt/app) существует, Open App | Это ссылка на приложение, не конкретный лот |
| Browser | Playwright CLI, именованный `mrkt-v15-public`, обычный Chrome, временный профиль, без входа; [mrkt.land/en](https://www.mrkt.land/en) отобразился | CS2 homepage, `/en/skins/cs2`, `/orders`, `/feed`; Gifts-каталог не найден |
| Browser DOM | 1930 видимых символов; ссылка THE MRKT APP → `https://t.me/mrkt` | Маркетинговое упоминание Telegram gifts не является Gifts-стаканом |
| Browser Terms | Видимая кнопка Terms Of Service; обычный click не прошёл, пустой overlay перехватывает pointer events | Не использовались force-click, удаление overlay или обход; условия автоматизации Gifts не установлены |
| Native launch | 23.11, начало 11:03:18.831739 UTC; 1 ResolveUsername + 1 RequestAppWebView, bot `mrkt`, shortname `app`, `platform=tdesktop`, штатная непустая тема, `write_allowed=False` | Существующая собственная DPAPI-сессия; новый вход не выполнялся |
| Native Gifts frontend | Проверенный origin `https://cdn.tgmrkt.io/index.html`, возвращённый подписанный URL передан браузеру без изменения; Chrome headless, viewport1280×900; навигация0.355s, HTTP200, ещё15s наблюдения | Это диагностический launch в обычном Chrome, не доказательство полноценного native-host bridge |
| Native DOM | **0 видимых символов**, JS `Error`1, script elements5, canvas0; request failure codes0; наблюдённых401/403/429 нет | Причина JS-ошибки не установлена; не объявлять её auth/bridge ошибкой без доказательства |
| Публичные первоисточники | Три ограниченных GET: официальный канал `q=API`, `q=fee`, latest; все HTTP200 | Поиск не доказывает полноту истории или отсутствие иных правил |

Оба созданных браузера закрыты. После пустого DOM повторных native launch,
подмены platform/fingerprint/bridge, закрытого API, CAPTCHA/403 bypass не было.
Внутренние connect/service RPC Telethon не включены в число двух explicit calls.

## Принятые данные и capabilities

| Функция Gifts | Статус | Фактически принято |
|---|---|---|
| Current asks/listing detail/canonical traits | ACCESS_BLOCKED | 0 записей |
| Active bids и исполнимый depth | ACCESS_BLOCKED | 0 записей |
| Completed sales | ACCESS_BLOCKED | 0 записей |
| История7/14/30 суток | UNVERIFIED | **Нет данных**, coverage unknown; observed0 не означает0 продаж на рынке |
| Фото конкретного лота | UNVERIFIED | 0 проверенных photo URLs |
| Точная ссылка на конкретный listing | UNVERIFIED | 0 проверенных ссылок; общий app entry не заменяет listing link |
| Live fees / все legs маршрута | UNVERIFIED | Персональная полная fee quote не получена; `CANNOT_CONFIRM_NET` |
| Balance read / readiness | UNVERIFIED | Баланс не читался, API-доступ отсутствует |
| Programmatic purchase | ACCESS_BLOCKED | Нет одобренного контракта/доступа; trading API POST=0 |
| Manual buy | UNVERIFIED для конкретного лота | Официальный app entry доступен; сам buy/preflight UI не отобразился и не проверен |

Будущий `manual_buy_only` — допустимый fallback архитектуры, **не утверждение,
что покупательский flow сейчас принят**. Пока нет exact lot URL, нельзя показывать
общий entry под кнопкой «Открыть лот» или создавать MRKT opportunity из вымышленных
цен. Отдельная ссылка «Открыть MRKT» в статусе рынка может вести на официальный
entry. Никаких fee=0 и balance=ready по умолчанию.

## Публичный API и legitimate access

[Официальный598](https://t.me/official_mrkt/598), 06.03.2026 12:09:30 UTC,
повторно проверен23.11 через публичный HTML: API бесплатный **после рассмотрения**
через [@mrkt_help_service_bot](https://t.me/mrkt_help_service_bot). Заявка включает
Telegram contact, назначение/описание проекта, ссылку при наличии и trading volume.
Это не открытый unauthenticated API и не разрешение frontend polling.

Собственная заявка проекта и ответ17.11 уже описаны в
[RESEARCH_MARKET_FOLLOWUP](RESEARCH_MARKET_FOLLOWUP.md): личный проект не принят;
поддержка рассматривала активные публичные проекты от5000 подписчиков. Сырой
DPAPI-ответ сейчас не открывался. Это ранее документированный индивидуальный
ответ, а не заново подтверждённый публичный универсальный порог.

Воспроизводимый законный путь без обязательной платной подписки:

1. В собственном уже авторизованном Telegram открыть официальный `@mrkt/app`.
   Проверить, появляется ли Gifts UI в штатном клиенте; ничего не покупать.
2. Если появляется, открыть обычные видимые Terms/Privacy, записать применимые
   условия автоматизированного DOM-чтения, допустимую частоту и ограничения.
   Наличие UI само по себе не предоставляет API-доступ.
3. Для API дождаться изменения статуса заявки либо соответствия реальным условиям
   площадки и получить явное одобрение официальной поддержки, read-only scope,
   документацию, rate limits и разрешённый способ аутентификации. Ссылку на
   публичный проект/аудиторию представлять только правдиво. Новое обращение в этой
   серии **не отправлялось**.
4. Только после этого принять bounded runtime схемы listings/detail/sales/bids,
   точные units, timestamps, image/exact-link формат, coverage и fees/balance.
   Нет законного доступа — сохранять блокер; подписка или обход не требуются.

## Комиссии и операционная доступность

Повторно прочитанные датированные сообщения
[440](https://t.me/official_mrkt/440) (05.11.2025) и
[578](https://t.me/official_mrkt/578) (09.02.2026) объявляли0% trading fee gifts;
[699](https://t.me/official_mrkt/699) (06.05.2026) называл0.17 TON withdrawal fee.
Это исторические заявления, не полный текущий маршрут. Более поздние кампании
[913](https://t.me/official_mrkt/913), [937](https://t.me/official_mrkt/937) и
[948](https://t.me/official_mrkt/948) подтверждают зависимость gift-withdraw fee
от коллекции/holding/listing/лимитов. Числа нельзя превращать в подтверждённый net.

Свежий operational контекст из официального канала:

- [1040](https://t.me/official_mrkt/1040), 19.11.2026 14:02:09 UTC: maintenance
  затрагивал balance/gift withdrawals, Stars/Premium purchase и CS withdrawals.
- [1045](https://t.me/official_mrkt/1045), 22.11.2026 11:21:06 UTC: gift withdrawal delays.
- [1046](https://t.me/official_mrkt/1046), 22.11.2026 19:01:54 UTC: gift withdrawals
  объявлены восстановленными. Это не подтверждает восстановление всех остальных
  функций из1040, API readiness или мгновенную исполнимость межрыночного маршрута.

## Архитектура и безопасное повторное использование

- `src/craft_hunter/markets.py`: существующие `Quote`, `MarketSnapshot`,
  `FeeSchedule`, `MarketCache`; `MRKTAdapter.fetch` сейчас возвращает
  `unavailable/official_contract_unverified`. Для v1.5 рекомендуется уточнить
  диагностические причины/матрицу capabilities, сохранив отсутствие quotes.
- `src/craft_hunter/browser_market.py`: `BrowserGet` специально разрешает только
  Portals GET. Не расширять его до MRKT auth, финансовых POST или самостоятельной
  копии закрытого frontend API.
- `scripts/probe_mrkt_ui.py`: диагностика visible DOM и безопасных агрегатов;
  `summarize_ui` не реализует price extraction. Он не является market reader.
- `tests/test_mrkt_ui_probe.py`: HTTP200/empty fail closed, видимый текст ещё
  unverified, raw secrets не попадают в summary, неожиданные origin отклоняются.
  Выполнено сейчас: **5 passed**. Полный набор тестов в этой lane не запускался.
- Зависимости проекта: Python>=3.12 (сейчас3.13.2), Telethon1.45.0,
  optional Playwright1.62.0. Primary browser skill: Playwright CLI; для signed
  launch использован существующий Python Playwright helper, потому что CLI
  пишет навигационный URL в diagnostic artifacts.

В единственной native-серии helper выполнялся в памяти с точечными защитными
заменами, без изменения файла: БД открыта `mode=ro`, request audit только в
агрегате, действующий flood gate проверен, retry Resolve=1, catch_up=False,
`ProtectedSession` persistence отключена на время probe. Signed launch parameters
не разбирались; URL использован только целиком для штатной навигации. DEBUG/PWDEBUG
отключены в дочернем процессе; ошибки сохранялись только по типу/фиксированным
категориям. Session и DB `InstanceLock` удерживались до disconnect/cleanup.
SHA256-сравнение до/после: **vault bytes unchanged=True, database bytes unchanged=True**;
сами hashes и содержимое не публикуются. FloodWait не получен.

Локальные sanitized aggregates (не экспортировать в Git):
`data/secure-discovery/v15-mrkt-native.json`,
`data/secure-discovery/v15-mrkt-public.json`,
`data/secure-discovery/v15-mrkt-public-source-check.json`.
Снимки authenticated UI, токены, initData, headers, API bodies, storage state,
HAR/trace не сохранялись. Временные anonymous CLI snapshots/log удалены после
сведения публичных наблюдений в агрегат.

Рекомендация планировщику: интегрировать MRKT как явно недоступный источник с
этими причинами, датой probe и zero accepted records. Не строить guessed parser
и не обещать7/14/30 статистику, image/deeplink или balance/purchase capabilities
до реально отображённого и разрешённого источника.
