# Исследование: 13 ноября 2026

## Вывод и границы доказательства

В проверенных официальных MTProto, Bot API, TDLib и открытых реализациях **не найден доступный глобальный поток успешных крафтов неизвестных пользователей**. Это результат изучения опубликованных интерфейсов, не доказательство невозможности неизвестного недокументированного механизма. Наличие истории на сайте стороннего индексатора не устанавливает ни его источник, ни полноту, ни скорость.

Наиболее обоснованный эксперимент — доступные service Updates + повторная проверка существующих экземпляров; каталог служит справочником и сигналом пересмотра приоритетов. Такой гибрид полезен для ограниченной выборки, но пока не обосновывает глобальный торговый проект.

## Проверенные интерфейсы

Снимок 11 официальных страниц с SHA-256, временем и полными TL-сигнатурами: `data/research-snapshot/manifest.json`; воспроизведение: `python scripts/research_snapshot.py`. Снимок локально установленной библиотеки: Telethon 1.45.0, TL layer 229. Веб-документация показывала layer 225; версия документации и клиента не обязана совпадать. Поля реально проверены через Python introspection; ручного дописывания TL-конструкторов не потребовалось.

| Метод/структура | Проверенная сигнатура или поля | Что реально даёт |
|---|---|---|
| [`payments.getUniqueStarGift`](https://core.telegram.org/method/payments.getUniqueStarGift) | `#a1974d72 slug:string` → `payments.UniqueStarGift` | Известный slug; `gift`, `users`, `chats`. Метод для пользователей. Не перечисляет новые экземпляры. |
| [`starGiftUnique`](https://core.telegram.org/constructor/starGiftUnique) | `#85f0a9cd`, `id:long`, `gift_id:long`, `slug`, `num`, `crafted:flags.15`, `burned:flags.14` | Состояние экземпляра, атрибуты и опциональный владелец. Нет поля фактической даты крафта. `id` экземпляра отличается от `gift_id` типа. |
| [`payments.getSavedStarGifts`](https://core.telegram.org/method/payments.getSavedStarGifts) | `#a319e569 peer, offset, limit` + фильтры | Подарки заранее указанного peer; неприватные данные чужого профиля, собственные/контролируемые подарки с иными правами. `exclude_hosted` отделяет размещение от владения. |
| [`payments.getStarGifts`](https://core.telegram.org/method/payments.getStarGifts) | `#c4563590 hash:int` | Каталог типов, хэширование и `NotModified`. Это не список всех NFT и не журнал крафтов. `upgrade_variants` — варианты модели, не число свежих результатов. |
| [`payments.getResaleStarGifts`](https://core.telegram.org/method/payments.getResaleStarGifts) | `#7a5fa236 gift_id, offset, limit`, `for_craft` и фильтры | Только перепродажа. `for_craft` отбирает пригодные исходники, а не успешные результаты крафта всех пользователей. Не выбран в рабочий детектор. |
| [`payments.getStarGiftUpgradeAttributes`](https://core.telegram.org/method/payments.getStarGiftUpgradeAttributes) | `#6d038b58 gift_id:long` | Возможные атрибуты типа, включая craft-only модели; не факт, что кто-то уже получил эту модель. |
| [`starGiftAttributeModel`](https://core.telegram.org/constructor/starGiftAttributeModel) | `#565251e2 crafted, name, document, rarity` | Craft-only и enum-редкость отделены от обычной численной редкости. Чёрный фон сам по себе крафт не доказывает. |
| [`payments.getCraftStarGifts`](https://core.telegram.org/method/payments.getCraftStarGifts) | `#fd05dd00 gift_id, offset, limit` | Собственные пригодные исходники. Не глобальный поиск результатов. |
| [`payments.craftStarGift`](https://core.telegram.org/method/payments.craftStarGift) | `#b0f9684f stargift:Vector<InputSavedStarGift>` → `Updates` | Операция владельца над 1–4 исходниками. Изучена, **никогда не вызывается прототипом**. |
| [`messageActionStarGiftUnique`](https://core.telegram.org/constructor/messageActionStarGiftUnique) | `craft:flags.16`, `gift`, `can_craft_at` | Подтверждение происхождения доступного service message. `can_craft_at` — разрешение будущего крафта, не дата уже выполненного. |
| [`updateStarGiftCraftFail`](https://core.telegram.org/constructor/updateStarGiftCraftFail) | `#ac072444` | Неуспешный собственный вызов; не сообщает глобальный результат и не содержит искомый новый slug. |

Поле `owner_id` раскрывается не всегда; `owner_name` не является доказанным username. Для размещённого TON-подарка `host_id` обозначает профиль, а `owner_address` — владельца-кошелёк. Username берётся только из соответствующей раскрытой entity; отсутствие entity не объявляется отсутствием username. Права на личное сообщение не следуют из наличия публичного username. [Поля владельца](https://core.telegram.org/constructor/starGiftUnique).

## Жизненный цикл и наблюдаемость

По [официальному описанию crafting](https://core.telegram.org/api/gifts#crafting-collectible-gifts), входы принадлежат одному базовому типу; шанс складывается из `craft_chance_permille`. Валидная попытка уничтожает исходники и при неуспехе. Успех выдаёт service action с `craft` и экземпляр с `crafted`; ID первого входа используется повторно. Поэтому сожжение не равно успеху, а появление нового номера не является обязательным следствием успеха. Внешний наблюдатель может проверять доступный slug, но выбор входов и точное время серверной операции ему не раскрываются.

Номер первого входа сохраняется также согласно комментариям [TDLib `craftGift`](https://github.com/tdlib/td/blob/c8828d50f5eac2fc7089ce1089d7ce9095c61b5e/td/generate/scheme/td_api.tl). В [StarGiftManager.cpp](https://github.com/tdlib/td/blob/c8828d50f5eac2fc7089ce1089d7ce9095c61b5e/td/telegram/StarGiftManager.cpp) `STARGIFT_ALREADY_CRAFTED` превращается в invalid-gift result: сильное указание, что готовый результат повторно крафтить нельзя. Серверный опыт не проведён; движок всё равно не блокирует навсегда новые независимые service-message ID по совпавшему fingerprint.

## Поиск источников вне обычного перебора

1. **MTProto Updates.** [Механизм доставки](https://core.telegram.org/api/updates) относится к событиям текущего пользователя. `updateNewMessage` и `updateNewChannelMessage` не расширяют видимость до чужих приватных диалогов. `getDifference` восстанавливает доступную последовательность, а не глобальный журнал. Прототип подключает handler до `connect/catch_up`, сохраняет кандидата и использует новую raw-проверку. Старые service messages не называются свежими.
2. **Канальные gift notifications.** [`toggleChatStarGiftNotifications`](https://core.telegram.org/method/payments.toggleChatStarGiftNotifications) требует admin `post_messages`. Это не подписка любого наблюдателя на крафты любого пользователя. Метод не вызывается.
3. **Bot API.** [`getUniqueGift(name)`, `getUserGifts(user_id)`, `getChatGifts`](https://core.telegram.org/bots/api) требуют известный экземпляр/peer; `UniqueGift` не раскрывает текущего владельца. `UniqueGiftModel.rarity` годится как модельный признак. [Доставка сообщений боту](https://core.telegram.org/bots/faq#what-messages-will-my-bot-get) ограничена его доступом; webhook не даёт глобальных прав.
4. **TDLib.** [`getUpgradedGift(name)`](https://github.com/tdlib/td/blob/c8828d50f5eac2fc7089ce1089d7ce9095c61b5e/td/telegram/StarGiftManager.cpp) внутри использует `payments_getUniqueStarGift`; `getReceivedGifts` требует owner. Библиотека предоставляет удобную модель, не другой источник. `craft_date` в received/message-структурах — срок будущей допустимости.
5. **TON.** [TEP-62](https://github.com/ton-blockchain/TEPs/blob/master/text/0062-nft-standard.md) описывает передачу NFT и данные адреса/владельца. Экспорт Telegram-подарка — [отдельный withdrawal](https://core.telegram.org/method/payments.getStarGiftWithdrawalUrl), а не обязательная часть каждого крафта. Вывод из архитектуры: цепочка не может обеспечить универсальную регистрацию всех внутренних крафтов до экспорта. Кошелёк не доказывает Telegram user ID. On-chain benchmark не выполнялся.
6. **Каталог и модельные изменения.** Хэш каталога, новые ID типов, справочник craft-моделей позволяют перераспределять бюджет. Не содержат пары «успешный экземпляр–владелец». У нового типа может отсутствовать достоверная связь с namespace slug; преобразование title в slug не принимается за официальное правило.
7. **Счётчики выпуска/перепродажи.** `availability_issued`, `availability_resale`, resale attribute counters не задают однозначного соответствия успешным крафтам. В частности, повторное использование ID ломает модель «каждый крафт увеличивает максимальный номер». Можно проверять их как сигналы, нельзя выдавать за события.
8. **Публичная страница `t.me/nft`.** Реально доступна без входа; эксперимент ниже. Можно проверять диапазон, не зная владельца. Нет глобального discovery endpoint, raw crafted и надёжного numeric owner ID. Имя владельца может быть лишь текстом. HTTP 200 бывает без таблицы подарка. Название `Rare Event` реально дало ложного кандидата при наивном поиске слов; исправлено выделение отдельной метки.
9. **Публичные сообщения/пересылки ссылок, emoji status, темы профилей.** Только добровольно раскрытые/доступные события, не обязательное следствие крафта. Нет оснований считать найденную ссылку свежим крафтом. Автоматический поиск/чтение чужих диалогов не реализован.
10. **Цена и история.** [`getUniqueStarGiftValueInfo`](https://core.telegram.org/method/payments.getUniqueStarGiftValueInfo) требует slug; даты первоначальной/последней продажи не являются временем крафта. Оценка рынка сейчас не строилась.

## Открытые проекты и сторонние сервисы

Исходники прочитаны; чужой код не копировался, сервисы не включены в зависимости.

| Проект | Конкретная реализация | Вывод и лицензия |
|---|---|---|
| GiftsTracker | [`detect_models_change`](https://github.com/bohd4nx/gifts-tracker/blob/a243c216d6e6368a21bfe57d3f9ddac33d3eb489/app/services/crafts/detector.py), [`monitor.py`](https://github.com/bohd4nx/gifts-tracker/blob/a243c216d6e6368a21bfe57d3f9ddac33d3eb489/app/services/monitor.py), [`notification.py`](https://github.com/bohd4nx/gifts-tracker/blob/a243c216d6e6368a21bfe57d3f9ddac33d3eb489/app/services/crafts/notification.py) | Polling `getStarGifts(hash)`; сравнение `upgrade_variants` и уведомление о новых моделях. README interval 15s — настройка, не измеренная задержка крафта. LICENSE не найден. |
| ccritical/gift-sniper | [`src/background/gifts.py`](https://github.com/ccritical/gift-sniper/blob/34a133ea110d888b3d6ef3dadfe0d19524abc61e/src/background/gifts.py) | Bot API available gifts + Redis, покупка новых обычных релизов. Это другой проект, не GiftSniper.com. LICENSE не найден; финансовая часть не запускалась. |
| Telegram-Gift-Parser | [`async_parser.py`](https://github.com/MS-Mesh/Telegram-Gift-Parser/blob/862ae4d6a7a396c87b9b832d88807201d5eead05/async_parser.py), [`watchlist_runner.py`](https://github.com/MS-Mesh/Telegram-Gift-Parser/blob/862ae4d6a7a396c87b9b832d88807201d5eead05/watchlist_runner.py) | Запросы `peek.tg/api/nft/gifts/search`, concurrency/retry и random ranges. MIT, но источник чужой; условию независимости не соответствует. |
| GiftChanges | [GiftChangesCrafts](https://t.me/s/GiftChangesCrafts), [описание API](https://t.me/s/GiftChangesAPI) | В прочитанных сообщениях появляются наборы новых craft-моделей. Это не доказанный глобальный поток индивидуальных успехов. |
| GiftSniper.com | [Публичный FAQ](https://giftsniper.com/?lang=en) | Заявлена история входов/выходов за неделю. Прямой GET исследователя получил 403; web-инструмент прочитал FAQ, страницы коллекций не раскрыли backend. Защита не обходилась. Алгоритм, полнота и update latency **не установлены**. |

Отрицательный результат исследования открытого кода не означает, что закрытый сервис обладает особыми правами. Возможны собственный большой индекс, неполные данные, задержка или доступ добровольных участников — это гипотезы, а не установленные факты.

## Сравнение методов

| Метод | Задержка | Охват/владелец | Бесплатность/независимость | Лимиты, сложность и ошибки |
|---|---|---|---|---|
| Доступные raw Updates + verify | От крафта не измерена | Только доступные сообщения; owner из нового raw | Да, свой аккаунт/API | Небольшой трафик, сложность средняя; catch-up/пропуски/старые сообщения |
| Полный повторный slug-обход | Расчётно `N/R`, не измеренный Telegram SLA | Неизвестный owner внутри известного namespace; скрытое не раскрывает | Да | Линейный рост, FloodWait, отсутствующие/сгоревшие экземпляры |
| Только хвост новых номеров | От крафта не измерена | Пропускает преобразование старых ID | Да | Дёшево, но систематически неполно; как основной метод отклонён |
| Профили, постранично | Расчётно страницы/бюджет | Известные peers, только доступные подарки | Да | По 100 результатов в прототипе; движение страниц/приватность/host |
| Каталог/справочник | Время появления модели не измерено | Типы/модели без экземпляра и owner | Да | Кэш полезен; individual false positives при неверной интерпретации |
| Публичный HTML | HTTP измерен, craft latency нет | Только проверенные slug; owner может быть текстом | Да, Telegram public web | Верстка/кэш/200 без gift; raw crafted отсутствует |
| Resale / marketplace | До листинга неизвестно | Только продавцы/лоты | Telegram-вариант бесплатен | Не решает задачу пользователя; не включён |
| TON | Задержка до экспорта неизвестна | Только on-chain; wallet вместо TG owner | Собственный node возможен, стоимость инфраструктуры | Не содержит обязательного события внутреннего крафта |
| Bot API / TDLib | Нового источника скорости нет | Известный name/peer или доступные события | Да | Обёртка не увеличивает права/охват |
| Сторонний индекс | Не измерена | Независимой оценки полноты нет | Зависимость от чужого backend | Только объект исследования, не рабочая зависимость |

## Масштабирование: расчёт, не измерение

Пусть `N` — число существующих проверяемых slug, `R` — эффективный бюджет проверок/сек после справочников, подтверждения и уведомлений. Для равномерного повторного обхода цикл `T=N/R`; при равномерной фазе появления события и сохраняющемся состоянии медиана ожидания `T/2`, p95 `0.95T`. Доля событий, увиденных не позже `D<T`, приблизительно `D/T`. Нужны корректные namespace, достижимые экземпляры и отсутствие пропусков: формула не оценивает глобальный recall.

При `R=0.5/s` один миллион slug требует около **23.15 суток на цикл**, медиана около 11.57 суток. Даже гипотетические 10/s дают 27.8 часа; допустимость 10/s не подтверждена. Для 90% событий внутри пяти секунд нужно примерно `N<=5R/0.9`, то есть всего два экземпляра при 0.5/s, до накладных расходов. Параллелизм не отменяет общий лимит аккаунта.

Если состояние доступно только `W` секунд, вероятность попадания периодического обхода при этих предположениях `min(1,W/T)`. Пропуски namespace и закрытые данные снижают достижимый охват дополнительно. Поэтому нельзя получить экономическое обоснование глобальных 1–5 секунд простым переносом HTTP RTT на миллионы подарков.

## Проверка ограничений Telegram

Численный «безопасный лимит» gift RPC официально не гарантирован. [FLOOD_WAIT и FLOOD_PREMIUM_WAIT](https://core.telegram.org/api/errors) требуют выдержать указанный срок. Прототип использует единый gate и сохраняет cooldown; премиум не покупается. [Условия API](https://core.telegram.org/api/terms) требуют собственного API ID и уважения приватности. Испытания не включали покупки, крафт, подписки на каналы или контакты владельцам.
