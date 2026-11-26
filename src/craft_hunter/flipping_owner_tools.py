"""Owner commands for local evidence and one bounded, read-only Portals check."""

import asyncio
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, DecimalException
from statistics import median

from .flipping_market_screen import MarketScreen
from .flipping_options import matches
from .flipping_sources import sources
from .flipping_valuation import make_policy
from .instance import InstanceBusy, InstanceLock
from .market_ask_context import MIN_PEERS
from .market_comparisons import ComparisonIndex
from .market_funnel import BID, RESALE
from .market_history import DAY, DISPLAY_SALE_DAYS, SaleStore
from .portals_catalog import FRESH_FOR, PAUSE_REASONS, ListingStore
from .portals_exit import MAX_SNAPSHOT_AGE
from .portals_listing import PORTALS_LISTINGS, portals_share_url
from .purchase import money

COMMANDS = {
    "/flip_recheck",
    "/flip_model",
    "/flip_candidates",
    "/flip_watch",
    "/flip_unwatch",
    "/flip_ledger",
}
HELP = (
    "Команды PAPER\n"
    "/flip_recheck <лот> · /flip_model <лот>\n"
    "/flip_candidates · /flip_ledger\n"
    "/flip_watch [лот] · /flip_unwatch <лот>\n"
    "Лот — UUID из каталога или точная ссылка Portals."
)
RECHECK_SECONDS = 35
BLOCKER_LABELS = {
    "active_matching_bid_unverified": "подходящая заявка не подтверждена",
    "nonpositive_net": "нет прибыли после расходов",
    "RESALE_TOO_FEW_EXACT": "недостаточно точных независимых продаж",
    "SALES_UNAVAILABLE": "сопоставимые продажи недоступны",
    "RESALE_COMPETITION_REQUIRED": "конкурирующие лоты не проверены",
    "RELIST_SELL_THROUGH_UNVERIFIED": "ликвидность перепродажи не подтверждена",
}


@dataclass(frozen=True)
class OwnerCommand:
    name: str
    argument: str

    @property
    def recheck(self):
        return self.name == "/flip_recheck"


def _listing_id(argument):
    listing = argument.removeprefix(PORTALS_LISTINGS)
    canonical = portals_share_url(listing)
    if canonical and (argument == listing or argument == canonical):
        return listing.lower()
    return None


def _blocker_label(reason):
    return BLOCKER_LABELS.get(reason, _label(reason)) if isinstance(reason, str) else "—"


def _price(value, *, places=9):
    try:
        amount = Decimal(value)
    except (DecimalException, TypeError, ValueError):
        return "—"
    if not amount.is_finite():
        return "—"
    if amount.is_zero():
        return "0"
    if amount.adjusted() < -places or amount.adjusted() > 14:
        return format(amount, ".4E")
    return format(amount, f".{places}f").rstrip("0").rstrip(".")


def _utc(at):
    return datetime.fromtimestamp(at, UTC).strftime("%d.%m %H:%M UTC")


def _label(value):
    label = " ".join(str(value).split()) if value else ""
    return "".join(char for char in label[:64] if char.isprintable()) or "—"


class FlippingOwnerTools:
    def __init__(self, worker):
        self.worker = worker
        self.listing_path = worker.folder / "v15-listings.sqlite3"
        self.sale_path = worker.folder / "v15-sales.sqlite3"

    async def execute(self, request):
        name, argument = request.name, request.argument
        now = time.time()
        if name in {"/flip_candidates", "/flip_ledger"}:
            if argument:
                return f"Формат команды · {name}"
            return self._candidates(now) if name == "/flip_candidates" else self._ledger()
        if name == "/flip_watch" and not argument:
            with ListingStore(self.listing_path) as listings:
                return self._watch_list(listings, now)
        listing = _listing_id(argument)
        if listing is None:
            return f"Формат команды · {name} <UUID или точная ссылка Portals>"
        if request.recheck:
            return await self._recheck(listing)
        with ListingStore(self.listing_path) as listings:
            quote = listings.known_quote(listing)
            if quote is None or quote.native_id != listing:
                return "Лот Portals пока отсутствует в локальном каталоге."
            if name == "/flip_model":
                return self._model(listings, quote, now)
            if name == "/flip_unwatch":
                if listings.set_owner_watch(listing, False, now):
                    return "Лот удалён из личного наблюдения."
                return "Лот отсутствует в личном наблюдении."
            if listings.set_owner_watch(listing, True, now):
                return "Лот в личном наблюдении\n" + self._watch_row(listings, quote, now)
            return "Личное наблюдение заполнено или лот недоступен для наблюдения."

    @staticmethod
    def _watch_list(listings, now):
        quotes = listings.owner_watch(now)
        if not quotes:
            return "Личное наблюдение пусто. Добавьте лот через /flip_watch <лот>."
        rows = [
            FlippingOwnerTools._watch_row(listings, quote, now, change_limit=1) for quote in quotes
        ]
        return "Личное наблюдение Portals\n" + "\n\n".join(rows)

    @staticmethod
    def _watch_row(listings, quote, now, *, change_limit=2):
        listing = quote.native_id
        presence = listings.exact_presence(listing)
        if presence and presence[0] == "not_listed" and presence[1] >= quote.observed_at:
            state = f"точный поиск не нашёл лот · {_utc(presence[1])}"
        elif 0 <= now - quote.observed_at <= FRESH_FOR:
            state = f"наблюдался · {_utc(quote.observed_at)}"
        else:
            state = f"устаревшее наблюдение · {_utc(quote.observed_at)}"
        rows = [
            f"{_label(quote.gift_name)} · {_price(quote.price)} GRAM",
            f"{listing} · {state}",
        ]
        changes = listings.db.execute(
            "SELECT price,at FROM listing_events WHERE listing=? AND kind='price_changed' "
            "AND currency='GRAM' AND at BETWEEN ? AND ? ORDER BY at DESC,id DESC LIMIT ?",
            (listing, now - DAY, now, change_limit),
        ).fetchall()
        if changes:
            rows.append(
                "Изменения за сутки · "
                + ", ".join(f"{_price(price)} GRAM ({_utc(at)})" for price, at in changes)
            )
        return "\n".join(rows)

    def _model(self, listings, quote, now):
        model = dict(quote.attributes).get("model")
        if not model or (quote.market, quote.side, quote.currency) != ("portals", "ask", "GRAM"):
            return "В локальном каталоге нет модели этого лота по данным Portals."
        collection = quote.collection_id
        with SaleStore(self.sale_path) as sales:
            history = sales.comparables(quote, now=now)
        model_sales = [
            (stamp, price)
            for stamp, price, traits, _, _, _ in history
            if traits.get("model") == model
        ]
        profile = ComparisonIndex(history, now=now).profile(quote, days=DISPLAY_SALE_DAYS)
        rows = [f"Модель Portals · {_label(quote.gift_name)} / {_label(model)}", quote.native_id]
        for window in profile:
            if window.level != "C":
                continue
            amounts = [price for stamp, price in model_sales if stamp >= now - window.days * DAY]
            row = f"{window.days} дн. · выборка {len(amounts)} продаж / {window.gifts} подарков"
            if amounts:
                row += (
                    f" · средняя {_price(sum(amounts) / len(amounts))} GRAM"
                    f" · медиана по подаркам {_price(window.median)} GRAM"
                )
            rows.append(row)
        index = listings.model_asks(collection, now)
        prices = [
            price for price, listing in index.groups.get(model, ()) if listing != quote.native_id
        ]
        rows.append(
            f"Свежие цены лотов · {len(prices)} · минимум {_price(min(prices))} GRAM"
            f" · медиана {_price(median(prices))} GRAM"
            if len(prices) >= MIN_PEERS
            else "Свежие цены лотов · недостаточно наблюдений"
        )
        past = listings.past_model_floor(collection, model, now)
        rows.append(
            f"Прошлый минимум выборки · {_price(past[0])} GRAM · {past[2]} лотов · {_utc(past[1])}"
            if past
            else "Прошлый минимум выборки · нет данных за 1–24 ч"
        )
        return "\n".join(rows)

    def _candidates(self, now):
        with SaleStore(self.sale_path) as sales:
            rows = ["Решения PAPER за 24 ч"]
            for title, categories in (
                ("Кандидаты PAPER", ("INSTANT BID", "MARKET FLIP")),
                ("WATCHLIST", ("WATCHLIST", "WATCHLIST")),
            ):
                rows.append("\n" + title)
                decisions = self._recent_decisions(sales, categories, now)
                rows.extend(decisions or ["Нет записей"])
        return "\n".join(rows)

    @staticmethod
    def _recent_decisions(sales, categories, now, listing=None):
        query = """
            SELECT d.listing,d.category,d.observed,d.basis FROM market_decisions d
            WHERE d.market='portals' AND (d.listing,d.category,d.observed) IN (
                SELECT listing,category,max(observed) FROM market_decisions
                WHERE market='portals' AND category IN (?,?) AND observed BETWEEN ? AND ?
        """
        args = (*categories, now - DAY, now)
        if listing is not None:
            query += " AND listing=? AND observed=?"
            args = (*args, *listing)
        rows = sales.db.execute(
            query
            + " GROUP BY listing,category) ORDER BY d.observed DESC,d.listing,d.category LIMIT 40",
            args,
        )
        output = []
        for native_id, category, observed, raw in rows:
            if not portals_share_url(native_id):
                continue
            try:
                payload = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if not isinstance(payload, dict):
                continue
            head = f"{category} · {native_id} · {_utc(observed)}"
            rank = (0, Decimal(0), observed)
            if category == "WATCHLIST":
                detail = (
                    f"Цена {_price(payload.get('entry'))} GRAM · "
                    f"ориентир {_price(payload.get('reference'))} GRAM"
                )
                for strategy, key in ((BID, "bid_blocker"), (RESALE, "resale_blocker")):
                    if reason := payload.get(key):
                        detail += f"\n{strategy} · {_blocker_label(reason)}"
            else:
                try:
                    net = Decimal(payload.get("net", "0"))
                except (DecimalException, TypeError, ValueError):
                    continue
                if not net.is_finite():
                    continue
                tier = payload.get("tier")
                rank = ({"T1": 3, "T2": 2, "T3": 1}.get(tier, 0), net, observed)
                detail = (
                    f"{_label(tier)} · "
                    f"оценка нетто {_price(payload.get('net'))} GRAM · "
                    f"ROI {_price(payload.get('roi'), places=2)}%"
                )
                if payload.get("downside_net") is not None:
                    detail += f" · нижняя оценка нетто {_price(payload['downside_net'])} GRAM"
            output.append((rank, f"{head}\n{detail}"))
        return [text for _, text in sorted(output, reverse=True)[:5]]

    def _ledger(self):
        paper, demos = self.worker.purchase.ledger()
        rows = [f"Журнал PAPER · записей {paper} · демо {demos}"]
        for at, market, currency, amount, demo in self.worker.purchase.recent(limit=5):
            mode = "PAPER DEMO" if demo else "PAPER"
            rows.append(
                f"{mode} · {_label(market)} · {_price(amount)} {_label(currency)} · {_utc(at)}"
            )
        return "\n".join(rows)

    def _can_read(self, version):
        current, options = self.worker.settings()
        return current == version and options["portals"] and not self.worker.purchase.stopped

    async def _recheck(self, listing):
        version, options = self.worker.settings()
        if not self._can_read(version):
            return "PAPER или Portals на паузе. Откройте /settings."
        try:
            with InstanceLock(self.worker.folder / "v15-scanner.lock"):
                with ListingStore(self.listing_path) as listings:
                    known = listings.known_quote(listing)
                    if (
                        known is None
                        or known.native_id != listing
                        or known.market != "portals"
                        or known.currency != "GRAM"
                        or not listings.active_collection(known.collection_id)
                    ):
                        return "Лот Portals не найден в локальном каталоге активных коллекций."
                    retry = listings.stamp("retry", 0)
                    if retry > time.time():
                        return f"Portals отложил повторную проверку до {_utc(retry)}."
                    if not self._can_read(version):
                        return "PAPER или Portals на паузе."
                    source = sources(self.worker.folder, enabled=("portals",))["portals"]
                    try:
                        async with asyncio.timeout(RECHECK_SECONDS):
                            return await self._read(source, listings, known, version, options)
                    finally:
                        await source.close()
        except InstanceBusy:
            return "Сканер Portals занят. Повторите команду после завершения обхода."
        except TimeoutError:
            return "Время ручной проверки Portals истекло."

    async def _read(self, source, listings, known, version, options):
        collection, listing = known.collection_id, known.native_id
        snapshot = await source.detail(collection, listing)
        now = time.time()
        if snapshot.reason in PAUSE_REASONS:
            wait = 30 if snapshot.reason == "rate_limited" else 300
            listings.pause(max(now + wait, snapshot.retry_at))
            return "Portals временно приостановил повторную проверку."
        if not self._can_read(version):
            return "Ручная проверка остановлена настройками PAPER."
        if snapshot.market != "portals" or snapshot.stale:
            return "Portals не подтвердил актуальные данные лота."
        if snapshot.status == "empty" and snapshot.rows == 0:
            listings.mark_exact_presence(listing, collection, "not_listed", now)
            return "Точный поиск Portals не нашёл активный лот. Продажа не подтверждена."
        if snapshot.status != "ok" or len(snapshot.quotes) != 1:
            return "Portals не подтвердил актуальные данные лота."
        quote = snapshot.quotes[0]
        if (
            quote.native_id != listing
            or quote.collection_id != collection
            or (quote.market, quote.side, quote.currency, quote.status)
            != ("portals", "ask", "GRAM", "active")
            or not 0 <= now - quote.observed_at < MAX_SNAPSHOT_AGE
            or not money(quote.price, positive=True)
        ):
            return "Portals не подтвердил активный лот с ожидаемыми UUID и коллекцией."
        listings.record_priority_detail(quote, queue_priority=False)
        listings.mark_exact_presence(listing, collection, "observed", quote.observed_at)
        with SaleStore(self.sale_path) as sales:
            screen = MarketScreen(
                source,
                sales,
                policy=make_policy(
                    Decimal(options["profit"]),
                    Decimal(options["roi"]) / 100,
                    enable_t3="T3" in options["tiers"],
                ),
                keep_scanning=lambda: self._can_read(version),
                filters=lambda ask: matches(options, ask),
                enabled_tiers=options["tiers"],
                listing_store=listings,
            )
            pause = await screen.page(
                collection, (quote,), listings.commission(collection), sample="manual"
            )
            if pause:
                listings.pause(time.time() + 30)
                return "Portals ограничил анализ. Последняя подтверждённая цена сохранена."
            if not self._can_read(version):
                return "Ручная проверка остановлена настройками PAPER."
            result = self._recent_decisions(
                sales, ("INSTANT BID", "MARKET FLIP"), time.time(), (listing, quote.observed_at)
            )
            if result:
                assessment = "\n".join(result)
            else:
                summary = screen.summary()
                assessment = "Кандидат PAPER не подтверждён."
                for strategy in (BID, RESALE):
                    bucket = summary["funnel"][strategy]["total"]
                    reason = next(iter(bucket["reasons"]), "не прошёл настройки или проверку")
                    assessment += f"\n{strategy} · {_blocker_label(reason)}"
        return (
            f"Проверка PAPER · {_label(quote.gift_name)} · {_price(quote.price)} GRAM\n{assessment}"
        )
