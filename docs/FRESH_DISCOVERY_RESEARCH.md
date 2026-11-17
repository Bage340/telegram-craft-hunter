# Fresh discovery: проверка источников 17.11.2026

Приоритет — появление неизвестных ранее успешных крафтов; flipping не является
критерием этого исследования. Выполнены только чтение исходников и публичные HTTP/web
проверки. Сессии, private runtime/data, MTProto, авторизация и отправка сообщений
в этой исследовательской ветке не использовались.

**Результат:** нового официального глобального потока индивидуальных успешных крафтов
не найдено. Найден конкретный путь расширить discovery без перебора номеров:
серверная выборка resale по craft-only модели. Она открывает неизвестные экземпляры,
но сама доказывает только текущий crafted/listed state. Для свежести требуется
предыдущий обычный снимок того же экземпляра или доступный оригинальный craft action.

## Проверенные источники и точная граница

| Источник | Установлено сейчас | Вывод для discovery |
|---|---|---|
| [Updates](https://core.telegram.org/api/updates) | Доставка авторизованному пользователю; `pts/seq` восстанавливают его последовательность. | Не глобальная подписка на чужие приватные service messages. |
| [Crafting](https://core.telegram.org/api/gifts#crafting-collectible-gifts) | Успех: action `craft`, gift `crafted`; ID первого входа повторно используется. Допустимая попытка сжигает входы и при неуспехе. | Ни новые номера, ни burned-delta не задают поток успехов. |
| [TDLib schema, commit 03220f6](https://github.com/tdlib/td/blob/03220f6b3043c6fd7785fbf0901d63f19ad19974/td/generate/scheme/telegram_api.tl) | Среди Update с StarGift есть auction state, auction user state и craft fail. Generic `updateStarGifts`/`updateStarGift` отсутствуют. | Нельзя реализовать подписку на выдуманный конструктор. `payments.updateStarGiftPrice` — метод изменения цены, а не входящий поток. |
| [TDLib craft handler](https://github.com/tdlib/td/blob/03220f6b3043c6fd7785fbf0901d63f19ad19974/td/telegram/StarGiftManager.cpp#L1113) | `get_gift_craft_promise` извлекает один обычный `messageService` из результата собственной операции; channel-message flag отвергается. | Это сильное свидетельство пути ответа владельцу; не доказательство доставки всем подписчикам публичного канала. |
| [Channel notifications](https://core.telegram.org/method/payments.toggleChatStarGiftNotifications) | Настройка получения подарков канала требует admin `post_messages`. | Публичность канала не даёт такую подписку постороннему. Метод в эксперименте не нужен. |
| [getSavedStarGifts](https://core.telegram.org/method/payments.getSavedStarGifts) | Есть peer, opaque offset, limit, фильтры saved/типов/hosted и сортировка по reception date либо value. Нет hash, since, new-only или crafted-only. | Весь публичный профиль известного peer можно сверять; первая страница не гарантирует обнаружение крафта старого подарка. `date` нельзя переименовать в craft time. |
| [getSavedStarGift](https://core.telegram.org/method/payments.getSavedStarGift) | Вектор конкретных подарков контролируемого peer. | Не универсальное batch-чтение чужих slug; не использовать для обхода области доступа. |
| [getResaleStarGifts](https://core.telegram.org/method/payments.getResaleStarGifts) | Фильтр по ID модели; по умолчанию порядок убывания времени последнего изменения resale price. `for_craft` выбирает исходники. | Проверяемая гипотеза: craft-only model filter с `for_craft=False` вернёт неизвестные готовые результаты. Повторный top-page — обнаружение listing/price activity, а не времени крафта. |
| [resale response](https://core.telegram.org/constructor/payments.resaleStarGifts) | `attributes_hash` кэширует справочник attributes, не весь список gifts; counters относятся ко всему result set и приходят с первой страницей. | Изменения количества доступны как сигнал повторного чтения, не как список новых успехов. Дельта может быть relisting/delisting. |
| [attribute counter](https://core.telegram.org/constructor/starGiftAttributeCounter) | Только attribute ID + count. Отдельного глобального `getStarGiftAttributeDistributions` в проверенной схеме нет. | Без instance ID и происхождения времени нельзя восстановить индивидуальный craft. |

Снимок upstream: TDLib commit `03220f6b3043c6fd7785fbf0901d63f19ad19974`,
committed 16.11.2026. Официальный core-сайт показывал layer 225; локальный проект
закрепляет Telethon 1.45.0. Совпадение поддерживаемых полей нужно проверить локальной
introspection перед вызовами; обновлять зависимости ради этого исследования не нужно.

## Новые внешние зацепки, только независимый контроль

| Источник | Проверенное содержание | Решение |
|---|---|---|
| [GiftChanges API announcement](https://t.me/s/GiftChangesAPI) | Новый `GET /changes?since=<id-or-unix-ms>&types=crafts.added&limit=100` с `next`. Событие означает публикацию отрендеренных craft-only моделей, не успешный индивидуальный крафт. | Полезен для контроля релизов; не обязательная зависимость собственного детектора. Прямые unauthenticated GET `/openapi.json` и `/changes?...limit=1` здесь вернули HTTP403. |
| [GiftChangesCrafts](https://t.me/s/GiftChangesCrafts) | Публичные посты сообщают количества новых моделей Desk Calendar/Jingle Bells/Resistance Dog/Myth Mask. | Отрицательный контроль для классификатора: фраза «new crafts detected» не должна создать fresh event. |
| [GiftsTracker](https://t.me/s/GiftsTracker), [его detector.py](https://github.com/bohd4nx/gifts-tracker/blob/a243c216d6e6368a21bfe57d3f9ddac33d3eb489/app/services/crafts/detector.py) | Актуальный latest SHA совпал с предыдущим исследованием. Детектор сравнивает `upgrade_variants`; собственные README-claims «craft events» шире результата реализации. | Не новый источник индивидуальных успехов. Код не копировать: лицензия не установлена. |
| [see.tg API](https://kartoshka.free/) | Документированы `GET /v1/gifts?crafted=true&limit=20`, burned/current-state фильтры, history; token выдаётся в mini-app, создание приложения требует Premium, 100 бесплатных запросов/сутки. | Новый кандидат внешнего контрольного индекса, но token/auth и лимиты не проверялись. Это зависимость от чужой индексации; здесь не активирован. Публичный `/v1/pricing` через обычный Python HTTP вернул403. |
| [GiftSniper FAQ](https://giftsniper.com/?lang=en) | Заявлена недельная история входов/выходов крафта. | Происхождение событий, latency, полнота и backend не доказаны; рекламное описание не заменяет измерение. |

Публичный поиск также обнаружил объявление Bubble Pulse от10.11 о crafted/burned
events. Первичную [публичную страницу поста](https://t.me/s/bubble_store/70) web-инструмент
не прочитал; поэтому это **не подтверждённый источник или контракт**, только отдельная
зацепка. Не предполагать наличие бесплатного API, WS или нужных прав.

## Ограниченный эксперимент для основного исполнителя: official discovery

Это протокол следующей live-проверки, не утверждение о выполненных RPC.
Использовать существующий Reader/shared gate, один владелец сессии, отдельную
экспериментальную БД, notify=False; никаких покупок, join, toggle или сообщений.

1. Из уже полученного официального каталога выбрать один `gift_id` с craft-моделями;
   не угадывать namespace из title. Один вызов attributes, сохранить для каждого
   `crafted=True` именно `document.id`, название и tier.
2. Выбрать максимум две craft-only модели. Для каждой запросить resale first page
   с фильтром модели, `limit=20`, без `for_craft`. Сохранить UTC observation time,
   order, count, next_offset, IDs, slugs, crafted/burned/model ID. Это baseline.
3. Независимо проверить максимум пять новых возвращённых slug через getUnique.
   Наличие того же id/gift_id/model и `crafted=True,burned=False` подтверждает
   **обнаруженный crafted instance**, только historical при отсутствии pre-state.
4. Повторить эти две страницы через60s и120s, максимум ещё пять getUnique для новых
   ID/изменений. Бюджет всего<=20 RPC, gate>=2s, stop при FloodWait/auth error;
   не обходить страницы без конца. Зафиксировать число новых неизвестных экземпляров
   на RPC и совпадение серверного фильтра, отдельно listing changes и fresh crafts.
5. Если нужен именно transition, дополнительно взять **новые из текущего resale**
   максимум пять обычных `for_craft=True` исходников, сохранить baseline и перепроверять
   только эту явно помеченную event-seeded cohort<=10min,<=60 total RPC. Возврат crafted
   того же instance ID даёт временной интервал перехода; burned-only даёт ноль успехов.
   Нулевой результат этой маленькой выборки ничего не доказывает о global recall.

Точные релевантные TL-сигнатуры (из pinned официальной схемы):

```tl
payments.getStarGiftUpgradeAttributes#6d038b58 gift_id:long = payments.StarGiftUpgradeAttributes;
starGiftAttributeIdModel#48aaae3c document_id:long = StarGiftAttributeId;
payments.getResaleStarGifts#7a5fa236 flags:# sort_by_price:flags.1?true sort_by_num:flags.2?true for_craft:flags.4?true stars_only:flags.5?true attributes_hash:flags.0?long gift_id:long attributes:flags.3?Vector<StarGiftAttributeId> offset:string limit:int = payments.ResaleStarGifts;
payments.getUniqueStarGift#a1974d72 slug:string = payments.UniqueStarGift;
payments.getSavedStarGifts#a319e569 flags:# exclude_unsaved:flags.0?true exclude_saved:flags.1?true exclude_unlimited:flags.2?true exclude_unique:flags.4?true sort_by_value:flags.5?true exclude_upgradable:flags.7?true exclude_unupgradable:flags.8?true peer_color_available:flags.9?true exclude_hosted:flags.10?true peer:InputPeer collection_id:flags.6?int offset:string limit:int = payments.SavedStarGifts;
```

Первый filtered resale запрос: `attributes=[StarGiftAttributeIdModel(document_id)]`,
`offset=''`, `sort_by_price=False`, `sort_by_num=False`, `for_craft=False`;
`attributes_hash` можно опустить: модель уже известна. `attributes_hash=0` нужен
для отдельного unfiltered первого запроса, если измеряются attributes/counters.

**Фальсификация:** фильтр возвращает другие model IDs/обычные подарки — гипотеза
server-side craft-model discovery не принята; все страницы пусты — источник на этой
модели не продемонстрирован. Новые top-page IDs без pre-state не подтверждают свежесть.
Рост counters при неизменных моделях и исторических экземплярах опровергает трактовку
дельты как числа новых крафтов. Крафт вне resale заведомо вне этого охвата.

## Событийный адаптер и приёмка свежести

Следующий собственный алгоритм — очередь кандидатов от независимых источников,
а не большой числовой sweep. Источники: доступный original craft service action;
публично опубликованный точный nft slug; filtered resale discovery. На кандидате
сохранять source identity/ID, published_at, observed_at, kind, slug и provenance.
Текстовая ссылка или пересланный скриншот — claim; её время является временем поста.
Проверять состояния через официальный getUnique и прежний Engine.observe.

Не найден публичный канал, доказанно публикующий полный поток оригинальных
индивидуальных craft actions. Два проверенных канала выше годятся как отрицательные
контроли релизов. Для opt-in наблюдения нужен добровольно публикуемый оригинальный
результат/участник, уже доступный аккаунту; создание такого канала или контакт с
участниками в этот эксперимент не входят. Простой forward не даёт глобального охвата
и не гарантирует сохранение service action/provenance.

Три раздельных результата: `crafted_instance_discovered` (без fresh), подтверждённый
переход `[last_noncrafted_at, first_crafted_at]`, оригинальный craft action с message
time. Точное серверное `craft_time` остаётся unknown. Fresh-service критерий текущего
Engine —120s по service_time — локальная политика, не SLA Telegram.

## Что переиспользовать

`runtime.Monitor.stage_update/verify_candidate` уже сохраняют original craft candidates
и проверяют свежий raw state; `Engine.observe` разделяет history/transition/service;
`test_engine.py` проверяет reused ID, burned, replay и первый исторический снимок.
`peer_page` уже обходит известные профили, поэтому его повторная реализация не нужна.
`attributes_one` сейчас отбрасывает document ID, сохраняя name/crafted/rarity: для
server-side model discovery понадобится расширить именно этот snapshot. Источники
профильных страниц и диапазонов не должны монополизировать новую очередь кандидатов.

Зависимости: Python>=3.12, Telethon==1.45.0, SQLite; live Session/Reader принадлежат
основному исполнителю. Применимых новых MCP/плагинов не требуется: официальный
Reader и существующие HTTP/public parser достаточны. Текущая работа изменила только
этот документ; live-доказательство нового fresh craft не получено.

## Выполненный основной агентом опыт17.11

Протокол реализован в discovery_probe.py,4 regression tests. Реальный запуск:
33craft-модели/2опрошены;10 unknown-to-original-DB crafted IDs и5входов.
600s/20циклов,109RPC,0errors; только10 historical_crafted,0fresh transitions/service.
Original199snapshots сохранены; отдельная экспериментальная БД SQLite ok.
Полный результат и ограничение resale-derived охвата: CRAFT_PRIORITY_REPORT.md.
