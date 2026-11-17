# Offline-каталог палитр

`visual_catalog.py` строит lookup `(collection_id, model_id, backdrop_id)` из
явного manifest и локальных миниатюр. Он не читает Telegram-сессии, ключи или
рабочую базу, не скачивает изображения и не делает сетевых запросов.
Сбор настоящих объектов, проверка официальных ID и получение media выполняются
отдельным разрешённым reader. Число unit fixtures не является размером реального
каталога. Минимум 100 реальных комбинаций проверяется на фактическом manifest.

## Manifest и API

`load_manifest(rows)` принимает список объектов ровно с такими полями:

```json
[
  {
    "collection_id": "caller-verified-collection-id",
    "model_id": "caller-verified-model-id",
    "backdrop_id": "caller-verified-backdrop-id",
    "source_slug": "caller-verified-gift-slug",
    "observed_at": 1800000000.0,
    "model_image_path": "model-thumbnail.png",
    "center_color": 16711680,
    "edge_color": 16711680
  }
]
```

Это пример формы, не реальная запись. Numeric MTProto IDs передаются строками.
Цвета — 24-битные RGB integers `0..0xFFFFFF`, не HTML/CSS strings. Время —
конечный неотрицательный epoch, сохранённый reader, а не выдуманное время craft.
Пустые identity/source, неверные поля и повторяющийся lookup key отклоняются
через `ValueError` до чтения media. Разные подарки с одной комбинацией нужно
явно свести к выбранному подтверждённому observation перед build.

```python
catalog = build_catalog(
    manifest_rows,
    media_root=explicit_download_directory,
    thresholds=None,
)
catalog.save(explicit_catalog_json_path)

# Рабочий путь: картинки и Pillow больше не нужны.
visual_cache = VisualCatalog.load(explicit_catalog_json_path).lookup()
```

Lookup можно передать существующим `extract_features`, `score_opportunity`
или paper pipeline через `visual_cache`. Сохранение использует temporary file
в каталоге назначения, flush/fsync и `os.replace`; ошибка не перезаписывает
предыдущий файл. Каталог назначения должен уже существовать.

## Палитры и границы вывода

Pillow импортируется только при build, как optional dependency. Если он
недоступен, соответствующая запись получает `UNKNOWN/pillow_unavailable`.
Модуль не меняет `sys.path` и не устанавливает пакеты. Версия Pillow должна
быть зафиксирована окружением сборки; результат также хранит SHA-256 исходного
файла. Операционный reader отвечает за происхождение скачанного изображения.

Изображение преобразуется в RGBA. Полностью прозрачные пиксели исключаются,
частично прозрачные взвешиваются по alpha. RGB делится на фиксированные
корзины шириной 32 значения на канал; восемь самых весомых сохраняются как
усреднённые RGB и нормированные веса. `retained_foreground_fraction`
показывает долю alpha-weighted foreground, сохранившуюся после этого отбора.
Это ограниченная аппроксимация миниатюры, не сегментация объекта. Непрозрачный
фон или встроенные подписи автоматически не удаляются. Для animation берётся
только первый кадр, с отдельной отметкой `first_frame_only`.

Backdrop представлен **равными весами center/edge RGB**. Это техническая
аппроксимация, а не измеренная площадь градиента. Pattern, symbol, texture,
читаемость, композиция и эстетическое сочетание цветов не оцениваются.
У backdrop есть отдельный hash входных цветов и источник manifest.

По умолчанию `thresholds=None`, поэтому **все результаты UNKNOWN**:
извлечённая палитра и её SHA сохраняются, но High/Medium/Low не выдумываются.
Для явного применения исследованной калибровки передайте существующий
`PaletteThresholds(high, medium, low, calibration_source)`. Тогда используется
существующий `precompute_palette_match` в OKLab. Источник границ сохраняется.
Класс по заданным границам не является вероятностью правильности:
`VisualMatch.confidence` остаётся 0 без независимой precision calibration.
Ни палитра, ни визуальный класс не добавляют денежную премию.

## Ограничения файлов и evidence

Файлы разрешены только внутри явно заданного `media_root`, после `resolve`
(включая разрешение symlink). Абсолютные пути внутри root допустимы; `..` или
ссылки наружу получают `media_outside_root`. По умолчанию на файл допускается
не более 10 000 000 bytes и 4 000 000 pixels. Лимит bytes проверяется до decode,
pixels — по заголовку до RGBA. Pillow decompression-bomb предупреждения также
останавливают обработку. Настройки лимитов — положительные integers.

Пропавший, повреждённый, недоступный, слишком большой или полностью прозрачный
файл сохраняется отдельной записью UNKNOWN с понятным `unknown_reasons`.
Ошибочные файлы не удаляются и не заменяются. `CatalogEntry` сохраняет manifest,
image SHA-256 (если файл успешно прочитан), обе палитры, match, ограничения и
долю сохранённого foreground. `VisualCatalog.load` проверяет version, identity,
дубликаты, RGB/weights, hash, source/time correspondence и согласованность
match с палитрами/калибровкой. Он никогда не открывает `model_image_path`.

Unit tests используют только маленькие сгенерированные картинки во временных
каталогах: alpha, одинаковый RGB при явной fixture calibration, malformed/
oversized/missing/outside-root media, optional Pillow, atomic save failure,
restart lookup и ошибки persisted evidence. Эти проверки не подтверждают
реальный сбор 100 объектов или качество классификации на Telegram-подарках.
