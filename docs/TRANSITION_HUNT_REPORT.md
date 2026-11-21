# Поиск настоящего перехода в crafted — 21.11.2026

**Статус: реальный30-минутный опыт выполняется. Свежий крафт пока не подтверждён.**
Этот документ продолжает PUBLIC_DISCOVERY_REPORT, а не объявляет главную цель
выполненной. Живые результаты17.11 ниже отделены от нового запуска21.11.

## Новый эксперимент

`craft_hunter.transition_hunt` самостоятельно получает первые20 пригодных для
крафта обычных подарков каждой из двух коллекций. ID коллекций получены реальным
каталогом17.11: Myth Mask5775966332847654507, Resistance Dog5832279504491381684.
Числовые номера подарков не генерируются. Известные старые slug не перебираются.

Порядок официальной выдачи по умолчанию — последнее изменение resale price,
не покупка и не крафт: [официальный контракт](https://core.telegram.org/method/payments.getResaleStarGifts).
Исчезновение с первой страницы служит только причиной одного getUnique. Только
ordinary/unburned gift того же ID, уже без native resell_amount, допускается
в очередь наблюдения. Максимум6 таких подарков, TTL15min; страницы каждые>=60s,
каждый gift>=30s после завершения предыдущей попытки. До4 departure checks за
цикл, до60 разных проверенных экземпляров и до240 физических RPC за запуск.
30min — верхняя граница; бюджет/FloodWait могут остановить опыт раньше.

Для подтверждения нужны собственный ordinary/unburned снимок, затем два
совпадающих crafted/unburned чтения с тем же slug/instance/collection/model
fingerprint. До второго чтения переход не считается подтверждённым. Передний
снимок, оба задних и времена сохраняются отдельно от перезаписываемого snapshot.
craft_time остаётся NULL, сохраняется окно перехода. Устаревшее широкое окно
не является свежим торговым кандидатом. После свежего подтверждения вызывается
существующая account-specific contact policy; уведомления этого опыта отключены.

Тонкий capture-reader использует тот же ответ Monitor.inspect для raw listing
evidence, не удваивает getUnique. Reader получил max_attempts=1 для опыта, чтобы
сетевой retry не делал повтор через2s в обход30/60s gate. Прежний default3 для
других сценариев сохранён. FloodWait не провоцируется и не обходится.

Каждый запуск требует НОВУЮ dedicated DB внутри data/secure-discovery. Защищённые
пути/hardlinks/непомеченные БД отвергаются существующим guard до ACL/Store.
Прерванные in-memory очереди пока не восстанавливаются; повторное использование
старой БД отклоняется, прежние наблюдения сохраняются. Heartbeat после аварийного
kill может остаться running: он считается живым только вместе с актуальным
возрастом и реально проверенным процессом. Это эксперимент, не24/7 service.

## Что реально выполнено до длинной серии

17.11, отдельный pilot14RPC: каталог, две native for_craft страницы по20 обычных
gifts и5 внешних конкретных claims. Все5 getUnique подтвердили claimed craft-model;
у4 native resale price отсутствовал, у1 присутствовал. Все5 owner UNKNOWN.
Собственного ordinary-before у этих5 нет: они НЕ считаются свежими открытиями.

17.11, отдельный public-profile pilot9RPC: два публичных username из суточного
рейтинга крафтеров разрешены официальным Telegram. Получены100+28 saved gifts,
из них127 unique:112 ordinary,15 crafted; raw owner совпал для127 экземпляров.
Оба разных человека имеют PAID_MESSAGES. Их DM не тестировался; в торговые
уведомления они не допускаются. Первая страница одного профиля неполна: reported244.
Эта выборка не относится к неизвестной глобальной совокупности и не датирует craft.

21.11 публичные Telegram NFT-страницы3 новых сегодняшних claims тоже прочитаны:
все3 display-only, без публичной profile-ссылки. Имена/username не угадывались.

## GiftSniper: архитектурное наблюдение вместо рекламной гипотезы

Обычный Chrome без входа реально открыл публичный UI17.11 и повторно21.11.
Маршруты /mythmask и /redo -> Статистика -> Крафты показали конкретные номера,
модели, историю и пояснения. Никакая авторизация/token/storage extraction не нужна
и не выполнялась. Публичный JS/загруженные UI requests изучены только как evidence;
никакой client для закрытого backend или зависимости детектора не создан.

Пояснения интерфейса прямо описывают реконструкцию входов по времени сгорания и
последнему известному владельцу. Для Myth Mask UI предупреждает, что итог может
появиться через полчаса и позже. Это собственные заявления UI, не измеренная нами
latency и не полный аудит серверной реализации. У5 проверенных результатов модель
совпала с Telegram, но pre-state и серверное craft_time не получены. История
стороннего сервиса не даёт оснований обещать независимый global push1–2s.
Первичный источник: [публичная история коллекции](https://giftsniper.com/mythmask).

Новая контрольная поверхность — [Craft Alerts by Gift Satellite](https://t.me/s/craftalerts):
HTTP200 обычным Python, отдельные Gift crafted/Gifts burned сообщения. Это чужой
индекс, его публикации не используются в native отборе. Utility public_controls
сохраняет только external_craft_claim/external_burn_claim, post URL/date, slug и
observed_at; всегда fresh_proven=False/craft_time=None, без owner inference.
Mixed craft+burn post отвергается как неоднозначный. Exact t.me URLs, лимит1MB,
одна попытка GET без cookies/auth, redirect отклоняется до второго dispatch.
Публичная дата сообщения — не независимое время фактической операции.

## Проверенные и исключённые обходные гипотезы

- getUniqueStarGiftValueInfo.initial_sale_date/last_sale_date относятся к продажам,
  не крафту: [официальные поля](https://core.telegram.org/constructor/payments.uniqueStarGiftValueInfo).
- getStarGiftAuctionAcquiredGifts — выигрыши нашего пользователя, не все чужие.
- getSavedStarGift(InputSavedStarGiftSlug) ограничен контролируемым владельцем:
  [контракт](https://core.telegram.org/method/payments.getSavedStarGift). Массовая
  batch-проверка чужих slug этим методом не запускалась.
- savedStarGift.date — reception date, can_craft_at — допуск будущей операции:
  [структура](https://core.telegram.org/constructor/savedStarGift). Не craft_time.
- В разделе [purchase offers](https://core.telegram.org/api/gifts#collectible-gift-purchase-offers)
  offer_min_stars гарантирует owner_id: полезно для приоритета чтений. Это не
  признак human/free DM, не свежесть и не разрешение отправлять оффер. В40 native
  candidate rows pilot17.11 публичных owner_id и offer_min было0.

## Проверки кода и сохранность

670 pytest PASS, Ruff check/format102files и pip check PASS. Независимый targeted
review принял native hunt после43tests и дополнительно public-controls после12tests.
Найденные mixed-post и redirect defects воспроизведены RED и исправлены GREEN.
Aislop0.18.1:81/100, security/lint/format0, fixable0. Новые advisory warnings:
498-line experiment module и фиксированный канонический t.me URL; рассмотрены,
правила не отключены. Исходный clipboard false positive остался историческим.

На старте нового опыта основная БД199 snapshots/quick_check=ok. Main получает
только запросы/shared cooldown; snapshots/events нового опыта находятся отдельно.
Сессия, бот, топики, существующие market-модули сохранены; flipping paused.
Покупок, craft calls, переводов, офферов, DM владельцам и paid search нет.

## Воспроизведение

Из1_working, когда другая user-session серия завершена:

```powershell
$craftRunLabel = Get-Date -Format yyyyMMdd-HHmmss
.\.venv\Scripts\python.exe -m craft_hunter.transition_hunt --gift-id 5775966332847654507 --gift-id 5832279504491381684 --seconds 1800 --database "data/secure-discovery/native-departure-$craftRunLabel.sqlite3"
```

Конфигурация и DPAPI-сессия уже локальны. CLI выводит только aggregate metrics,
а heartbeat/summary и proof остаются в защищённой data, не в GitHub. Нового login,
туннеля и ручных действий пользователя не требуется.
