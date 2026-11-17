# Удалённая авторизация: план и границы

Пользователь разрешил подготовку и локальные проверки; внешний туннель запрещён до отдельного подтверждения. HOME-PC доступен. Исходный проект сохранён; baseline 57 tests PASS. Реквизитов и сессии нет. Системные VPN/firewall/router не изменяются.

Выбор исполнителя: переносимый cloudflared 2026.11.0, официальный release digest проверен; защищённый Quick Tunnel с exact-email OTP. Это HTTPS с доверием Cloudflare как TLS-посреднику, не end-to-end от провайдера. Пока запуск туннеля не разрешён, проверяются лишь код/локальный loopback/CLI help. Частный Tailscale был бы предпочтительнее при уже настроенном tailnet, но не найден; Radmin/Happ не доказывают маршрут с телефона.

- [x] User-bound Windows DPAPI vault + owner/SYSTEM DACL, без plaintext SQLite; client_for/config/doctor/locks интегрированы. Проверены ciphertext/tamper/restore update states/failure.
- [x] asyncio state machine, строгие стадии/TTL/ограниченные попытки, сериализация. Убраны скрытые helper/transport retries. Только явный DC redirect допускает один направленный follow-up.
- [x] Single-browser portal, secret proxy Host, Secure HttpOnly SameSite Strict cookie, CSRF/Origin/CSP/no-store/no-referrer, 30s smoke. Мобильный макет проверен без реальных секретов.
- [x] Runner с pinned binary, exact email, изолированным env, kill-on-close Job и watchdog. Запуск только с отдельным явным launch flag. Lifecycle протестирован на dummy processes, без tunnel.
- [x] Негативные/интеграционные тесты, независимый security review с исправлением реальных findings, Ruff/Aislop; инструкция REMOTE_SETUP.md.
- [ ] Внешний запуск: только после отдельного согласия и exact email пользователя. Живой gate/телефон/Telegram/trial остаются непроверенными.

Приёмка текущего этапа: подготовлено и испытано локально; туннель НЕ открыт. Серверный email gate/авторизация/реальные MTProto-пробы требуют подтверждения и действий пользователя с телефона. Известная issue1752: при нестабильной email-сессии вход прерывается, защиту не отключать. Существование дефекта в этом окружении не установлено.
