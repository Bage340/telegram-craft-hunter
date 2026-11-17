# Второе задание: результат на 17.11.2026

Следующее проверенное продолжение: [SECOND_TASK_FINAL_REPORT](SECOND_TASK_FINAL_REPORT.md) —
live human-owner/платные условия,20+3 минуты, исправленные run metrics, новая проверка источников.

Это актуальное дополнение к историческому STAGE_13_REPORT от 16.11. Пользовательская
сессия, выделенный бот и база сохранены; проект продолжен без переписывания.

## Что работает и реально проверено

| Часть | Фактическая приёмка |
|---|---|
| Бот/форум | @Craft_Hunter_bot, три приватные темы; прежние доставки5/6/7 и новая диагностика Флиппинг message10 подтверждены Bot API. |
| Portals | Собственный бесплатный ключ получен через официальный mini-app/partner flow и сохранён в user-bound DPAPI. Передача с телефона не нужна. |
| Рыночные чтения | Ограниченные live серии: config HTTP200, ask20, bid20, purchase20. GET-only transport, free limit1rps, кэш >=30s. |
| Идентичность | Отдельная серия: 3 текущих ask сопоставлены с официальными slug/model/backdrop через 4 MTProto-чтения, включая проверку собственного аккаунта. |
| Paper | 20 реальных ask проведены через persistent paper pipeline; подходящих scope-bid0, accepted0, pending alerts0. Это корректный отказ, не доказательство прибыльности. |
| Доставка paper | Durable outbox связан с ForumRouter. Accepted/expired/uncertain/no-replay проверены офлайн; реальный ACCEPT-сигнал не отправлялся, таких возможностей не получено. Диагностика помечена отдельно. |
| Tonnel | Бесплатный публичный replay: реальный документ и sale/listing/buy_offer HTTP200. Исторические события не превращаются в текущий стакан или свежий craft. |
| Визуальный каталог | 100 реальных сочетаний, 84 уникальных model thumbnails, 100 палитр; offline precompute0,9715s. Без калибровки все100 UNKNOWN. |
| Владельцы | Дополнительный контроль:6 unique,9 resale, own profile0. У6 unique:3 display-only и3 wallet-only; у9 resale —9 display-only. Wallet не превращён в Telegram ID. |
| Новый монитор | Установленный runtime отработал65,004s:8 gift/catalog/attribute RPC, ошибок0, новых подтверждённых крафтов0. RTT8 RPC 70,0–419,6ms. |
| Desktop | 1_working/2_github/3_run; installed wheel и отдельная runtime .venv. Реальные start/idempotent start/stop/restart/market pass успешны. |
| Сохранность | При переносе SHA-256 пяти DPAPI-файлов совпали,9 SQLite quick_check=ok,199 snapshots сохранены. Последующие штатные сохранения сессии могут менять её ciphertext. |

## Данные и границы измерений

Для Portals подтверждён официальный [partner API](https://docs.portals.tg/developers/api/)
и [официальный bot/mini-app](https://docs.portals.tg/security/official-links).
Текущий free plan: price0/max_rps1; он обозначен read_write, поэтому сам ключ
нельзя объявлять по умолчанию read-only. У нашего ключа write_access_from=null;
дополнительно клиент допускает только фиксированный список GET-путей.
Ключ не ротировался, платные планы и финансовые операции не выполнялись.

Реальные схемы отличаются от части опубликованных примеров: bid envelope
`offers` и scope-object; у history входной фильтр `action_types=buy`, выходной
тип `purchase`. Restrictive bid Enderman+Black не подходит другому model/backdrop.
В конфиге наблюдались commission0.02, offer_fee0.01, withdrawal_fee0.3; это
не полная проверка all-leg расходов. Неизвестное не подставляется нулём.
Единица Portals GRAM не конвертируется автоматически в TON/Stars; Tonnel TON
сохраняется отдельно. MRKT остаётся unavailable, проверенного контракта нет.

Обычный Python HTTP получал403; обычный установленный Chrome с тем же текущим
proxy смог выполнить разрешённые чтения. Stealth, CAPTCHA solver, обход
авторизации и смена proxy для обхода блокировки не применялись. Во время
read-only серий скрипты страниц отключены, cookies не передаются, storage/traces
и скриншоты секретных страниц не создаются. Первый вызов включает запуск Chrome
и bootstrap: наблюдались1,75/2,80/17,65s. Последующие warm request processing
в выбранных сериях84,5–197,6ms. Это не время поиска свежего крафта, не сеть
в чистом виде и не статистическая p95; холодный запуск существенно колеблется.

Новый65s monitor report содержит cumulative request_count581. Для текущей серии
взяты строки requests строго между её run_start/run_end:8, а не581. Один
начальный account check выполняется до окна и в эти8 не входит. Точных craft_time
и независимой совокупности нет: craft latency, глобальный recall, missed rate и
false-positive rate остаются unknown. Исторические crafted-снимки не считаются
новыми успешными крафтами.

## Разработка, репозиторий и запуск

Подробно: [DESKTOP_WORKFLOW](DESKTOP_WORKFLOW.md), [TASKS](TASKS.md).
Единственное место редактирования —1_working. Чистый2_github получает allowlisted
source и SHA-256 manifest после проверки реальных секретов в памяти.3_run содержит
установленное приложение и единственный data. Старые пути сохранены junctions.
Экспорт отклоняет поддельные .git/drive-relative/ADS/parent paths и ручные изменения;
найденная независимым reviewer проблема удаления .git/config исправлена RED→GREEN.

GitHub CLI уже авторизован под Bage340 (Windows keyring). Приватный репозиторий
создан, isPrivate=true проверен;6 Issues и milestone оформлены. Дополнительное право
workflow подтверждено, push в main выполнен. Первый серверный CI44024893249 — success:
тесты, Ruff check/format и pip check. Секреты и пользовательская data на CI не передавались.
Локальный Git и исходники подготовлены; publish_github.ps1 создаёт только
`Bage340/telegram-craft-hunter` private, проверяет visibility до push и создаёт
6 русскоязычных задач с дедупликацией. Публикация не выполняется в public origin.
CI с закреплёнными SHA официальных checkout/setup-python проверяет Python3.13,
pytest/Ruff/pip check; его реальный запуск и результат проверены через GitHub API.

START запускает только обработчик команд/кнопок на12 часов. Автозагрузка,
Windows-служба и туннель не устанавливались. Gift-монитор запускается отдельно
ограниченным временем и бюджетом; нельзя говорить, что идёт глобальное наблюдение.

## Проверки и что остаётся открытым

Финальный результат pytest/Ruff/pip и номера локальных коммитов фиксируются в
DESKTOP_STATUS.md после последней сборки. Независимый source review обнаружил
одну Important-проблему manifest; добавлены regression tests и исправление.
Aislop0.18.1: полный src scan80/100, security0; один false positive на ограниченном
повторном clipboard-вводе (3попытки),22 warnings о размерах/dispatch/фиксированных
официальных URL/намеренном redaction. Отдельный Ruff проверяется непосредственно
из .venv, поскольку глобальный PATH Aislop его не видел.

**Техническая часть существенно продвинута; коммерческая стратегия не принята.**
Остаются: независимый свежий craft; доступные владельцы-люди; точная исполнимая
экономика/маршруты; калибровка визуальных grades; MRKT/current Tonnel; длительная
приёмка и независимая выборка охвата. Их нельзя закрыть выдуманными измерениями,
покупкой без разрешения, обходом приватности или переклейкой исторических событий.
