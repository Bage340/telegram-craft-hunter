**Срез 23.11 днём:** вторая когорта завершена:6serial runs/367explicitRPC/
233profile reads/3496.130s суммарного watch/0fresh/0errors. Это не непрерывный
полный час. Новый optional missing-input trial принимается отдельно, результаты
API/control не подменяют craft latency. [Отчёт](MISSING_INPUT_REPORT.md).

**Предыдущий срез 23.11:** [CONTINUITY_REPORT](CONTINUITY_REPORT.md). Реальный resume
восстановил100наблюдений/2profiles/7inputs. Четыре600s серии завершены252RPC;
пятая прервана выключением HOME-PC, не полный час. Свежих крафтов0, задержка
от craft_time и глобальный охват неизвестны. Это результаты отдельного опыта,
не пересчёт старых таблиц ниже.

**Обновление22.11:** предыдущий час завершён (3600.048s watch/259RPC/0fresh/0errors); новый bounded active-source час запущен. Детали и ограничения: [NATIVE_INPUT_REPORT](NATIVE_INPUT_REPORT.md). Старые упоминания ongoing ниже — исторический снимок21.11.

# Измерения и правила интерпретации

**Новая серия17.11:** baseline1200.91s/164RPC/0errors/peak70,242,304 bytes/CPU12.48s;
restart той же экспериментальной БД181.99s/25RPC/0errors/0new events. GetUnique n120:
p50=94.33ms, p90=181.18ms, p95=269.14ms. Это повторные чтения3 известных подарков,
не120 крафтов. Craft latency/global recall unknown. Run/lifetime scope теперь разделены
в самом report; после restart он верно вернул25 запросов. [Итог](SECOND_TASK_FINAL_REPORT.md).

**17.11, installed runtime:** monitor65,004s,8 RPC внутри окна, ошибок0, fresh craft0;
RTT70,0–419,6ms (n8), точный craft_time отсутствует. Обработка Portals warm84,5–197,6ms;
cold start1,75–17,65s включает Chrome/bootstrap. Precompute100 visual entries0,9715s.
Это разные измеряемые величины: [полные ограничения](STAGE_13_COMPLETION.md).

Актуальные авторизованные серии от 16 ноября и результаты оптимизации см. в [FINAL_REPORT.md](FINAL_REPORT.md). Числа ниже для исходного этапа сохранены как исторические измерения.

Машиночитаемая обезличенная сводка: `RESULTS.json`. Полные локальные результаты находятся в `data/`; они исключены из Git.

## Реальный HTTP

| Выборка | n | Среднее | p50 | Максимум | p90/p95 |
|---|---:|---:|---:|---:|---|
| Известные страницы + отрицательный контроль | 20 | 0.511s | 0.248s | 4.788s | Не публикуются при n<100 |
| Ограниченный диапазон неизвестных экземпляров | 30 | 0.196s | 0.223s | 0.317s | Не публикуются при n<100 |

Это время запроса/чтения/разбора ответа. Серии последовательные с дополнительной паузой 2 секунды. Время ответа не устанавливает время появления данных на сервере и не доказывает обнаружение крафта за 1–2 секунды. Cache-Control/Age/server Date сохраняются, где присутствуют; они не являются timestamp крафта.

## Локальный нагрузочный benchmark

В репрезентативном завершённом прогоне перед финальной проверкой: 10 000 сгенерированных переходов, 10 000 сохранено после restart, 0 повторных событий. Обработка самого перехода: p50 около 1.09ms, p90 1.23ms, p95 1.31ms; вся серия с baseline/replay/записью и tracemalloc — 26.86s, CPU 11.11s. Пиковые Python-аллокации около 0.55MiB, SQLite около 10.35MiB. Это **не полная RAM процесса и не Telegram latency**.

Финальный повторный прогон и отдельное измерение Windows peak working set записаны в `data/benchmark-final.json`, `data/system-resource.json`, точные актуальные числа — в `RESULTS.json`. Измерения зависят от диска, кэша и фоновой нагрузки; они подтверждают работоспособность локального pipeline, не сеть и не экономику стратегии.

В последнем прогоне актуального исходника: 46.81s elapsed, 11.17s CPU, p50 1.09ms, p95 1.40ms; максимум отдельной операции 0.969s. Пиковая working set самого Python-интерпретатора — около 60.1MiB. Средняя частота всей синтетической серии около 214 событий/s. Паузы диска/планировщика отдельно не профилировались, причина длинного максимума не установлена. Первоначальная внешняя попытка измерить процесс Windows захватила только venv-launcher и признана недействительной (`system-resource-invalid-launcher.json`); итоговая RAM снимается внутри реального интерпретатора через GetProcessMemoryInfo.

## Метрики настоящего мониторинга

- `detected_at`: первое обнаружение перехода или получение доступного service update.
- `verified_at`: успешная проверка raw crafted на актуальном состоянии.
- `owner_resolved_at`: завершение разбора/обновления раскрытого владельца, включая известный статус hidden.
- `notification_sent_at`: успешный ответ Bot API, не доставка/прочтение сообщения пользователем.
- `craft_time`: `null`, пока нет отдельного независимо обоснованного эталона.
- `service_time`: серверная дата service message; остаётся отдельным полем.
- `window_start/end`: окно между двумя наблюдениями false→true, с оговоркой о согласованности серверных данных.

`report` считает число явных RPC, retries/errors, запросы на подтверждённое обнаружение, долю раскрытых owner ID, частоту событий за последний запуск и задержки обработки после обнаружения. Временные агрегации по всем сохранённым событиям и число за последний запуск обозначены отдельно. Служебный сетевой трафик самой Telethon и Bot API в RPC-бюджет не входит.

При n<20 не вычисляется p50; при n<100 — p90/p95. Наличие 100 наблюдений само по себе не гарантирует репрезентативности. Без эталона глобальный recall, ложноположительная доля, задержка craft→detection и число повторных реально полученных уведомлений остаются `null`, а не нулём.

## Подключение независимого эталона

После контролируемого опыта можно передать локальный JSON:

```json
{
  "start": 1800000000,
  "end": 1800000600,
  "exhaustive": false,
  "crafts": [
    {
      "id": "EXACT_INSTANCE_ID_FROM_API",
      "slug": "VERIFIED_SLUG",
      "craft_time": 1800000123,
      "evidence": "Путь к независимому журналу успешной операции и описание часов"
    }
  ]
}
```

Это схема примера, **не реальные события**. Указать настоящие UTC Unix timestamps, ID, slug и независимые доказательства, дать запас после последнего крафта. Команда:

```powershell
.\.venv\Scripts\python.exe -m craft_hunter.main report --reference data/reference.json
```

Оценка относится только к указанной совокупности/временному окну. Скрипт не удостоверяет правдивость входного эталона; граница окна отсекает поздние обнаружения. `exhaustive=true` допустим только для полного подтверждённого эталона выбранной совокупности: лишь тогда несопоставленные наблюдения считаются false positives этой выборки. Это по-прежнему не глобальная полнота Telegram.
# Обновление v1.3, 16.11.2026

Последний ограниченный monitor: 65,009s, два известных slug, 8 RPC в окне,
5 gift reads, ошибок 0, новых свежих крафтов 0. Повторное чтение одного slug:
30,156/30,391/30,172s. Gift RTT 69,94–122,09ms, n=5; это не craft latency.
Начальная проверка собственного аккаунта сделана до окна и учтена в SQLite отдельно.
Личный bot sendMessage: 287,62ms, n=1, ACK; чтение на телефоне не измерено.
Повторный test-self после перезапуска не увеличил число sendMessage.

Воспроизводимый `python scripts/valuation_benchmark.py`: 10 000 синтетических
scoring вызовов, wall=0,2228s, p50=22,0µs, p95=22,4µs, max=55,0µs.
Время подготовки входов и offline palette precompute исключено. Это не реальные
торговые сигналы или Telegram latency. Полный разбор: STAGE_13_REPORT.md.


Owner callback в реальной control-теме через long polling без синхронизации: 2,305s, n=1. Это ответ кнопки настройки, не craft→alert.

## Новый discovery/cache опыт17.11

109RPC/600s,20циклов/5входных кандидатов,0errors/0fresh. GetUnique n105:
p50=138.23ms,p90=340.52ms,p95=391.51ms. Это RTT, не craft→alert.
Portals20ask: cold2.7426s/cache0.000562s/refresh после30s0.3475s, HTTP2за серию.
MRKT200 emptyDOM — время обновления цен не измерено. Размеры выборок и границы:
[CRAFT_PRIORITY_REPORT](CRAFT_PRIORITY_REPORT.md).
# Global public search17.11 — отдельная экспериментальная серия

Search RPC min/median/max:153.21/240.42/485.27ms(n13),
159.04/244.76/357.54ms(n6),233.72/274.88/316.05ms(n2).
Финальная повторная пара dispatch30.2537s, весь запуск32.7168s/3RPC.
Это RPC processing, не craft→detect latency; fresh0, глобальный recallUNKNOWN.
Более ранние gated batches не скрыты: [PUBLIC_DISCOVERY_REPORT](PUBLIC_DISCOVERY_REPORT.md).

## Live transition hunt21.11

Native departure1800.011s/162 explicit RPC,35 different probes/4 unlisted
ordinary inputs,66 follow-ups/0fresh/0errors. GetResale n60 p50/p90/p95:
203.22/233.24/245.87ms; GetUnique n101:74.22/121.53/144.23ms.
Это request processing, не craft latency. Средняя частота0.090RPC/s.
Sampled RSS launcher+worker78.04–78.42MiB; CPU6.5625s/1189.77wall≈0.55% одного
ядра; не непрерывный peak и не SLA. Поздний кандидат484.224s/18RPC: relisted.
Community pilot190.703s/9RPC:50 сообщений/2 автора/51 profile gifts,
один ordinary input/3 follow-ups/0fresh. Batch и границы метрик:
[TRANSITION_HUNT_REPORT](TRANSITION_HUNT_REPORT.md).


Batch21.11:600.009s/23RPC,20 profile pages/40 rows with repeats/2 different gifts,
оба другой коллекции, supported inputs0. GetSaved n20 p50/p90/p95:
89.15/101.18/103.88ms. Не craft latency и не пригодная craft-когорта.
После исправления bootstrap3RPC/4.453s/no eligible authors.
Без emoji:8 actual authors/11 profile gifts/11RPC/20.413s,0supported inputs,
пустой долгий watch не начат. Owner-control8.603s/5RPC:direct owner не подтверждён,
contact requirements не запрашивались, FREE0. Всё read-only.

## Tonnel public profiles21.11

EN644.502s total/600.047swatch, RU644.498/600.038s,63RPC each.
GetSaved n60each EN p50/p90/p95=190.31/270.57/320.58ms;
RU149.79/265.46/305.78ms. Это RPCprocessing, не craft latency.
По38 completion→next-dispatch intervals двух чередующихся profiles:
EN30.300–30.640s, RU30.263–30.695s. Crafted events0, craft percentilesUNKNOWN.
Baseline pages переиспользованы и входят в engine counters без дополнительных
RPC; не складывать их с source page totals. PUBLIC_SOURCE_YIELD_REPORT.md.
Часовой процесс пока ongoing; CPU/RAM результаты не выдаются за завершённые.
