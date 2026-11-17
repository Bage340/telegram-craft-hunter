# Ограниченный browser GET для Portals

`BrowserGet` реализует существующий `markets.HttpGet` через обычный установленный
Chrome, `playwright==1.62.0` и `page.evaluate(fetch(...))`. Это отдельный
транспорт, а не автоматический fallback из urllib. Он не выполняет финансовые
операции, не авторизуется в Telegram и не получает market key самостоятельно.

```python
with BrowserGet(timeout_ms=15_000) as get:
    adapter = PortalsAdapter(get, partner_key=explicit_partner_key)
    snapshot = adapter.fetch(collection_uuid, "ask", now=observation_time)
    elapsed = get.last_elapsed_seconds
```

Chrome запускается лениво после проверки запроса: `channel='chrome'`,
`headless=True`, свежий incognito context. Существующий профиль Chrome,
cookies, Telegram-сессии и storage state не загружаются. Модуль не пишет HAR,
trace, screenshots или файлы браузерной авторизации. Завершение закрывает
context, browser и driver, включая неудачные запуск/navigation/fetch. Ошибки
содержат только фиксированные безопасные коды; удалённые exception strings и
переданные ключи не включаются в вывод.

## Границы запроса

- URL должен быть явным HTTPS на `portal-market.com`, без userinfo, query,
  fragment и управляющих символов. Разрешённые `/partners/` и `/api/` read
  endpoints определяет **общий** `market_read.validate_read_url`.
- Parameters передаются отдельным mapping строк: collection_id,
  collection_name, limit, offset, status, sort_by, action_types, period, scope,
  model_id, backdrop_id, symbol_id, search. Credential/query keys и неизвестные
  параметры отклоняются. Полный URL ограничен 8192 символами.
- Допустим только необязательный `Authorization: partners <key>`.
  Cookie/Bearer/custom headers, несколько вариантов Authorization и управляющие
  символы запрещены. Ключ передаётся только конкретному fetch, не всему context.
- Context route пропускает только GET/HEAD/OPTIONS к нейтральной странице и
  текущему предварительно проверенному API URL. Другие origin, private paths и
  POST/PUT/PATCH/DELETE блокируются. Service workers и downloads отключены.
- Fetch всегда GET, `redirect='error'`, `credentials='omit'`,
  `mode='same-origin'`, `cache='no-store'`, без referrer. Ответ читается потоком;
  превышение **1 048 576 bytes** отменяет чтение до JSON parsing. Пустое,
  некорректное JSON или некорректное UTF-8 дают `payload=None` для существующей
  проверки adapter schema.
- Возвращаются status, parsed payload и только Retry-After/X-RateLimit
  metadata. Authorization/Set-Cookie из response headers не возвращаются.

Это ограничение возможностей клиента. Сам Partner API key может иметь write
permissions на стороне сервиса; транспорт не утверждает обратного и не
вызывает соответствующие методы.

## Инертный bootstrap и proxy

Перед fetch загружается точный `https://portal-market.com/robots.txt`.
Фактически этот URL может возвращать HTML SPA fallback с HTTP 200. Поэтому
**скрипты страницы отключены для всего context** (`java_script_enabled=False`):
HTML не запускает SPA polling/auth. Управляемый `page.evaluate` при этом
работает и делает единственный явно запрошенный GET. Content types
`text/plain` и инертный `text/html` допустимы; другой MIME, другой конечный URL,
не-200 status, `cf-mitigated: challenge` и характерные challenge/access-denied
titles останавливают работу до передачи ключа в API fetch. CAPTCHA/WAF solver,
stealth, подмена User-Agent/fingerprint и повтор с обходными параметрами
отсутствуют. Ответ API 403/429 остаётся таким ответом.

Proxy берётся из `urllib.request.getproxies()`: HTTPS, затем HTTP/all при
отсутствии HTTPS. Настроенный HTTP/HTTPS proxy передаётся обычному Chrome;
local proxy поддерживается. Неподдерживаемая схема, proxy URL с credentials,
query/path или неверным port останавливает запуск. При ошибке proxy прямого
fallback нет. Если Python не обнаружил proxy, Chrome сохраняет обычные
системные настройки. Код не подменяет системную proxy-конфигурацию.

## Проверки и доказательные пределы

Unit tests используют injected Playwright components и изолированное выполнение
самого fetch-script в Node со stub fetch, без сети. Проверяются preflight до
запуска, общий URL allowlist, headers, proxy, закрытие ресурсов, HTML fallback
с выключенными скриптами, challenge/redirect и stream body cap. Если Node
недоступен, соответствующие JS unit tests явно skip, а не считаются PASS.

В отдельной ограниченной проверке 16.11.2026 обычный Chrome через существующий
proxy и готовый `BrowserGet` выполнил публичный `/api/market/config` без ключа:
**HTTP 200, JSON object**, cold-call 1.881 s вместе с запуском Chrome и bootstrap
(n=1). Это проверка транспорта на данном компьютере, не обещание latency и не
доказательство live executable ask/bid, полной fee schedule, transfer route,
ликвидности или положительной paper economics. Keyed/source-schema acceptance
выполняется интегратором отдельно. В этом модуле ни один ключ или session не
прочитан и ни одна покупка/продажа/передача не выполнена.
