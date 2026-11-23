# Прямая проверка исчезнувшего входа — 23.11.2026

Главная цель остаётся открытой: подтверждённого свежего крафта неизвестного
пользователя в принятых опытах0. Это продолжение существующего детектора,
не новый проект и не глобальный поток приватных событий Telegram.

## Принят завершившийся длительный опыт

Вторая публичная когорта предыдущего этапа:2владельца/3potential inputs,
58наблюдений. Все6последовательных процессов завершились штатно. Контроллер
работал3569.236s, сумма watch-интервалов3496.130s;367explicitRPC/233profile reads,
каждый запуск восстановил58наблюдений. Ошибок, исчезновений, свежих переходов,
restart-gap переходов и новых events0. Заключительный отчёт действительно
доставлен в управление ботом, message33. Это шесть ограниченных серий с разрывами
между процессами, не непрерывный полный час и не оценка глобального recall.

Старый снимок ongoing в CONTINUITY_REPORT относится к моменту предыдущей
публикации. Его итог принят здесь по UUID summaries, PID/creation и записи
контроллера. Сырые ответы, IDs владельцев и БД остаются локально.

## Почему расширен путь проверки

Предыдущий профильный детектор подтверждал ordinary→crafted только если подарок
присутствовал в следующей странице профиля с matching owner peer. Подарок,
скрытый после крафта или вытесненный из первой страницы, оставался
disappearance_unknown. Это ограничение наблюдения, а не отрицательный craft proof.

Официальный метод [getUniqueStarGift](https://core.telegram.org/method/payments.getUniqueStarGift)
читает экземпляр по известному slug. При успешном крафте Telegram повторно
использует ID первого входа; сожжение остальных входов не доказывает успех.
[Официальный жизненный цикл](https://core.telegram.org/api/gifts#crafting-collectible-gifts).
Отсюда проверяемая гипотеза: собственный наблюдённый ordinary-before можно
сопоставить с direct-after, даже если следующая профильная страница его не содержит.
Возможность такого пути не доказывает доступность скрытого владельца или листингов.

## Реализация

Опциональный `--probe-missing` требует `--continuous`, по умолчанию выключен.
В `ProfileHunt` helper `profile_missing` вызывается до удаления исчезнувших baselines.
Проверяются только ранее наблюдённые native-positive ordinary, не неизвестные номера.
Всего<=2первичных probes за цикл обоих профилей и<=8различных(actor,nativeID) за
запуск. Повторное появление не сбрасывает attempt set. Он локален запуску и не
выдаётся за персистентный запрет повторных чтений между процессами.

Если первый ответ ordinary/burned/другойID/baseID/slug/error — успешного события
нет. Совпавший crafted/unburned кандидат проходит второе независимое GetUnique
через прежний `_confirm`. Значит максимум4добавочных RPC/цикл и16/запуск;
общий180RPC бюджет, shared>=2s, FloodWait, ClockGuard и instance locks не ослаблены.
Budget/FloodWait/cancellation выходят наружу; безопасные ошибки сохраняются классом.

Доказательство содержит `direct_first_crafted` и
`first_crafted_source=direct_disappearance_probe`, а не выдуманный profile-after.
Предыдущий неудачный profile-кандидат сбрасывается перед этим direct proof,
чтобы его время не было ошибочно подписано как время direct-чтения. Эта ошибка
воспроизведена падающим тестом и исправлена; независимый review подтвердил исправление.

Restored ordinary требует нового ordinary read для свежего интервала. Если уже
первая профильная проверка после рестарта обнаружила исчезновение и direct crafted,
это может быть подтверждённый переход, но свежесть RESTART_GAP_UNKNOWN.
Реальный craft_time не заполняется. Владелец/бесплатная связь/листинг/оценка остаются
отдельными неподтверждёнными условиями; delivery всех research events выключена.

## Дополнительный открытый трекер проверен

Изучен только как первичный пример реализации, без установки и исполнения:
[pexepo/gifttracking, monitor.py](https://github.com/pexepo/gifttracking/blob/22e29cb4a4a5811a000fbdb7bf3572bd79cee87e/src/gift_tracking/monitor.py)
и [telegram_api.py](https://github.com/pexepo/gifttracking/blob/22e29cb4a4a5811a000fbdb7bf3572bd79cee87e/src/gift_tracking/telegram_api.py),
commit22e29cb4a4a5811a000fbdb7bf3572bd79cee87e от14.08.2026.
GitHub license metadata:null; код не заимствовался.

Конкретный алгоритм: anchor экземпляр№1 сообщает availability_issued; при росте
счётчика проверяется новый числовой хвост. Есть ограничение новых номеров и
повтор недоступного номера. Это самостоятельный каталог новых уникальных подарков,
но не поток успешного крафта: сохранение ID первого входа при craft не требует
роста счётчика выданных номеров. Уведомление такого трекера не является нашим
own-before/native-after proof. Причин брать его алгоритм вместо текущего нет.

## Проверки кода

883pytest PASS. Ruff check/format122files и pip check PASS. Независимая проверка:
116offline tests PASS, GO, открытых Critical/Important нет. Сценарии включают
default-off, отсутствие baseline, ordinary/burned/mismatched direct, второй direct
не совпал, общие caps двух профилей, reappearance/dedup, restored gap, безопасные
ошибки и распространение FloodWait/budget/cancellation. Синтетические успешные
переходы в тестах не считаются реальными находками.

Aislop0.18.1 по3изменённым production files:errors0/security0/fixable0,
8style warnings о размере/вложенности/параметрах существующего runner/верификатора.
Новый helper вынесен отдельно; массовый рефакторинг прежнего runner не проводился.

## Реальный запуск: пока ongoing

Запущен23.11 в12:40:24 из1_working,600s/180explicitRPC, тот же защищённый
experiment DB старой100-gift когорты, `--continuous --resume --probe-missing`.
Это не замена основной199-snapshot БД. Первый heartbeat принял опцию и restored
observations. Core SHA256 зафиксированы локально; код до завершения не меняется.
Окончательный summary, число реальных исчезновений и probes принимаются отдельно.
Не имитировать исчезновение live-ответа ради положительного результата.

Воспроизведение после окончания другого MTProto клиента, из1_working:

```powershell
.\.venv\Scripts\python.exe scripts/seed_profile_checkpoint.py --channel tonnel_chat_ru --database data/secure-discovery/my-new-missing.sqlite3
.\.venv\Scripts\python.exe scripts/passive_public_hunt.py --continuous --resume --probe-missing --channel tonnel_chat_ru --seconds 600 --database data/secure-discovery/my-new-missing.sqlite3
```

Вторую команду выполнять только после `seed_checkpoint_written` и завершения
первой. Пути должны быть новыми для seed; main/bot DB не использовать.

## Ограничения

Однократная проверка может не застать публикацию результата; transient error,
исчерпанный cap или несовпадение второго ответа могут пропустить событие. Baseline
после исчезновения не сохраняется в бесконечной очереди. Первая страница профиля
неполна, отсутствующий owner не раскрывается, точный slug требуется. Переименованный
slug не угадывается и не принимается по одному ID. Интервал профиля>=30s не даёт
обещания1–5s. При отсутствии реальных исчезновений такой run проверяет только
совместимость включённого режима, не live-positive новый путь.

Main/session/три темы сохраняются, installed bot wheel не переустанавливался.
Flipping paused; новые market/FREE проверки не проводились, listingUNKNOWN.
Нет независимой совокупности для recall/90%, craft latency или p95 события.
