**Обновление22.11:** описанный ниже час завершён:3600.048s watch/259RPC/0fresh/0errors, control19 SENT. Нативный отбор и новые источники: [NATIVE_INPUT_REPORT](NATIVE_INPUT_REPORT.md). Ниже сохранён снимок21.11 до его завершения.

# Продолжение охоты: отдача публичных источников21.11.2026

Главная цель — собственное наблюдение свежего successful craft ранее неизвестного
пользователя. Исторический crafted/чужой post timestamp не являются результатом.
Этот документ продолжает TRANSITION_HUNT_REPORT, а не закрывает исследование.

## Дополнительный native departure: завершён

Второй30min run установленной версией действительно закончился по deadline:
1800.015s/92 explicitRPC,60 resale pages/1200 rows с повторами,30 разных
departure probes,1 ordinary/unlisted admission,1 follow-up. Обычный подарок
снова получил native resale price. Active watches/pending/confirmed transitions0,
ошибок0, SQLite quick_check=ok. Завершение и сводка в control подтверждены,
message17. Никакого числового перебора ID, покупки или owner DM.

В двух native30min сериях162+92=254RPC,35+30=65 probe episodes,
4+1=5 admission episodes. Это НЕ65 гарантированно разных gifts и НЕ5 разных
владельцев: пересечение между запусками не измерено. Новых подтверждённых craft0,
RPC на craft не вычисляется. Источник отбирает исчезнувшие с первой страницы
объекты; большая часть остаётся listed, то есть это не надёжный поток покупок.
Третий одинаковый native run вместо улучшения отбора не запущен.

## Обсуждение официального Portals channel

[Официальные ссылки](https://docs.portals.tg/security/official-links) подтверждают
@portals_community и @portals_gamers. Одно metadata-чтение
[channels.getFullChannel](https://core.telegram.org/method/channels.getFullChannel)
после native resolve/self-check:3RPC/4.298s, linked_chat_id отсутствует.
Связанный публичный discussion source этим способом не найден, join не выполнялся.

Read-only transport теперь принимает только явный InputChannel с положительным
целым ID/ненулевым целым hash, копирует request и nested peer перед ожиданием.
Empty/from-message/wrong peer и ошибочные поля не должны доходить до dispatch.
Финансовые методы не добавлены. Наличие этого метода не доказывает publicness:
вызывающий код отдельно проверяет username/серверную identity и останавливается
на CHANNEL_PRIVATE, без вступления и обхода доступа.

## Более широкий Portals sample

Следующая independent проба убрала emoji requirement и подняла cap до24 реальных
авторов latest50 messages. Фактически подходило6 authors, не24. Их first pages:
3,0,2,9,0,0 rows; всего14 gifts,11 raw owner matches,0 supported ordinary inputs.
9RPC/16.378s, ошибок0/no_ordinary_inputs. Страницы полные по count/offset.
Длительное пустое наблюдение не началось. Ранее8-author проба сохранена отдельно;
эти11 gifts нельзя складывать с прежними11 как независимые экземпляры.

У коллекции двух найденных ранее ordinary gifts5999277561060787166 актуальные
upgrade attributes проверены native методом:52 модели,0 с crafted flag,
2RPC/2.626s включая self-check. Её исключение основано не только на старой
константе. Это targeted проверка реально наблюдавшегося типа, не перебор NFT IDs.

## Счётчики атрибутов: не индивидуальный craft stream

Проверены две collection-level поверхности без чтения массовых gift IDs:
5RPC/8.252s, limit1, attributes_hash0 и один model-filter на каждую коллекцию.

| Коллекция | Resale count | Сумма model counters | availability_issued | Counter выбранной craft model / filtered resale count |
|---|---:|---:|---:|---:|
| Myth Mask |15270|15269|157110|12/12|
| Resistance Dog |1081|1081|13330|5/5|

Официальные [resale fields](https://core.telegram.org/constructor/payments.resaleStarGifts)
относятся ко всей выдаче, не только текущей странице. Но это не означает все
невыложенные gifts. В этой пробе counters соответствуют масштабу resale, а
выбранные model counts совпали с filtered resale count. Разница1 у Myth Mask
не объявлена точной синхронностью: индекс/состояние могли измениться между чтениями.
Дельта счётчика не даёт slug/owner, не отличает craft от listing/delisting.
Глобальный successful craft source и новое индивидуальное событие не доказаны.

## Новый источник: официальный Tonnel chat

[Официальный канал](https://t.me/s/tonnel_en) прямо ссылается на @tonnel_chat;
сам [чат](https://t.me/tonnel_chat) указывает @tonnel_chat_ru. Используются
официальные Telegram metadata/history/profile reads, не API Tonnel и не индекс
craft events. Никаких marketplace tokens/авторизации/join/participant enumeration.

Первый английский sample latest50 сообщений дал20 подходящих реальных authors
из cap24. Два профиля выбраны по числу собственных ordinary gifts двух проверенных
craft collections: суммарно4 потенциальных inputs. Собственные selection-page
baselines переданы ProfileHunt до следующего polling, last_read сохранён.
Это настоящая непустая когорта, в отличие от предыдущего неподходящего batch.
Одна selected page26/26,9 raw owned matches; другая50/253,49 raw owned matches,
неполная. Не все подарки профиля совпадают с owner, остальные исключены.

Английский опыт завершён:644.502s total,44.455s отбор +600.047s наблюдение,
63RPC (self1/resolve1/history1/source profiles20/watch profiles40),0errors/0events.
На20 source pages454 rows,381 raw owner matches,6 supported inputs; выбраны4.
Watch получил40 ответов/1520 rows/1160 owner matches с повторами. Engine counters
1596/1218 включают ещё2 переиспользованные baseline pages76/58, не новые RPC.
Не складывать их с source counts как независимые ответы. Финальный snapshot58,
из них4 supported ordinary. Остальные54 ordinary из других типов не counted inputs.

Русский опыт запущен уже публикуемым scripts/public_profile_hunt.py с правильным
source_channel=tonnel_chat_ru и тоже завершён:644.498s total,
44.460s отбор +600.038s watch,63RPC,0errors/0events/0disappearances.
20 authors,20 source pages293 rows/241 raw owner matches/3 supported inputs,
выбраны2. Выбранные страницы10/10 и50/81 (неполная),45 raw owned gifts,
2 supported ordinary. Watch40 replies/1200rows/900raw owner matches;
Engine1260/945 включает baseline60/45 без новых RPC.105 profile_owner_unmatched
включают baseline и повторы; это не105 разных подарков.

В двух выбранных когортах6 разных supported IDs у4 разных owners. Пересечений
между этими целевыми gifts0; выбранные owner IDs и gift IDs не пересекаются с
основными199 snapshots и сохранённым ranked-crafter pilot. Это проверка новизны
к этим двум локальным наборам, не ко всем прежним сырым ответам или всему Telegram.

Физический completion→следующий dispatch одной profile пары восстановлен по
чередованию двух profiles после20 seed reads, без ошибок/extra getUnique:
EN30.300–30.640s, RU30.263–30.695s,38 интервалов на каждый run.
Processing GetSaved (n60 каждый): EN p50/p90/p95=190.31/270.57/320.58ms;
RU149.79/265.46/305.78ms. Это время Reader RPC, не craft→detect.
Craft_time, detection/verification latency и global recall всё ещё NULL/UNKNOWN.
Native listing/межплощадочное отсутствие листинга этой когортой не доказано.

## Исправление provenance

Независимый review обнаружил жёстко заданный portals_gamers в будущем proof
ProfileHunt для нового источника. Исправлено explicit source_channel, проверка
username существующим validator, фактическое имя в summary и transition proof.
Synthetic переход tonnel_chat и5 invalid inputs воспроизведены RED→GREEN.

Завершённый английский опыт загрузил прежний module до исправления. Его исходный
script сохранён неизменённым, hot patch клиента не выполнялся. При0 transitions
неверного proof не создано; этот старый script больше не используется.
Публикуемый CLI/RU/hour передают source явно. Торговые alerts отключены.

## Границы

Источник самостоятельно даёт unknown authors, но лишь публично пишущих людей
с видимыми gifts, пригодными peer/hash и выбранной first page. Silent/hidden/неполные
профили и другие коллекции могут быть пропущены. Global recall UNKNOWN,
контролируемого server craft_time нет. Бесплатная контактируемость новых владельцев
пока не проверялась, FREE не заявлен. Market/offer/purchase calls0.
Активная разработка flipping остаётся приостановленной, main data сохраняется.

## Воспроизводимость, проверки и длительный опыт

scripts/public_profile_hunt.py входит в чистый GitHub export и не содержит
локальных секретов. --channel ограничен3 проверенными источниками; --database
обязателен и должен быть НОВЫМ защищённым experiment path. Существующая DPAPI
vault обязательна до paths/ACL/client; SQLite-session fallback не допускается.
Profile interval>=30s, одна попытка, shared gate и persisted FloodWait.
Default600s/95RPC; exact int30..3600, для длинного запуска cap300RPC,
общий timeout seconds+300s. Это наши ограничения, не обещанные Telegram лимиты.

```powershell
.\.venv\Scripts\python.exe scripts/public_profile_hunt.py --channel tonnel_chat --seconds 600 --database data/secure-discovery/new-public-trial.sqlite3
```

726 pytest PASS в разработке и чистом source export; Ruff check/format206 files и pip check PASS.
Независимый review82 targeted tests PASS после исправления source provenance
и отсутствующего protected-session preflight (оба воспроизведены RED→GREEN).
Source Aislop81/security/lint/format0, scripts83/security/lint/format0,
fixable0; новый CLI без diagnostics. Существующие size advisories и bounded
clipboard false positive рассмотрены, правила не выключены.

Следующий ЧАСОВОЙ опыт действительно запущен отдельным скрытым процессом на
HOME-PC: источник tonnel_chat, новая DB,3600s observation/3900s total/300RPC.
Первый heartbeat подтвердил2 выбранных профиля/4 supported inputs, observing,
ошибок0. Это старт и наблюдение, НЕ завершённый час и не приёмка SLA.
Собственный peak Working Set/CPU измеряет процесс через существующий benchmarks.
process_memory; health остаётся в private data. Локальный wrapper настроен
отправить только агрегат в собственную control-тему при подтверждённом узком
переходе или завершении. В сообщении нет gift/owner/price и торгового допуска.
Точные результаты появятся в private summary; гарантии доставки не подменяются
стартом процесса. Закрытый GitHub #1 остаётся OPEN по критерию fresh craft.

Следующая техническая гипотеза после этой серии — проверять исчезнувшие supported
profile inputs целевым getUnique: первая сущность крафта сохраняет ID и может
перестать показываться в профиле. Disappearance сама не успех; нужны прежний
ordinary-before и совпадающие crafted/unburned direct чтения. Такой fallback
пока НЕ реализован и на этих0disappearances не испытан.

Установленная поставка:52 Python module SHA-256 совпали с1_working, private
entries в wheel0, pip check PASS; rollback wheel сохранён. Новый wheel SHA-256:
6345fba1c800c5a4e5838b4ede2387535f97fc331a2ddba5c2c8de133287da53.
Обработчик команд после штатного перезапуска listening. Session не открывалась
вторым клиентом для проверки: текущий hour worker владеет ею и выполняет реальные
чтения; сохранность подтверждается его работой и отдельной основной DB проверкой.
