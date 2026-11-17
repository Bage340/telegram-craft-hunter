# Публичные контрольные случаи индивидуального крафта

Проверено17.11.2026: публичные HTML `t.me/s/...` обычным Python `urllib`, без cookies,
авторизации, сессии или сообщений. Первичные страницы ниже реально вернули HTTP200;
web-парсер часть тех же адресов не открыл. Защиты не обходились. Время в таблице —
`<time datetime>` публикации, **не серверное время крафта**. Видео обнаружены как media
в постах, но не скачивались и покадрово не проверялись. Текущие MTProto-состояния
подарков при этом исследовательском сборе не запрашивались. Последующая отдельная
MTProto-проверка8 gift controls выполнена основным исполнителем:
[текущие состояния и ограничения](PUBLIC_DISCOVERY_REPORT.md).

## Контроли для официальной проверки основным исполнителем

| Первичный публичный пост | Publication UTC | Точные кандидаты и смысл | Что подтверждено / не подтверждено |
|---|---|---|---|
| [Kallen/238](https://t.me/kallen/238) | 2026-10-14 16:25:02 | Финальная заявленная попытка: [ResistanceDog-1](https://t.me/nft/ResistanceDog-1) + [6313](https://t.me/nft/ResistanceDog-6313) + [6416](https://t.me/nft/ResistanceDog-6416) + [4367](https://t.me/nft/ResistanceDog-4367). | Есть точные ссылки четырёх входов и объявление до результата; принадлежность и факт нажатия по тексту не доказываются. |
| [Kallen/239](https://t.me/kallen/239) | 2026-10-14 17:11:09 | Авторское сообщение об успехе и видео10s; ссылка на выход [ResistanceDog-1](https://t.me/nft/ResistanceDog-1). | Сильный исторический self-report, согласующийся с повторным использованием первого номера. Нужны официальный crafted-state и проверка видео; это не fresh текущего запуска. |
| [BOROV_TUT/4006](https://t.me/borov_club/4006) | 2026-11-01 13:34:34 | Автор в отдельном разделе «Крафт» перечислил [MythMask-121102](https://t.me/nft/MythMask-121102), [MythMask-16407](https://t.me/nft/MythMask-16407). | Два новых точных slug из публичного авторского сообщения, а не model-release announcement. Входы/число попыток/точное время каждой операции не названы. Post edited: момент вставки ссылок неизвестен. |
| Тот же [BOROV_TUT/4006](https://t.me/borov_club/4006) | 2026-11-01 13:34:34 | Раздел «Мои улучшения»: [MythMask-137087](https://t.me/nft/MythMask-137087), [137101](https://t.me/nft/MythMask-137101), [137114](https://t.me/nft/MythMask-137114), [135010](https://t.me/nft/MythMask-135010). | Контроль смыслового разделения: упоминание craft в том же посте не превращает все NFT-ссылки в результаты крафта. Текущее состояние каждого может с тех пор измениться. |
| [Gift News/5717](https://t.me/gift_newstg/5717) | 2026-10-12 20:25:09 | [ResistanceDog-888](https://t.me/nft/ResistanceDog-888), заявлено сжигание с тремя другими black REDO без номеров. | Исторический negative control: burned claim не должен создать success. Другие три входа восстанавливать из догадок нельзя. |
| [Gift News/5752](https://t.me/gift_newstg/5752) | 2026-10-28 20:22:49 | Сообщение о154 попытках @plug; выделен выход [ResistanceDog-8352](https://t.me/nft/ResistanceDog-8352). | Новая точная ссылка для raw-проверки, но это пересказ другого автора. Заявленные116 failures/38 successes не независимая совокупность для recall. |
| [PINEY STORE/652](https://t.me/pineystore/652) | 2026-10-14 15:16:23 | Продажа [DeskCalendar-26596](https://t.me/nft/DeskCalendar-26596), указаны Vintage/Sky Blue и crafted. | Listing-control: найден конкретный crafted claim, но свежий крафт не заявлен. Цена и контакт не проверялись; контакты не использовались. |

У Kallen/238 есть важный контрпример для парсера: quoted earlier setup из
[Kallen/236](https://t.me/kallen/236) содержал **5136/7892/9209**, а финальный собственный
текст заменил их на **6313/6416/4367**. Нельзя объединять quoted и current текст в один
список входов. Сам [Kallen/236](https://t.me/kallen/236) опубликован14.10 в06:40:59UTC.

Независимые по площадке пересказы того же успеха: [Gift News/5724](https://t.me/gift_newstg/5724)
14.10 в17:12:50UTC и [groza/2585](https://t.me/groza/2585) в17:17:10UTC. Они повторяют
ResistanceDog-1 и видео; это **не независимое измерение серверной операции**. Разница
времени постов доказывает последовательность публикаций, а не craft-to-alert latency.

Предыдущий [Kallen/232](https://t.me/kallen/232) от12.10 в21:28:32UTC содержит ту же
ссылку ResistanceDog-1. Полученный сегодня preview показывает Short Circuit/Onyx Black,
но preview мог обновиться: не принимать его за неизменяемый pre-craft снимок14октября.

## Bubble Pulse: первичное объявление подтверждено

[Bubble News/70](https://t.me/bubble_store/70), `2026-11-10T18:40:12Z`, прямо рекламирует
craft/burn event filters в Pulse, общий multi-market feed и просмотр истории подарка.
Первичный HTML прочитан HTTP200. В посте **нет отдельного nft slug, inputs, event JSON,
публичного API/WS-контракта, определения event time или гарантии полноты**. Ссылка ведёт
в [официально указанную mini-app](https://t.me/bubbl/app); её авторизация не открывалась.
Обычный GET `https://bubble.gifts/` вернул403, дальнейших обходов не было.

Итог: наличие публичного маркетингового заявления установлено. Рабочий внешний
craft-event source и истинность отдельных событий не установлены. Bubble остаётся
возможным независимым контролем, не обязательной зависимостью собственного алгоритма.

## Минимальный полезный следующий эксперимент

1. Основному исполнителю проверить getUnique для двух явно обозначенных результатов
   BOROV_TUT, затем четырёх финальных входов Kallen и ResistanceDog-888: всего7 RPC.
   Если budget позволяет, ещё два ordinary-upgrade controls BOROV_TUT — всего9 RPC.
2. Сопоставить официальный `crafted/burned`, instance ID и модель с public claim.
   Для Kallen ожидается crafted выход1 и burned остальные три — это гипотеза,
   проверяемая сейчас, а не уже полученный результат. Несовпадение фиксировать,
   не исправлять входы подбором других номеров.
3. Прогнать эти реальные сообщения через event parser как fixtures: только ссылки из
   соответствующего раздела, quoted prior setup отдельно, дедупликация одного
   результата между новостными перепечатками, история без live-notify.

Успех этого опыта — новые source-seeded экземпляры и измеренная точность public-claim
классификации. Никакой из перечисленных постов не даёт fresh craft17.11.2026,
независимого server craft_time или глобальной полноты. Для последующего global-posts
discovery эти каналы дают реальные поисковые формулировки и исторические controls,
а первый увиденный сегодня старый пост обязан остаться historical.

## Дополнение: global public stories как новый официальный источник кандидатов

Проверены17.11 официальные [stories.searchPosts](https://core.telegram.org/method/stories.searchPosts),
[search flow](https://core.telegram.org/api/stories#searching-stories), текущий
[TDLib SearchStoriesQuery](https://github.com/tdlib/td/blob/03220f6b3043c6fd7785fbf0901d63f19ad19974/td/telegram/StoryManager.cpp#L791)
и [user request handler](https://github.com/tdlib/td/blob/03220f6b3043c6fd7785fbf0901d63f19ad19974/td/telegram/Requests.cpp#L3904).
Документация прямо включает неизвестных noncontacts; поиск ограничен публичными
stories. Это новый способ получить неизвестного publisher и точные gift candidates,
но не универсальный поток крафтов. В этой ветке live story search не выполнялся.

```tl
stories.searchPosts#d1810907 flags:# hashtag:flags.0?string area:flags.1?MediaArea peer:flags.2?InputPeer offset:string limit:int = stories.FoundStories;
stories.foundStories#e2de7737 flags:# count:int stories:Vector<FoundStory> next_offset:flags.0?string chats:Vector<Chat> users:Vector<User> = stories.FoundStories;
foundStory#e87acbc0 peer:Peer story:StoryItem = FoundStory;
mediaAreaStarGift#5787686d coordinates:MediaAreaCoordinates slug:string = MediaArea;
mediaAreaUrl#37381085 coordinates:MediaAreaCoordinates url:string = MediaArea;
```

| Вопрос | Установленная граница |
|---|---|
| Кто опубликовал? | [FoundStory.peer](https://core.telegram.org/constructor/foundStory) — publisher; соответствующая entity находится по typed ID в `users/chats`. Это не gift owner. `story.from_id`/`fwd_from` не подменяют publisher. |
| Где точный подарок? | [MediaAreaStarGift.slug](https://core.telegram.org/constructor/mediaAreaStarGift) — официальный slug без угадывания namespace. Другие пути: mediaAreaUrl.url, caption с MessageEntityUrl/MessageEntityTextUrl. Caption entity offsets — UTF-16; наивный Python slice после emoji ломает ссылки. |
| Какой момент времени? | [StoryItem.date](https://core.telegram.org/constructor/storyItem) — время публикации; `edited`, `expire_date`, `min`, `public`, `caption`, `entities`, `media_areas` доступны в полном StoryItem. Это не craft_time. StoryItemDeleted/Skipped и min нельзя объявлять полным отрицательным результатом. |
| Нужен Premium/платёж? | В методе отсутствует allow_paid_stars, а в проверенных TDLib handlers нет Premium-check. Core публикует HASHTAG_INVALID, не Premium gate. Это основание для бесплатной bounded пробы; принятие именно текущего nonPremium аккаунта ещё не проверено. При Premium/paid/flood error остановиться, ничего не покупать. |
| Пометит просмотр? | Документированный view/read путь использует отдельные [readStories](https://core.telegram.org/method/stories.readStories) и [incrementStoryViews](https://core.telegram.org/method/stories.incrementStoryViews). Examined SearchStoriesQuery их не вызывает. Raw metadata search по этому контракту не является просмотром; серверная невидимость экспериментально не проверялась. Оба write-метода, UI-openStory, reactions и загрузка media исключены. |
| Можно ли получить профиль? | Только `FoundStory.peer=PeerUser` с matching полноценным User, usable access_hash и public full StoryItem даёт кандидата InputPeerUser. Min/empty/deleted entities или отсутствующий hash пропустить, не подбирать. [GetSavedStarGifts](https://core.telegram.org/method/payments.getSavedStarGifts) читает доступные профильные подарки известного peer; exclude_hosted=True отделяет hosting. Наличие подарка у publisher не заменяет совпадение с raw gift.owner_id. |

**Различие документации и клиента:** core требует hashtag без `#`, однако pinned
[TDLib search_hashtag_posts](https://github.com/tdlib/td/blob/03220f6b3043c6fd7785fbf0901d63f19ad19974/td/telegram/StoryManager.cpp#L3235)
удаляет необязательный префикс и затем передаёт в raw метод снова `#`/`$`.
Основному исполнителю: сначала documented `hashtag='крафт'`; если именно
HASHTAG_INVALID, допускается одна учитываемая в бюджете проба `'#крафт'`. Не превращать
нулевую выдачу в бесконечный подбор тегов. `area=MediaAreaStarGift` для поиска подарка
**не поддержан контрактом**: search area допускает географическую location/venue.

Протокол<=7RPC: первый search `hashtag='крафт', peer=None, area=None, offset='',limit=20`;
второй search — один другой тег `craft` либо описанная выше проверка encoding.
Без дополнительных запросов извлечь максимум3 точных slug и максимум2 неизвестных
public PeerUser publishers. До3 getUnique проверяют gift state; до2 getSavedStarGifts
first-page `limit=20, exclude_unlimited=True, exclude_hosted=True` проверяют
соответствующие доступные профили. Итого2+3+2=7; пустые слоты не надо тратить.
Не вызывать auto get_input_entity с неучтёнными RPC, exportStoryLink/readStories/
incrementStoryViews/getAllStories. Последний является списком контактов/подписок,
не глобальной альтернативой search. Gate/cooldown общий с существующим Reader.

Приёмка: отдельно считать неизвестных publishers, exact slugs, raw crafted matches
и фактические `gift.owner_id == publisher peer` для того же instance ID. Если owner_id
скрыт или другой — сохранить hidden/different, не назначать publisher владельцем.
Если story не содержит gift link, профиль может дать новые экземпляры, но нельзя
утверждать, что конкретная story рассказывала именно об этих подарках. Первое
crafted-наблюдение остаётся historical. Ноль результатов означает лишь, что один
тег и одно окно поиска не дали кандидатов; охват stories без hashtags, приватных,
просроченных и скриншотов без ссылок этим методом не установлен.
