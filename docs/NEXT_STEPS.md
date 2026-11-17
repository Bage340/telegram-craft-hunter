# Завершённый этап и дальнейшие внешние проверки

Актуальный итог второго задания: [SECOND_TASK_FINAL_REPORT](SECOND_TASK_FINAL_REPORT.md).
Повторный Telegram login, создание бота, получение Portals key и подключение GitHub
не нужны. Не повторять старый безграничный scan или first_seen вместо fresh craft.

1. Независимый свежий craft: нужны событие и timestamp отдельно от нашего first_seen,
   без неразрешённой платной операции. До этого craft latency и global recall unknown.
2. MRKT: официальный support принял заявку на бесплатный read-only API. Не создавать
   повторные обращения. После ответа проверить scope/лимиты/документацию, ключ — DPAPI.
   Frontend contract не подменяет одобренный Partner API.
3. Tonnel current quotes: нужен доступный официальный текущий стакан; replay — история.
   403 не обходить, комиссии из постов не считать полной экономикой маршрута.
4. Owner controls: найден один человек у4 подарков, контакт100 Stars. Нужны hosted/
   no-username и более широкая выборка. Stale/изменившийся/wallet/burned owner не получает cached free.
5. Экономика: для ACCEPT нужны matching executable bid, depth, complete fees/FX,
   unlock/route и проверенный спрос. Неизвестное не равно нулю.
6. Визуальная калибровка:100 сочетаний/84 thumbnails предрассчитаны; grades и денежные
   премии без проверенных labels/аналогов не назначать.

Ограниченная стабильность20+3 минуты принята отдельно от24–72h SLA. Бесконечный
мониторинг трёх известных объектов не заменяет независимый контроль discovery.
START.cmd включает только обработчик команд на12 часов, без службы/автозагрузки.

## Воспроизведение

В1_working: pytest, Ruff check/format, pip check. Report --scope run показывает
завершённое окно; --scope lifetime — весь архив без смешанной event/hour оценки.
owner_probe читает максимум3 явно заданных публичных профиля/5 подарков, не читает
личные dialogs/contacts и не отправляет сообщения владельцам. Raw результаты —
только локальная data, исключённая из GitHub.

Покупки, financial offers, transfers, deposits/withdrawals и платные планы
остаются выключены до отдельного разрешения и приёмки.
