# MRKT: обычный UI и адрес браузерной версии

Публичная проверка 17.11.2026. Флиппинг приостановлен; это исследование
источников и контракт для возможного чтения видимого UI. Защищённые данные,
сессии, initData, токены, storage и закрытый API исследователь не открывал.
Авторизация, переписка и финансовые действия не выполнялись. Фактическую
проверку собственного WebView и обычного браузерного UI ведёт основной агент.

## Точные официальные ссылки

| Первичный источник | Дата UTC | Проверенный адрес и смысл |
|---|---|---|
| [MRKT 697](https://t.me/official_mrkt/697) | 06.05.2026 15:07:53 | Старт закрытой web beta: `MRKT.XYZ`; отбор через `@mrkt_xyz_bot`. Историческая форма, сейчас не отправлялась |
| [MRKT 729](https://t.me/official_mrkt/729) | 26.05.2026 14:28:26 | Анонс Beta Web; точный href `http://mrkt.xyz/`. Обещаны Telegram Gifts, CS2, live prices/trades |
| [MRKT 762](https://t.me/official_mrkt/762) | 10.06.2026 15:55:16 | Анонс выхода из beta; ссылка `https://www.mrkt.xyz/en`, также `http://mrkt.xyz/` |
| [MRKT 771](https://t.me/official_mrkt/771) | 19.06.2026 19:07:17 | Официальный перенос `mrkt.xyz` → `mrkt.land` |
| [MRKT 1036](https://t.me/official_mrkt/1036) | См. предыдущий research | Текущий официальный mini-app entry [@mrkt/app](https://t.me/mrkt/app) |

Публичные HTML постов и `time datetime` прочитаны обычными GET со страниц
[поиска beta](https://t.me/s/official_mrkt?q=BETA),
[browser](https://t.me/s/official_mrkt?q=browser) и
[контекста до 778](https://t.me/s/official_mrkt?before=778).
Текущий переход [https://mrkt.xyz](https://mrkt.xyz) в web-инструменте привёл к
`https://www.mrkt.land/`. Адрес для проверки обычного браузера:
**[https://www.mrkt.land/en](https://www.mrkt.land/en)**.

Это подтверждённый преемник адреса анонса beta, но **отдельный работающий
browser Gifts URL пока не установлен**. Майский анонс нельзя выдавать за
проверенную доступность нужного gift-каталога в ноябре.

## Что установлено о нынешнем UI

Публичная страница `mrkt.land/en`, прочитанная web-инструментом, показывает
Main / Skins CS2, Dota 2 Soon, Log in, CS2 Marketplace, live prices и offers.
Ссылка `THE MRKT APP` ведёт на `https://t.me/mrkt` (переход проверен).
В полученном публичном тексте нет отдельной навигации Telegram Gifts или
принятой gift-history таблицы. Это ограничение полученного представления,
не доказательство отсутствия раздела после штатного входа.

`https://t.me/mrkt/app` вернул HTTP200 и штатную кнопку Open App с
`tg://resolve?domain=mrkt&appname=app`. Это публичный entry, а не авторизованный
WebView URL. `https://cdn.tgmrkt.io/index.html` известен как frontend origin
из предыдущего [исследования](RESEARCH_MARKET_FOLLOWUP.md), но сам по себе
не заменяет Telegram launch и не доказывает действующую browser beta.

Один обычный Python GET к `mrkt.land/en` и один к `cdn.tgmrkt.io/index.html`
вернули403 в этой серии. Повторов, иных fingerprints/proxies, CAPTCHA,
обходов и обращений к закрытым API после этого не было. Представление
web-инструмента не является успешной live-серией собственного браузера.

## Условия и автоматическое чтение

Официальный [пост 598](https://t.me/official_mrkt/598) описывает отдельный API
по заявке. Актуальный ответ поддержки нашему проекту от17.11 и отказ личному
использованию зафиксированы в [RESEARCH_MARKET_FOLLOWUP](RESEARCH_MARKET_FOLLOWUP.md).
Доступ через свой обычный UI не равен полученному партнёрскому API-доступу.

Действующий точный Terms/Privacy URL для gift mini-app, текст ограничений
автоматизации, rate limits и разрешение регулярного DOM polling здесь
**не подтверждены**. В поиске есть `mrkt.info` и `mrktxyz.com`, но их связь
с официальным приложением не установлена; их Terms не приняты как условия MRKT.
Следующий безопасный шаг — открыть Terms/Privacy через реально видимую ссылку
официального UI и записать точный href, дату и применимость к Gifts.

Пока установлен только объём разрешения пользователя: ограниченное read-only
исследование обычного UI. Нельзя представлять будущий непрерывный сбор как
разрешённый площадкой на основании отсутствия найденного запрета.403,
challenge, требование доступа или явное ограничение останавливают этот путь.

## Предлагаемый контракт видимого DOM — ещё не реализован

Повторно использовать `Quote`, `MarketSnapshot`, `FeeSchedule`, `MarketCache`
из `src/craft_hunter/markets.py`; текущий `MRKTAdapter.fetch` оставляет
`unavailable/official_contract_unverified`. Не расширять `BrowserGet` до POST.
DOM-reader не требует самодельной копии сетевого API.

1. Вход: уже штатно открытая собственная страница; разрешены только явно
   видимые каталог, поиск, фильтры, карточка подарка, публичная история и
   обычная пагинация. Только видимые текст/атрибуты ссылок внутри конкретных
   карточек; не читать hidden scripts, storage, request headers или app state.
2. Наблюдение: `market=mrkt`, разрешённый origin/path без query/fragment,
   `observed_at`, язык/валюта, видимые фильтры и точность отображения, section,
   ограниченное число строк. Глобальный page dump и screenshots с профилем,
   балансом или auth-полями не нужны.
3. Ask: явная продажа + точное имя/номер/публичная gift-ссылка + видимая цена
   и единица. Traits только из самой видимой карточки/деталей; collection floor
   не превращать в ask конкретного gift. Сокращённую цену `1.2K` не считать
   точной; скрытые owner/unlock/depth/fees остаются unknown.
4. Bid: только видимый order с доказанным scope и условиями. Range/top price
   не является исполнимым bid для произвольного gift. Если UI этого не
   показывает — `unavailable/ui_bid_scope_unverified`.
5. History: записывать только явно завершённую Sale/Purchase со временем,
   gift и ценой; Listing/ChangePrice/Crafting — другие события. Относительное
   время/календарный день не выдумывать до секунды; `source_at=None`, если
   точного timezone-aware времени нет. Не называть первую встречу новым craft.
6. Денежные значения: Decimal из полного видимого текста; валюта как написана
   UI, без неявного TON↔GRAM. `source_confidence=ui_observed`,
   `attributes_verified=False`, unknown reasons до независимой проверки.
   `paper_profit` требует `verified`, поэтому это ещё не финансовый сигнал.
7. Fail closed: login/access wall → unavailable; challenge/403 → access_blocked;
   изменившийся DOM/неоднозначная цена → ui_schema_unverified; виртуальная
   видимая страница не считается полным стаканом. Минимальная пауза/кэш30s —
   существующее внутреннее ограничение, не одобренный MRKT rate limit.

До реализации нужны два отдельных результата: реальное отображение Gifts
через штатный entry и применимые условия чтения. Успех CS2 UI, публичного
анонса или открытия пустого frontend не закрывает ни один из них.

Код приложения не изменялся; pytest/Ruff не запускались для этой заметки.

## Фактическая проверка основного агента17.11

Обычный Chrome показал CS2 UI после mrkt.xyz→mrkt.land; Terms button не дал
проверенного текста разрешения автоматизации. Собственный RequestAppWebView
@mrkt/app испытан с native platform=tdesktop и непустой темой. В серверном URL
есть Data/Platform/Version/Theme launch params, подписанная строка не менялась.
HTTP200,0visible characters, JS Error,0полученныхцен. Причина JS ошибки и
необходимость native host bridge не доказаны. Подмены bridge,403/CAPTCHA bypass,
извлечения/сохранения MRKT token для API и standalone closed API calls нет.
Публикуется только безопасная диагностика scripts/probe_mrkt_ui.py; это не
работающий MRKTReadOnlyBrowser с quotes. Fallback — существующий Portals cache.
Реальные данные, измерения и границы: CRAFT_PRIORITY_REPORT.md.
