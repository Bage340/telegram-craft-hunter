# Локальный paper pipeline

**Интеграция17.11:** `paper_live` выполняет ограниченный реальный Portals pass;
`--verify-telegram-limit 3` отдельно сверяет до3 подарков через существующую сессию.
`--notify-diagnostic` подключает `paper_dispatch` к ForumRouter и отправляет
явно помеченную диагностику.20 реальных кандидатов accepted0, прибыльных live alerts0.
Accepted/expired/uncertain/restart/no-replay проверены офлайн, не выданы за рыночный успех.

`src/craft_hunter/paper_pipeline.py` связывает существующие `Quote`,
`FeeSchedule`, `TransferRoute`, `paper_profit` с `GiftTraits`,
`MarketEvidence`, `ValuationPolicy` и `score_opportunity`. Модуль не читает
ключи, Telegram-сессии, пользовательские базы и не делает сетевых запросов.
SQLite открывается только по явно переданному пути.

Это программная готовность расчёта и очереди. Она **не подтверждает live
quotes, реальные прибыльные возможности или межплощадочную доставку**.
Исторический статус источников описан в [MARKETS.md](MARKETS.md).

## Контракт входа

`PaperCandidate` требует `gift_id` и `traits: GiftTraits`. Остальное по
умолчанию неизвестно и блокирует торговую карточку:

| Поле | Что должен подтвердить вызывающий код |
|---|---|
| `ask`, `bid` | Текущие активные quotes с конечными положительными Decimal, подходящий bid/depth, отсутствие self-trade, unlock, источник и `source_confidence='verified'` |
| `fees` | Полный all-leg `FeeSchedule`: обе ставки и все фиксированные расходы, включая явно подтверждённые нули; неизвестное остаётся `None` |
| `route` | Конкретные buy/sell markets, `verified=True`, `unlocked=True`, источник; требуется также внутри одной площадки |
| `traits_source`, `traits_verified` | Проверенная привязка официальных признаков именно к `gift_id`; `ask.item_id == gift_id` |
| `ask.attributes` | Канонические пары `('model', traits.model_id)` и `('backdrop', traits.backdrop_id)`, без повторяющихся ключей |
| `demand` | `DemandEvidence` с источником измерения, временем, confidence, demand_score, recent_sales, comparable_sales и `verified=True` |
| `risk_reserve` | Явный конечный неотрицательный Decimal в валюте расчёта; автоматического нуля нет |
| `input_reasons` | Дополнительные причины блокировки от reader/cache, например `snapshot_stale` или `access_blocked` |

`DemandEvidence(source, observed_at, confidence, demand_score, recent_sales,
comparable_sales, verified=False)` — итог **реальных наблюдений**, которые
вызывающий код должен связать с указанными collection/model/backdrop. Источник
должен позволять проверить выборку и применённую методику. Одного pending bid,
floor, красивого номера или флага crafted недостаточно для вычисления спроса,
confidence или числа сравнимых сделок. Модуль их не выводит и не подставляет.
Требуется минимум `policy.min_comparable_sales`, даже для BID-выхода.

Не повышать документированный parser до verified заменой нескольких флагов.
Native listing ID, Telegram slug/owned-gift ID, model/backdrop identifiers и
формы `attributes` должны быть проверены по фактическим ответам отдельно.
Тестовые формы JSON остаются offline fixtures, а не доказательством live mapping.
Если reader возвращает stale/error snapshot с сохранёнными старыми quotes,
вызывающий код обязан передать соответствующие `input_reasons`.

Валюта quotes, fees и policy должна совпадать буквально. **GRAM, TON и STARS
различаются**; FX в этом модуле отсутствует. `fx_verified=True` у построенного
`MarketEvidence` означает отсутствие конвертации при одинаковом ticker.

## Расчёт и время

`evaluate_candidate(candidate, policy, *, now, visual_cache=None)` возвращает
`PaperEvaluation`. `mode` — `same_market`, `cross_market` или `unknown`, если
одна сторона отсутствует. `result` — обычный `ValuationResult`:
`ACCEPT`, `REJECT` или `NEEDS_REVIEW`, с T1/T2/T3 из переданной policy.

Сначала вызывается `paper_profit` с полным маршрутом и всеми leg costs. Затем
полная сумма комиссий переносится в `MarketEvidence` ровно один раз.
`risk_reserve` дополнительно вычитается только оценщиком. Поэтому
`profit.profit` — условный snapshot P&L до reserve, а `result.net_profit` и
`result.roi` уже учитывают reserve. Неполный вход не создаёт `MarketEvidence`
и не создаёт уведомление; причины рынка и оценщика сохраняются вместе.

Свежесть ask/bid проверяется по `observed_at`, строго моложе
`min(30, policy.max_market_age_seconds)` секунд. Старый `source_at` может
означать давно созданный listing, заново подтверждённый текущим snapshot.
Отсутствующий `source_at` остаётся `None`; его не заменяют временем запроса
или сделки. Future/NaN timestamps блокируются. Demand должен быть не старше
policy market age. Future observations не принимаются.

Это не атомарная buy/sell операция: bid может исчезнуть после snapshot.
Показатели CPU или HTTP RTT не являются временем craft→detection→sale и не
подтверждают глобальный discovery/recall. Признаки номера, палитры или craft
не добавляют денежную премию без рыночного подтверждения.

## Сохранение и очередь

Использование существующими CLI/роутерами:

```python
with PaperStore(explicit_paper_db_path) as store:
    saved = store.evaluate_and_save(candidate, policy, now=observation_time)
    decision = store.get(saved.opportunity_id)
```

`evaluate_and_save` принимает также `visual_cache` и возвращает
`SavedEvaluation(opportunity_id, inserted, evaluation)`. `inserted` означает
новую opportunity, а не факт отправки. Таблица `paper_opportunities` хранит
последнюю оценку для данной идентичности и экономики, включая отказы.
JSON содержит весь явно переданный candidate, policy, evaluated_at, mode,
profit, market, result, reasons и `paper_only=True`. Decimal сохраняются
строками; неконечные ошибочные значения также строками в отклонённом evidence.

Identity включает gift/quote IDs, markets, scope, attributes, prices, currency,
traits, fees, reserve, route и policy. Обновление времени наблюдения, depth и
demand-выборки само по себе не размножает карточки. Изменение цены или policy
создаёт отдельную opportunity. Сортировка/canonical mapping — ответственность
адаптера; перестановка атрибутов не должна обозначать новый объект.

Запись решения и вставка `paper_notification_outbox` выполняются одной SQLite
транзакцией. Только `ACCEPT` ставится в outbox. Повторная оценка без ACCEPT
снимает ещё не отправленную карточку той же identity. Повторный ACCEPT
обновляет payload и срок только пока карточка pending.

| Метод | Поведение |
|---|---|
| `pending(limit=100)` | До 100 pending записей; допустимый limit 1..1000 |
| `claim(outbox_id, *, now)` | Атомарно pending→sending, возвращает `OutboxEntry` или `None`; commit происходит до внешней отправки |
| `settle(outbox_id, 'sent', detail=receipt)` | После подтверждённой доставки |
| `settle(outbox_id, 'failed', detail=safe_reason)` | После подтверждённой неудачи; не вызывает автоматический retry |
| `settle(outbox_id, 'uncertain', detail=safe_reason)` | При неоднозначном результате; автоматический retry запрещён |

`OutboxEntry` содержит `outbox_id`, `opportunity_id`, `payload` (JSON string),
`status`, `detail`, `expires_at`. Перед вызовом существующего forum router
вызывающий код должен получить успешный claim и использовать
`outbox_id` как стабильный idempotency key. Ни `pending`, ни `inserted` не
означают доставку. Роутер должен сохранять собственные подтверждения/ошибки.
В `detail` сохраняются только безопасные сообщения без токенов и сессий.

Claim отклоняет истёкшую котировку или expiry любого leg и сохраняет
`failed/snapshot_expired`. Clock до времени оценки также не допускается.
После нового полного ACCEPT разрешено вновь поставить pending только
**заведомо не отправленные** `snapshot_expired`/`evaluation_no_longer_accepted`.
`sent`, `uncertain`, прочие `failed` и оставшийся после аварии `sending`
автоматически не воспроизводятся. Зависший sending требует отдельной сверки
с durable receipt роутера; считать его потерянным и повторять нельзя.
Это защита от дубликатов с возможной потерей уведомления при аварии между
claim и фактической отправкой, а не гарантия exactly-once Telegram delivery.

## Локальные проверки

`tests/test_paper_pipeline.py` проверяет same/cross-market расчёт, полный набор
расходов и reserve, валюты, отсутствие/ошибки evidence, timestamp boundaries,
неподтверждённые JSON alternatives, сохранение отказов, rollback при ошибке
outbox insert, restart dedupe, конкурентный claim, expiry, повторную оценку,
sent/uncertain без replay. Все prices/demand/keys в этих тестах синтетические.
Live приёмка источников и доставка выполняются отдельно интегратором.
