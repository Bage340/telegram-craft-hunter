"""Telegram PAPER card rendering, verified thumbnails, and owner-only callbacks."""

import asyncio
import io
import re
import time
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from .bot_api import NoRedirect
from .markets import Quote
from .portals_listing import PORTALS_SHARE_SOURCE, portals_share_url, trait_rarities
from .purchase import MAX_TTL, Audience
from .telegram_gift_photo import PHOTO_LIMIT, VerifiedGiftPhoto, validate_photo

MARKET_LINKS = {
    "portals": "https://t.me/portals",
    "tonnel": "https://t.me/tonnel_network_bot/gifts",
    "mrkt": "https://t.me/mrkt/app",
}
MARKET_NAMES = {"portals": "Portals", "tonnel": "Tonnel", "mrkt": "MRKT"}
KEY = r"[A-Za-z0-9_-]{12,24}"
CALLBACK = re.compile(rf"paper:(?:(buy):({KEY})|(confirm):({KEY}):({KEY}))")


def photo_url(quote):
    reference = quote.telegram_reference
    if not isinstance(reference, str) or not re.fullmatch(
        r"[A-Za-z][A-Za-z0-9]{0,80}-[1-9]\d*", reference
    ):
        raise ValueError("Missing photo gift identity")
    if quote.gift_number is not None and str(quote.gift_number) != reference.split("-")[-1]:
        raise ValueError("Photo gift number mismatch")
    official = f"https://nft.fragment.com/gift/{reference.lower()}.large.jpg"
    if quote.photo_url != official:
        raise ValueError("Unverified photo URL")
    return official


def verified_photo(quote):
    request = Request(photo_url(quote), method="GET")
    with build_opener(NoRedirect()).open(request, timeout=12) as response:
        content_type = response.headers.get_content_type()
        if content_type not in {"image/jpeg", "image/png"}:
            raise ValueError("Unsupported photo content type")
        data = response.read(PHOTO_LIMIT + 1)
    return validate_photo(data, content_type)


def exact_link(quote):
    if quote.market == "portals" and quote.exact_url_source == PORTALS_SHARE_SOURCE:
        expected = portals_share_url(quote.native_id)
        if quote.side == "ask" and expected and quote.exact_url == expected:
            return expected
        return None
    if not quote.exact_url or quote.exact_url_source != "verified_official_share":
        return None
    url = urlsplit(quote.exact_url)
    approved = {
        "portals": {"app.portals.tg", "portals.tg"},
        "tonnel": {"market.tonnel.network"},
        "mrkt": {"mrkt.land", "www.mrkt.land"},
    }
    if (
        url.scheme != "https"
        or url.netloc not in approved.get(quote.market, set())
        or not quote.native_id
        or quote.native_id not in url.path.split("/")
        or url.query
        or url.fragment
        or any(char in quote.exact_url for char in ("\\", "\r", "\n"))
    ):
        return None
    return quote.exact_url


def _line(value, limit=80):
    return (
        " ".join(str(value).split())
        .encode("utf-16-le")[: 2 * limit]
        .decode("utf-16-le", errors="ignore")
    )


def _amount(value):
    if value is None:
        return "н/д"
    return str(value) if len(str(value)) <= 20 else f"{value:.6g}"


def _compact_amount(value):
    return _amount(value) if value is None or len(str(value)) <= 11 else f"{value:.6g}"


def _percent(value):
    return f"{value:.2f}" if abs(value) < Decimal("1e8") else f"{value:.6g}"


def _trait_labels(quote):
    traits = dict(quote.attributes)
    rarity = {
        key: f" ({_compact_amount((amount / 10).normalize())}%)"
        for key, amount in trait_rarities(quote).items()
    }
    return " / ".join(
        _line(traits[key], 24) + rarity.get(key, "") if key in traits else "н/д"
        for key in ("model", "backdrop", "symbol")
    )


def _duration(seconds):
    if seconds is None:
        return "н/д"
    if seconds < 3600:
        return f"{seconds / 60:.0f} мин"
    if seconds < 86400:
        return f"{seconds / 3600:.1f} ч"
    return f"{seconds / 86400:.1f} дн"


def _sales_lines(windows, comparisons):
    lookup = {window.days: window for window in windows}
    exact = {row.days: row for row in comparisons if row.level == "A"}
    lines = ["Продажи A · точные аналоги"] if comparisons else []
    for days in (7, 14, 30):
        window = lookup.get(days)
        partial = " (част.)" if window and window.coverage == "PARTIAL" else ""
        if comparisons:
            row = exact.get(days)
            if row is None or not row.sales:
                lines.append(f"{days}д · нет данных")
                continue
            lines.append(
                f"{days}д · {row.sales} продаж / {row.gifts} нез.{partial}"
                f" · ср. {_compact_amount(row.mean)} · мед. {_compact_amount(row.median)}"
                f" · конс. {_compact_amount(row.conservative)}"
            )
        elif window is None or window.count is None:
            coverage = "частичная выборка" if partial else "нет данных"
            lines.append(f"{days}д: {coverage}")
        else:
            lines.append(
                f"{days}д{partial}: {window.count} · ср. {_compact_amount(window.mean)}"
                f" · мед. {_compact_amount(window.median)}"
                f" · конс. {_compact_amount(window.conservative_exit)}"
            )
    month = lookup.get(30)
    if month and month.exact_number_sales and not comparisons:
        lines.append(
            f"Этот номер: {month.exact_number_sales} · "
            f"мед. {_compact_amount(month.exact_number_median)}"
        )
    return lines


def card(
    quote,
    windows,
    key,
    *,
    demo=False,
    economics=None,
    now=None,
    listing_review=False,
    valuation=None,
    comparisons=(),
):
    exact = exact_link(quote) if listing_review or not demo else None
    # Plain text avoids entity injections from remote trait names.
    stamp = time.time() if now is None else now
    display = quote.gift_name or quote.telegram_reference or "Подарок"
    suffix = f" #{quote.gift_number}" if quote.gift_number else ""
    headline = "ДЕМО / НЕ РЕАЛЬНЫЙ ЛОТ" if demo else "PAPER · Флиппинг"
    if listing_review:
        headline = "PAPER · Проверка лота"
        if demo:
            headline += " · ДЕМО подтверждения"
    trait_values = _trait_labels(quote)
    lines = [
        headline,
        f"{_line(display, 48)}{suffix} · {MARKET_NAMES[quote.market]}",
        f"Модель / фон / символ: {trait_values}",
        f"Вход{' (пример)' if demo and not listing_review else ''}: "
        f"{_amount(quote.price)} {quote.currency}",
    ]
    lines.extend(_sales_lines(windows, comparisons))
    if economics is None:
        lines += ["Выход, комиссии, прибыль, ROI и окуп: н/д"]
    else:
        lines += [
            f"С расходами {_amount(economics.buy_all_in)} · "
            f"выход нетто {_compact_amount(economics.sell_net)}",
            f"Прибыль {_compact_amount(economics.profit)} {quote.currency} · "
            f"ROI {_percent(economics.roi)}% · окуп {_percent(economics.payback)}%",
        ]
    if valuation is not None:
        bid = valuation.terms.strategy == "BID"
        strategy = "INSTANT BID · условный выход" if bid else "MARKET FLIP · прогноз"
        lines += [
            f"{valuation.tier} · {strategy}",
            f"Выход {_amount(Decimal(valuation.terms.price))} {quote.currency} · "
            f"комиссия продавца {_compact_amount(valuation.seller_fee)} · прочие 0",
        ]
        if valuation.confidence:
            lines.append("Доказательства: " + valuation.confidence)
        if bid:
            lines.append(f"Слотов при оценке: {valuation.bid_slots}")
        elif (forecast := valuation.forecast) is not None:
            lines.append(
                f"Резерв {_compact_amount(forecast.risk_reserve)} · "
                f"аналогов {forecast.sample} · конкурентов {valuation.competition_count}"
            )
            if forecast.median_seconds is not None:
                lines.append(
                    f"Время у проданных ({forecast.linked_sales}): "
                    f"мед. {_duration(forecast.median_seconds)} · "
                    f"Q1–Q3 {_duration(forecast.low_seconds)}–{_duration(forecast.high_seconds)}"
                )
        checked = datetime.fromtimestamp(stamp, UTC).strftime("%H:%M:%S UTC")
        lines.append(f"Последняя проверка: {checked}")
        if valuation.rarity:
            lines.append("Признаки: " + " / ".join(valuation.rarity)[:42])
    if listing_review or not demo:
        lines.append(f"Котировка: {max(0, int(stamp - quote.observed_at))} с назад")
    if not exact:
        lines.append("Точная ссылка на лот не подтверждена.")
    lines.append("PAPER · только симуляция.")
    caption = "\n".join(lines)
    if len(caption.encode("utf-16-le")) > 2048:
        raise ValueError("Caption exceeds Bot API limit")
    link = (
        {"text": "🔗 Открыть лот", "url": exact}
        if exact
        else {
            "text": "🔗 Открыть маркет",
            "url": MARKET_LINKS[quote.market],
        }
    )
    markup = {
        "inline_keyboard": [
            [
                {"text": "🟢 Купить", "style": "success", "callback_data": "paper:buy:" + key},
                link,
            ]
        ]
    }
    return caption, markup


def card_delivery(router, dedupe_key):
    return router.store.db.execute(
        "SELECT status,message_id,thread_id FROM forum_notifications "
        "WHERE chat_id=? AND dedupe_key=? AND purpose='flipping'",
        (router.chat_id, dedupe_key),
    ).fetchone()


async def deliver(
    router,
    coordinator,
    quote,
    windows,
    *,
    demo=False,
    economics=None,
    dedupe_key,
    placeholder=False,
    listing_review=False,
    gift_photo=None,
    fallback_photo=None,
    valuation=None,
    verify=None,
    dispatch_guard=None,
    comparisons=(),
):
    if listing_review and (placeholder or quote.market != "portals" or exact_link(quote) is None):
        raise ValueError("Verified Portals listing review required")
    if placeholder and not demo:
        raise ValueError("Placeholder cards are diagnostic only")
    thread_id = router.flipping_thread()
    audience = Audience(router.owner_user_id, router.bot_user_id, router.chat_id, thread_id, 0)
    existing = card_delivery(router, dedupe_key)
    key = coordinator.delivery_intent(audience.chat, dedupe_key)
    if existing:
        if key and existing[0] == "sent" and existing[2] == audience.thread:
            coordinator.bind_message(key, replace(audience, message=existing[1]))
        return {"status": existing[0], "message_id": existing[1], "deduplicated": True}
    if key and not (dispatch_guard is not None and coordinator.abandon_unclaimed(key)):
        return {"status": "uncertain", "message_id": None, "deduplicated": True}
    photo = None
    if gift_photo is None and not placeholder:
        try:
            photo = await asyncio.to_thread(verified_photo, quote)
        except (OSError, ValueError):
            if fallback_photo is None:
                raise
            gift_photo = await fallback_photo(quote)
    if gift_photo is not None:
        if (
            not isinstance(gift_photo, VerifiedGiftPhoto)
            or gift_photo.slug != quote.telegram_reference
            or gift_photo.source != "telegram_unique_gift_webpage"
        ):
            raise ValueError("Unverified or mismatched listing photo")
        photo = validate_photo(gift_photo.data)
    elif placeholder:
        photo = _diagnostic_placeholder()
    if photo is None:
        raise ValueError("No verified listing photo")
    if not (demo or listing_review) and (exact_link(quote) is None or economics is None):
        raise ValueError("Real opportunity requires verified route and exact lot")
    if verify is not None and not await verify():
        return {"status": "stale", "message_id": None}
    if coordinator.stopped and valuation is not None:
        return {"status": "paused", "message_id": None}
    expires_at = time.time() + (120 if valuation else MAX_TTL)
    key = coordinator.create(
        quote.market,
        quote.collection_id,
        quote.native_id,
        quote.currency,
        quote.price,
        quote.price if demo or listing_review else economics.buy_all_in,
        audience,
        expires_at=expires_at,
        demo=demo,
        delivery_key=dedupe_key,
        exit_terms=valuation.terms if valuation else None,
        exact_url=exact_link(quote)
        if quote.market == "portals" and (listing_review or not demo)
        else None,
    )
    caption, markup = card(
        quote,
        windows,
        key,
        demo=demo,
        economics=economics,
        listing_review=listing_review,
        valuation=valuation,
        comparisons=comparisons,
    )
    if placeholder:
        caption += "\nФОТО НЕ ПОЛУЧЕНО · нейтральная заглушка."
    if dispatch_guard is None:
        result = await router.send_photo(caption, photo, markup, dedupe_key)
    else:

        def guard():
            return dispatch_guard() and time.time() < expires_at

        try:
            result = await router.send_photo(caption, photo, markup, dedupe_key, guard=guard)
        finally:
            if card_delivery(router, dedupe_key) is None:
                coordinator.abandon_unclaimed(key)
    bound = result.status == "sent" and coordinator.bind_message(
        key, replace(audience, message=result.message_id)
    )
    return {
        "status": result.status,
        "message_id": result.message_id,
        "intent_bound": bound,
        "caption": caption,
        "buttons": [button["text"] for button in markup["inline_keyboard"][0]],
        "photo_bytes": len(photo),
        "gift_photo_verified": not placeholder,
        "photo_source": (
            gift_photo.source if gift_photo else "placeholder" if placeholder else "fragment"
        ),
    }


def callback_data(update):
    callback = update.get("callback_query")
    if not isinstance(callback, dict) or not isinstance(callback.get("data"), str):
        return None
    return CALLBACK.fullmatch(callback["data"])


def _callback_caption(original, text):
    base = original.split("\n\nPAPER · проверка", 1)[0]
    return (
        base.encode("utf-16-le")[:1450].decode("utf-16-le", errors="ignore")
        + "\n\nPAPER · проверка\n"
        + text
    )


async def handle_callback(panel, coordinator, update, match):
    callback = update["callback_query"]
    message = callback.get("message")
    if not panel._authorized(message, callback.get("from"), purpose="flipping"):
        return "ignored"
    sender = message.get("from")
    if (
        message["chat"]["id"] != panel.identity.approved_chat_id
        or not isinstance(sender, dict)
        or sender.get("id") != panel.bot_id
        or type(message.get("message_id")) is not int
        or not message.get("photo")
        or not isinstance(callback.get("id"), str)
        or not callback["id"]
    ):
        return "ignored"
    audience = Audience(
        panel.identity.owner_id,
        panel.bot_id,
        message["chat"]["id"],
        message["message_thread_id"],
        message["message_id"],
    )
    key = match[2] or match[4]
    original = message.get("caption", "")
    now = time.time()
    if not coordinator.bound(key, audience):
        dedupe = coordinator.delivery_key(key, audience)
        sent = panel.store.db.execute(
            "SELECT 1 FROM forum_notifications WHERE chat_id=? AND thread_id=? AND message_id=? "
            "AND dedupe_key=? AND purpose='flipping' AND status='sent'",
            (audience.chat, audience.thread, audience.message, dedupe),
        ).fetchone()
        if not sent or not coordinator.bind_message(key, audience):
            return "ignored"
    await panel.transport.verify_identity()
    await panel.transport.call("answerCallbackQuery", {"callback_query_id": callback["id"]})
    keyboard = []
    if match[1]:
        preview = await coordinator.preview(key, audience, now=now, clock=time.time)
        if preview is None:
            text = "EXPIRED / заявка закрыта."
        elif preview.nonce is None:
            text = "Заблокировано: " + preview.reason
        else:
            text = (
                f"Требуется {_amount(preview.required)} {preview.currency}. Подтвердите симуляцию."
            )
            keyboard = [
                [
                    {
                        "text": "Подтвердить PAPER",
                        "style": "success",
                        "callback_data": f"paper:confirm:{key}:{preview.nonce}",
                    }
                ]
            ]
        outcome = "paper_preview"
    else:
        outcome = await coordinator.confirm(key, match[5], audience, now=now, clock=time.time)
        if outcome == "rejected":
            return outcome
        text = "Записано в журнал симуляций." if outcome in {"PAPER", "PAPER_DEMO"} else outcome
    if exact_url := coordinator.bound_share_url(key, audience):
        keyboard.append([{"text": "🔗 Открыть лот", "url": exact_url}])
    response = await panel.transport.call(
        "editMessageCaption",
        {
            "chat_id": audience.chat,
            "message_thread_id": audience.thread,
            "message_id": audience.message,
            "caption": _callback_caption(original, text),
            "reply_markup": {"inline_keyboard": keyboard},
        },
    )
    return outcome if response.get("ok") is True else "paper_ui_uncertain"


def _diagnostic_placeholder():
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (800, 450), "#202934")
    draw = ImageDraw.Draw(image)
    draw.text((400, 205), "CRAFT HUNTER / PAPER", fill="#f7f9fc", anchor="mm", font_size=26)
    draw.text((400, 255), "GIFT PHOTO UNAVAILABLE", fill="#9cabbc", anchor="mm", font_size=18)
    encoded = io.BytesIO()
    image.save(encoded, format="PNG")
    return encoded.getvalue()


def demo_quote():
    return Quote(
        "portals",
        "6d216503-7294-4204-aece-ac11534640a4",
        "ask",
        Decimal("10"),
        "GRAM",
        time.time(),
        native_id="demo-mythmask",
        gift_number=172264,
        gift_name="Myth Mask",
        telegram_reference="MythMask-172264",
        attributes=(("model", "Uni Dream"), ("backdrop", "Khaki Green"), ("symbol", "Firebird")),
        photo_url="https://nft.fragment.com/gift/mythmask-172264.large.jpg",
    )
