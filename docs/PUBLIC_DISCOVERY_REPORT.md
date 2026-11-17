# Независимый публичный поиск: результаты 17.11.2026

**Новый официальный источник кандидатов работает; свежий неизвестный крафт не
найден.** Добавлен и реально испытан глобальный поиск публичных постов и историй
без заранее известных ID, владельцев или подписок на каналы. Это частичная
альтернатива слепому перебору, не глобальный поток успешных крафтов.

## Реализовано и проверено

- `public_scout.py`: bounded CLI, защищённая существующая MTProto-сессия, отдельная
  экспериментальная SQLite, общий Reader/FloodWait/budget и существующий Engine.
- `public_posts.py`: точные NFT-ссылки, hidden TextUrl/UTF16/emoji, цитаты отдельно
  от собственного текста, серверные публичные broadcast peers, provenance/dedupe.
- `public_stories.py`: активные public StoryItem, caption/MediaAreaStarGift/URL;
  необязательный sample<=2 полноценных user peers. Access hash не угадывается.
- Источник никогда не присваивает publisher статус владельца. Профильный подарок
  проходит official owner/contact policy только при совпадении raw owner_id.
- `query` и `allow_paid_stars`, включая значение0, запрещены. Только hashtag.
  Повторная валидация после очереди, копия outgoing request, персистентный атомарный
  physical dispatch gate>=30s. У SearchPosts нет автоматического network retry.
- БД допускается только flat `data/secure-discovery/*.sqlite3`; защищённые main/
  control/vault paths, hardlinks/reparse points и чужие непомеченные БД отвергаются
  до изменения ACL/открытия на запись. Новые БД получают application_id1129531476.
- До10 логических проверок gift/reference/service за запуск, до2 profile samples;
  общий budget80 физических RPC. Profile read может дать<=5 снимков и требует
  дополнительных owner-policy RPC: это не10 RPC за весь запуск.1..5 циклов,
  до3 тегов, до20 записей на источник/тег,30s после завершения batch.

По [channels.searchPosts](https://core.telegram.org/method/channels.searchPosts)
поиск охватывает публичные каналы, где аккаунт не состоит. Полнотекстовый `query`
имеет отдельные Premium/free-slot/payment и manual-initiation условия и здесь
не используется. [stories.searchPosts](https://core.telegram.org/method/stories.searchPosts)
даёт глобальную hashtag-выдачу; [mediaAreaStarGift](https://core.telegram.org/constructor/mediaAreaStarGift)
может содержать точный slug. Наличие ссылки не удостоверяет крафт или владельца.

## Реальные серии

Все проверки ниже выполнены нашей защищённой пользовательской сессией. БД и
JSON остаются локально в `3_run/data/secure-discovery`, не публикуются.

| Серия | Длительность | Физические RPC, включая self | Успешные поиски / gated | Полученные записи с повторениями | Gift refs / fresh crafts |
|---|---:|---:|---:|---:|---:|
| Начальный scout,3цикла, posts+stories,3тега | 70.4170s | 14 | 13 /5 | 260 | 0 /0 |
| Guarded scout,2цикла, posts+stories,3тега | 30.2059s | 7 | 6 /6 | 120 | 0 /0 |
| Исправленный scheduler,2цикла, posts,1тег | 32.7168s | 3 | 2 /0 | 40 | 0 /0 |

Теги: `TelegramGifts`, `NFTGifts`, `крафт`; финальная пара — `TelegramGifts`.
420 записей — сумма страниц с повторениями, **не420 уникальных событий**.
Ошибок в трёх сериях0, profile samples0, новых FREE owners0, уведомлений0.
Финальная пара search dispatch разнесена на30.2537s, gate соблюдён. Перед этим
start-relative30s цикл мог приходить раньше разрешённого physical dispatch и
пропускался: это измеренная неэффективность, исправленная тестом и post-batch wait.

Начальные отдельные pilots вернули по20 постов и20 историй по `крафт`, по2 RPC
с self. Дополнительная диагностическая пара запросов объяснила нулевые candidates:
в20 TelegramGifts stories все public/pinned, все expired, users vector пуст,
usable access hashes0. В20 постах скрытых NFT TextUrl не было. Просроченные pinned
stories намеренно не выданы за свежие; неизвестные user peers не реконструированы.
Публикации/скриншоты без точного gift reference нашим parser не распознаются.

Детальные приватные артефакты: `global-hashtag-pilot.json`,
`global-story-pilot.json`, `source-shape.json`, `public-scout*.summary.json`,
`public-search.summary.json` и соответствующие `.metrics.json`/SQLite.
Первый `public-scout.sqlite3` оставлен как непомеченный исторический pilot;
новый защитный CLI его не переиспользует. Текущий default — `public-search.sqlite3`.

## Исторические авторские контроли — отдельная выборка

Собраны [первичные публичные посты](PUBLIC_CRAFT_CONTROLS.md), затем8 точных slug
проверены getUnique:9 RPC вместе с self. Это не независимый свежий live sample.

| Контроль | Текущее официальное наблюдение |
|---|---|
| MythMask-121102, MythMask-16407, ResistanceDog-1 | crafted=True, burned=False;3 исторических совпадения с craft claims |
| MythMask-137087 из раздела обычных улучшений | crafted=False, burned=False |
| ResistanceDog-6313/-6416/-4367, заявленные consumed inputs | BadRequestError; состояние не получено, burned не доказан |
| ResistanceDog-888, публичный burn claim | BadRequestError; ошибка не доказывает burn или success |

Все4 полученных владельца OWNER_UNKNOWN; FREE owners0. У видео установлено наличие
в посте, покадровый анализ не выполнялся. Изменяемый preview старой NFT-ссылки
не является сохранённым pre-craft снимком. Ни пост, ни нынешнее crafted=True
не заменяют server craft_time, доказанный переход или original craft action.

## Измеренная скорость и пределы

| Серия | Search RPC n | min / median / max |
|---|---:|---:|
| Начальная | 13 | 153.21 /240.42 /485.27ms |
| Guarded | 6 | 159.04 /244.76 /357.54ms |
| Финальная | 2 | 233.72 /274.88 /316.05ms |

Это длительность awaited RPC после dispatch, не end-to-end craft latency и не
время всей очереди. Выборки малы; статистическая p90/p95 и SLA не заявлены.
Независимого craft_time и полного эталона нет: recall, misses, global coverage,
craft-to-detect/verify/owner/alert latency и false-positive rate UNKNOWN.
Фактических ложных торговых уведомлений0, но это не оценка классификатора по
полной размеченной совокупности. Requests/discovery при0 discoveries не определено.

Поиск видит только публикации с выбранными hashtag и первые20 результатов,
не подарки всех молча крафтящих людей. Без hashtag, expired/private истории,
изображения без slug и bursts за первой страницей могут быть пропущены. Неизвестно
время попадания публикации в поисковый индекс. Минимум30s polling плюс batch/RPC
не даёт гарантии1–5s. Публичного глобального craft push по-прежнему не установлено.

## Проверки, сохранность и текущая приёмка

640 pytest PASS в1_working и отдельно на чистом source export; Ruff check/format
PASS (139 файлов в чистом экспорте); pip check PASS. Независимый review
повторил79 targeted tests и отклонение protected/hardlink/unmarked paths, shared
story gate, общий inspection cap: PASS WITH NON-BLOCKING NOTES. Исправления
подкреплены regression tests; лимит цикла — RED→GREEN и живая проверка.
Aislop0.18.1:81/100, security/lint/format0, fixable0. Два новых style warnings —
длина/вложенность bounded experimental orchestrator; reviewed, не скрыты.
Старый clipboard false positive не изменён. Статическая оценка не доказывает
отсутствия всех уязвимостей.

Основная БД:199 snapshots, quick_check=ok после опытов. DPAPI-сессия, dedicated
bot/group/topics сохранены. Ни DM владельцам, ни views/reactions, ни платные
операции не выполнялись. Финансовые параметры запрещены на transport boundary.
Опыты ограничены временем и завершены; START запускает обработчик команд, не
глобальный непрерывный craft monitor. Торговый gate остаётся fail-closed.

Установлен wheel SHA-256
`81dd83349218059944d95ccafba26b17310570e490d3e9b3101115d036b5d453`;
все48 installed Python-модулей совпали с проверенным source. Отдельный installed
smoke:1 global public search+self,2RPC/2.4936s,20 записей,0refs/fresh/errors,
SQLite quick_check=ok. Это четвёртая отдельная серия; она не включена в таблицу
трёх опытов разработки. Новый command-listener heartbeat listening/age3s;
процесс ограничен12 часами. Предыдущий wheel сохранён для отката.

Публикация: [приватный PR#10](https://github.com/Bage340/telegram-craft-hunter/pull/10).
Первый feature commit8a966e7 прошёл [push CI](https://github.com/Bage340/telegram-craft-hunter/actions/runs/44130151553)
и [PR CI](https://github.com/Bage340/telegram-craft-hunter/actions/runs/44130265315);
последующие documentation-only/main проверки видны в PR/Actions. Issues#1/#2
обновлены и оставлены OPEN, #3 остаётся приостановленной. Технический отчёт
отправлен только нашим ботом в одобренную тему «Управление», message15.

## Ответы по текущему пользовательскому заданию

1. **MRKT без партнёрского API:** нет принятой интеграции. Предыдущие4 штатных
   WebView launch вернули empty DOM/JS error; новых оснований повторять их нет.
   Токены не извлекались, защиты не обходились. Portals cache остаётся временным
   источником оценок; исполнимость полного прибыльного сигнала ещё не принята.
2. **Бесплатный контакт:** официальный account-specific gate реализован и проверен
   отказными live и offline сценариями. Только HUMAN_CONTACTABLE_FREE допускается
   дальше, неизвестные/Stars/Premium/community/bot/stale блокируются. Это не
   обещание доставки и не доказательство положительного живого FREE примера.
3. **Реальных владельцев прошло:**0. В новой серии4 полученных gifts OWNER_UNKNOWN;
   в предыдущем отдельном аудите4gifts одного human-owner требовали100 Stars,
   ещё1wallet-only. Не суммировать подарки как уникальных людей.
4. **Свежий неизвестный craft:**0. Исторические3 crafted controls не засчитываются.
5. **Следующий шаг:** добровольный внешний контроль обычного→crafted перехода с
   точным временем и публичным owner peer, без платного действия нашего аккаунта;
   параллельно ограниченно проверить новые активные public gift stories/посты как
   seeds для state baseline. Сначала проверить появление native gift refs и
   полноценных peer entities, затем расширять время/теги/пагинацию по измеренной
   отдаче. Не масштабировать нулевой sample в бессмысленный массовый scan.

Коммерческая цель остаётся открытой. Новый официальный независимый public discovery
добавлен, но приемлемый охват молча крафтящих неизвестных людей не доказан.

## Воспроизведение на HOME-PC

Из `1_working`, после остановки любого другого user-session опыта:

```powershell
.\.venv\Scripts\python.exe -m craft_hunter.public_scout --cycles 2 --source both
```

Не передавать main/control DB через `--database`. Конфигурация/сессия уже локальны;
новый login или действия пользователя с телефона не нужны. Для raw/network ошибки
вывод содержит только тип; локальные protected artifacts доступны для диагностики.
