# Поиск настоящего перехода в crafted — 21.11.2026

**Статус:30-минутный native опыт, поздний кандидат, batch и расширенная
проверка community yield завершены. Свежий крафт не подтверждён.**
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

## Реальный native departure run21.11

30min00.011s,162 явных RPC через shared Reader:60 resale pages,101 getUnique,
1 self-check. Получено1200 строк страниц с повторами,35 разных departure probes.
31 остался listed,4 действительно ordinary/unburned без native resale price.
Сделано66 последующих watch checks;1 подарок вернулся на страницу продажи,
2 истекли по TTL без крафта. Четвёртый появился за25s до deadline и был
right-censored. Его исходное15min окно продолжено в отдельной БД после освобождения
той же сессии; ordinary-before перенесён с исходным временем, не новым.
Дополнительные484.224s/18RPC,17 gift checks,0errors: подарок снова выставлен
на native resale, наблюдение завершено без крафта. TTL не продлевался.

Crafted candidates0, подтверждённых переходов0, service events0, ошибок0,
уведомлений0. Это результат выбранной динамической когорты; никогда невыставленные
подарки и другие пользователи этим источником не охвачены. Независимой полной
совокупности/server craft_time нет: global recall иcraft latency UNKNOWN.

RPC processing (не craft→detect), percentile nearest-rank:

| Метод | n | p50 /p90 /p95 | min–max |
|---|---:|---:|---:|
| GetResaleStarGifts | 60 | 203.22 /233.24 /245.87ms |160.48–269.39ms|
| GetUniqueStarGift |101|74.22 /121.53 /144.23ms|68.85–375.17ms|

Средняя частота0.090 explicitRPC/s. Protocol traffic/connection initialization
Telethon отдельно не измерялись. Три снимка обоих процессов (launcher+worker)
дали78.04–78.42MiB суммарного RSS, это не непрерывно измеренный peak. CPU между
первым и третьим снимками:6.5625CPU-seconds за1189.77s wall, примерно0.55% одного
ядра в этом интервале. Не показатель нагрузки всего HOME-PC и не24h SLA.
Основная БД после серии:199 snapshots/quick_check=ok.

## Независимый public-community seed21.11

Официальные [ссылки Portals](https://docs.portals.tg/security/official-links)
публикуют players chat @portals_gamers. Сервер действительно разрешил его историю
без join:50 сообщений,10 User entities,2 подходящих реальных автора с collectible
emoji status. Собственный аккаунт исключён по реальному Telethon is_self.

Это новый источник кандидатов через собственный Telegram API, без индексатора:
[emojiStatusCollectible](https://core.telegram.org/api/emoji-status#collectibles-as-emoji-statuses)
даёт slug/collectible_id, но статус разрешён owned OR hosted gifts. Wearer не
назначается владельцем. Только авторы реально полученных Message.from_id,
не все упомянутые entities, и только полноценные !min/!bot/!deleted users с hash.

Два профиля exclude_hosted=True дали50/494 (неполная страница) и1/1 gifts.
У первого status gift не найден в этой странице: это UNKNOWN, не доказанный host.
Зато там10 ordinary craft-enabled gifts с raw owner_id==автор. У второго status
gift совпал с ID/slug и владельцем; пригодных обычных исходников0.
Один ordinary baseline проверен getUnique и трижды перечитан за3min:
190.703s/9RPC, ошибок0, свежих переходов0. Платных операций, join и read receipts0.
Контактные условия не запрашивались: fresh target не возник, FREE не заявлен.

История читается единственной ограниченной GetHistory first page<=50 только
InputPeerChannel после проверки публичной supergroup. Private user peers,
неограниченный limit и произвольная пагинация отвергаются Reader до dispatch.
Результаты не доказывают доступ к любому public group: CHANNEL_PRIVATE означает
остановку без join/обхода. Проверенный CLI: scripts/community_seed_probe.py.

Новая оптимизация: profile_hunt сравнивает все подходящие owned gifts первой
страницы одним RPC. Ограничения:<=2 автора,<=50gifts/page,>=30s после ответа,
<=10min/80RPC. Собственный ordinary-before, crafted профильный ответ и отдельный
совпадающий getUnique сохраняются как proof; исчезновение остаётся UNKNOWN.
Новый crafted при смене профиля/владельца без собственного before не является
переходом. Контактные условия при отсутствии fresh candidate не запрашиваются.

Первый запуск batch21.11 прерван вместе с исполнявшей его сессией: последнее
сохранённое heartbeat546.880s/21RPC,18 profile pages,36 observed rows с повторами,
один автор/два разных ordinary gifts,0events. Процесс отсутствует, финального
summary нет: это НЕ завершённый600s run. SQLite quick_check=ok,2 snapshots.
Исходные heartbeat/DB сохранены; отдельный recovered.json явно отмечает interruption.
Повторный запуск завершён в новой БД:600.009s/23RPC,20 profile pages,
40 observed rows с повторами,2 разных ordinary gifts,0events/0errors/0notifications.
**Важная коррекция:** оба ordinary gifts имеют gift_id5999277561060787166,
которого нет в двух исследуемых craft collections. Подходящих входов0: эти600s
проверили discovery/plumbing, а НЕ наблюдение пригодной крафт-когорты.
Это ограничение найдено по сохранённым snapshot, не скрыто общим ordinary count.

Исправлено по TDD: summary отдельно считает supported_ordinary_inputs. После
успешной первой страницы всех выбранных профилей при0 подходящих входов и0 pending
run завершится no_supported_inputs. Ошибка страницы не выдаётся за пустую
страницу, pending verification не теряется. Неполный first page не доказывает
отсутствие подарков ниже; статус относится только к выбранным страницам.
После исправления ещё один live bootstrap:3RPC/4.453s/no_eligible_authors,
ошибок0. Первая исправленная live-проба не дошла до zero-supported branch, потому что
подходящих emoji authors уже не было. После установки runtime отдельная реальная
проба дала1 автора/2 gifts:4RPC/6.401s/no_supported_inputs,0errors. Теперь ранний
выход проверен и регрессией, и настоящим установленным кодом с прежней сессией.

Profile GetSaved processing n20: p50/p90/p95=89.15/101.18/103.88ms.
Это время чтения ответа, не задержка обнаружения крафта.

### Расширенная проверка отбора без emoji

Гипотеза тоже реально проверена, а не оставлена только планом: последние50
сообщений,<=8 настоящих авторов с полноценными User/access_hash, без self/bot/min/
deleted и без вступления. Восемь публичных first pages дали0,0,0,0,0,9,0,2 gifts:
11 unique gifts у2 авторов с raw owner==author,0 ordinary inputs из нужных коллекций.
11RPC/20.413s,0errors, no_ordinary_inputs. Длительный пустой watch не запускался.
Private research script data/recon/community_yield_hunt.py использует тот же
протестированный ProfileHunt, максимум2 richest profiles/65RPC/690s total.
Частные ответы/peers в GitHub не публикуются.

### Новый owner control

Отдельно8.603s/5RPC: тот же native discovery, публичная профильная запись и
getUnique. Профильный owner_id не подтверждён прямым gift response (в контрольном
результате OWNER_CHANGED_OR_HIDDEN). Это НЕ подтверждённая смена владельца и НЕ
доказанный свободный контакт. Stop до GetUsers/contact requirements; требования
нового владельца не измерены, FREE0. DM/payment/notification0. Сохраняется строгий
production gate OWNER_UNKNOWN; имя из отображения не используется как личность.

## Исторические пилоты17.11 и отдельные контроли21.11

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

Пять законченных HTTP-сэмплов за300s дали25 неизменившихся claims (7 craft,
18 burn из20 сообщений),0errors. Их последнее post_time1795225855 предшествует
native окну: контроль не дал независимой внутриоконной совокупности.
Один ранний сэмпл сохранён отдельно как interrupted ради исправления redirect guard.
GiftSniper UI после native опыта показал5 craft claims с заявленным временем внутри
его окна. У нас нет их ordinary-before и независимого craft_time: это НЕ пять
доказанных пропусков и НЕ denominator для recall. Внешние claims не используются
детектором и не принимаются за истинное событие без собственной проверки.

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

705 pytest PASS, Ruff check/format198files и pip check PASS. Независимый targeted
review принял native hunt, public-controls, community seed и batch profile detector.
В batch review устранён ложный переход между двумя владельцами; regression прошёл.
Найденные mixed-post и redirect defects воспроизведены RED и исправлены GREEN.
Aislop0.18.1:81/100, security/lint/format0, fixable0. Ruff отдельно проверен явным запуском.
Новые advisory warnings: длина двух experiment modules и канонический t.me URL; рассмотрены,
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
.\.venv\Scripts\python.exe -m craft_hunter.profile_hunt --seconds 600 --database "data/secure-discovery/profile-batch-$craftRunLabel.sqlite3"
```

Конфигурация и DPAPI-сессия уже локальны. CLI выводит только aggregate metrics,
а heartbeat/summary и proof остаются в защищённой data, не в GitHub. Нового login,
туннеля и ручных действий пользователя не требуется.

## Вывод для главной цели

Публичная история чата действительно даёт ранее неизвестных авторов, а их
публичные профили — owned gifts без обязательного листинга. Это проверенная
альтернатива числовому перебору, но не глобальный поток событий. Фильтр collectible
emoji оказался узким: в новых50 сообщениях подходил только один автор с2 gifts.
Не следует переносить10 обычных входов другого автора из раннего пилота в охват
нынешней пробы. Наблюдённые экземпляры и повторные строки считаются отдельно.

Отбор без обязательного emoji измерен выше: в этой странице подходящих входов0.
Следующий технический шаг — ограниченное пополнение когорты из других явно
официальных публичных craft-сообществ с измерением actual ordinary inputs/RPC,
затем более длительное наблюдение только продуктивной когорты. Положительный
ранний pilot показывает существование таких профилей, но нынешний чат в новом
временном срезе не даёт их автоматически. Это исследовательская гипотеза,
не реализованный global detector и не90% охват.
При M профильных страницах/цикле и интервале I средний Reader должен выдерживать
M/I RPC/s; при shared2s gate нижняя граница установившегося цикла>=2M секунд (без дополнительных ожиданий).
Даже50 страниц требуют>=100s/цикл, что несовместимо с глобальной целью1–5s.
Время самого крафта, невидимые пользователи и глобальный recall остаются UNKNOWN.

## Пять ответов по приёмке

1. **MRKT без Partner API:** пока нет принятого подключения. Последняя реальная
   WebView-проба17.11 — empty DOM/JS startup error;21.11 повтор не выполнялся,
   цены и разрешение на continuous reading не заявлены. Portals fallback сохранён.
2. **Автоматический FREE-human filter:** реализован через официальные account-specific
   требования и свежий peer/owner. Бесплатность не гарантирует доставку. Положительный
   live FREE-case всё ещё не получен; новый owner control остановился до contact RPC.
3. **Сколько реальных владельцев прошло:**0. Ранние2 разных человека PAID_MESSAGES;
   новые profile peers не становятся подтверждёнными direct owners автоматически.
4. **Fresh unknown craft:**0. Ни native, ни community не дали собственного подтверждённого
   ordinary→crafted перехода. Внешние claims не подменяют такой результат.
5. **Самый перспективный шаг:** расширять разрешённый динамический seed по измеренной
   отдаче, отбрасывать0-supported профили до долгого polling и сравнивать профильные
   batch pages с direct подтверждением. Бесплатный глобальный push не найден.

Главная задача #1 остаётся OPEN. Все текущие серии ограничены;24/7 monitor,
автоперезапуск после reboot, глобальный recall и latency1–5s не приняты.

## Установленная версия21.11

52 Python-модуля installed package совпали SHA-256 с1_working, private entries
в wheel0. Wheel SHA-256:c6cc011a1474a7581301eadf57a5f722c17ab6f0a5d00984202caf38ca45ff77.
Предыдущий wheel сохранён в3_run/data/release-backups. Основные199 snapshots,
main/bot quick_check=ok,3 ready topics сохранены. Обработчик команд запущен на12h;
это не утверждение о24/7 крафт-мониторе. Текущие bounded серии завершены.
