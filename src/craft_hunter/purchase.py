"""Persistent two-step PAPER approval. The only execution target is SQLite."""

import hashlib
import json
import secrets
import sqlite3
import time
from dataclasses import astuple, dataclass
from datetime import UTC, datetime
from decimal import Decimal, DecimalException
from typing import Protocol

from .portals_listing import portals_share_url

MAX_TTL = 300


def money(value, *, positive=False):
    return (
        isinstance(value, Decimal) and value.is_finite() and (value > 0 if positive else value >= 0)
    )


@dataclass(frozen=True)
class Cashflow:
    buy_all_in: Decimal
    sell_net: Decimal
    profit: Decimal
    roi: Decimal
    payback: Decimal


def cashflow(entry, exit_price, entry_fees, exit_fees, reserve):
    if not money(entry, positive=True) or not money(exit_price, positive=True):
        return None
    if not all(money(value) for value in (entry_fees, exit_fees, reserve)):
        return None
    buy_all_in, sell_net = entry + entry_fees, exit_price - exit_fees
    profit = sell_net - buy_all_in - reserve
    roi = profit / buy_all_in * 100
    return Cashflow(buy_all_in, sell_net, profit, roi, 100 + roi)


@dataclass(frozen=True)
class Audience:
    owner: int
    bot: int
    chat: int
    thread: int
    message: int


@dataclass(frozen=True)
class Preflight:
    required: Decimal | None = None
    available: Decimal | None = None
    frozen: Decimal | None = None
    reason: str = ""
    nonce: str | None = None
    currency: str | None = None
    valid_until: float | None = None


class MarketPurchaseAdapter(Protocol):
    async def preflight(self, intent, *, now: float) -> Preflight: ...


@dataclass(frozen=True)
class ExitCheck:
    reason: str = ""
    valid_until: float | None = None


@dataclass(frozen=True)
class ExitTerms:
    strategy: str
    price: str
    rate: str
    traits_hash: str
    bid_id: str = ""
    bid_scope: str = ""
    bid_traits_hash: str = ""
    risk_reserve: str = "0"
    identity_hash: str = ""

    @staticmethod
    def traits(quote):
        return hashlib.sha256(quote.raw_attributes.encode()).hexdigest()

    @staticmethod
    def resale_identity(quote):
        parts = [
            "portals-resale-v1",
            quote.collection_id,
            quote.native_id,
            quote.currency,
            quote.gift_number,
            quote.telegram_reference,
            ExitTerms.traits(quote),
        ]
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    @classmethod
    def for_bid(cls, ask, bid, rate):
        return cls(
            "BID",
            str(bid.price),
            str(rate),
            cls.traits(ask),
            bid.native_id,
            bid.scope,
            cls.traits(bid),
        )

    @classmethod
    def for_resale(cls, ask, price, rate, *, reserve=Decimal(0)):
        return cls(
            "TRADE",
            str(price),
            str(rate),
            cls.traits(ask),
            risk_reserve=str(reserve),
            identity_hash=cls.resale_identity(ask),
        )


class PortalsPurchase:
    def __init__(self, source):
        self.source = source

    async def check_exit(self, quote, fees, terms, *, now=None):
        from .portals_exit import MAX_SNAPSHOT_AGE, match_exit, resolve_seller_rate

        if terms.traits_hash != terms.traits(quote):
            return ExitCheck("listing_traits_changed")
        if terms.strategy == "TRADE" and terms.identity_hash != terms.resale_identity(quote):
            return ExitCheck("resale_identity_changed_or_unverified")
        flag = await self.source.zero_commission(quote.collection_id)
        rate = resolve_seller_rate(fees, flag)
        if rate is None or rate != Decimal(terms.rate):
            return ExitCheck("seller_rate_changed_or_unverified")
        price = Decimal(terms.price)
        valid_until = quote.observed_at + MAX_SNAPSHOT_AGE
        if terms.strategy == "BID":
            if terms.bid_scope not in {"broad", "trait"}:
                return ExitCheck("exit_scope_invalid")
            book = await self.source.scoped_offers(quote.collection_id, terms.bid_scope, limit=50)
            if book.status != "ok":
                return ExitCheck(book.reason or "bid_unavailable")
            eligible = [
                bid
                for bid in book.quotes
                if bid.native_id == terms.bid_id
                and bid.price == price
                and bid.scope == terms.bid_scope
                and terms.traits(bid) == terms.bid_traits_hash
            ]
            outcome = match_exit(
                quote, eligible, rate, None, now=time.time() if now is None else now
            )
            if not outcome.cashflow or outcome.cashflow.profit <= 0:
                return ExitCheck("bid_changed_or_stale")
            bid = outcome.bid
            valid_until = min(valid_until, bid.observed_at + MAX_SNAPSHOT_AGE)
            if bid.expires_at is not None:
                valid_until = min(valid_until, bid.expires_at)
        elif terms.strategy == "TRADE":
            reason, competition_until = await self._resale_check(
                quote, price, rate, Decimal(terms.risk_reserve), now
            )
            if reason:
                return ExitCheck(reason)
            valid_until = min(valid_until, competition_until)
        else:
            return ExitCheck("exit_strategy_invalid")
        return ExitCheck(valid_until=valid_until)

    async def _resale_check(self, quote, price, rate, reserve, now):
        from .portals_exit import entry_blocker
        from .resale_market import competition_filters, exact_competition

        filters = competition_filters(quote)
        if filters is None:
            return "resale_traits_unverified", 0
        book = await self.source.scoped_asks(quote.collection_id, filters)
        stamp = time.time() if now is None else now
        if reason := entry_blocker(quote, stamp):
            return reason, 0
        competition = exact_competition(quote, book, now=stamp)
        if competition.reason:
            return competition.reason, 0
        if price > competition.floor:
            return "resale_exit_above_competition", 0
        flow = cashflow(quote.price, price, Decimal(0), price * rate, reserve)
        if flow is None or flow.profit <= 0:
            return "resale_no_longer_profitable", 0
        return "", competition.valid_until

    async def market_preflight(self, intent):
        if intent["currency"] != "GRAM":
            return Preflight(reason="currency_mismatch")
        detail = await self.source.detail(intent["collection"], intent["listing"])
        if detail.status != "ok":
            reason = "sold_or_delisted" if detail.status == "empty" else detail.reason
            return Preflight(reason=reason or "detail_unavailable")
        if len(detail.quotes) != 1:
            return Preflight(reason="detail_identity_unverified")
        quote = detail.quotes[0]
        if (
            quote.native_id != intent["listing"]
            or quote.currency != intent["currency"]
            or quote.collection_id != intent["collection"]
        ):
            return Preflight(reason="identity_or_currency_mismatch")
        if quote.price != Decimal(intent["price"]):
            return Preflight(reason="price_changed")
        if quote.status != "active" or quote.self_owned is not False or quote.unlocked is not True:
            return Preflight(reason="availability_ownership_or_lock")
        if quote.single_gift is not True:
            return Preflight(reason="ask_bundle_or_unverified")
        if quote.fiat_in_progress is not False:
            return Preflight(reason="ask_restricted_or_unverified")
        fees = await self.source.fees(intent["collection"])
        if fees.status != "ok" or fees.fees.seller_rate is None:
            return Preflight(reason="fee_evidence_unavailable")
        # The documented direct internal-balance purchase charges just the ask.
        # No deposit, withdrawal or offer is part of this entry route.
        required = quote.price
        exit_check = ExitCheck()
        if "exit_terms" in intent.keys():
            terms = ExitTerms(*json.loads(intent["exit_terms"]))
            exit_check = await self.check_exit(quote, fees.fees, terms)
            if exit_check.reason:
                return Preflight(reason=exit_check.reason)
        return Preflight(required=required, valid_until=exit_check.valid_until)

    async def preflight(self, intent, *, now):
        market = await self.market_preflight(intent)
        if market.reason:
            return market
        required = market.required
        balance = await self.source.balance()
        if balance.reason or balance.currency != intent["currency"] or balance.available is None:
            return Preflight(required=required, reason=balance.reason or "balance_unknown")
        if balance.available < required:
            return Preflight(required, balance.available, balance.frozen, "insufficient_balance")
        return Preflight(
            required, balance.available, balance.frozen, valid_until=market.valid_until
        )


class PurchaseCoordinator:
    def __init__(self, path, adapters=None):
        self.db = sqlite3.connect(path, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.adapters = adapters or {}
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS paper_intents(
                key TEXT PRIMARY KEY, market TEXT, collection TEXT, listing TEXT,
                currency TEXT, price TEXT, max_total TEXT, owner INTEGER, bot INTEGER,
                chat INTEGER, thread INTEGER, message INTEGER, expires REAL, demo INTEGER,
                nonce TEXT, nonce_expires REAL, preview_total TEXT,
                status TEXT NOT NULL DEFAULT 'OPEN');
            CREATE TABLE IF NOT EXISTS paper_purchase_ledger(
                key TEXT PRIMARY KEY, at REAL, day TEXT, owner INTEGER, market TEXT,
                currency TEXT, amount TEXT, demo INTEGER);
            CREATE INDEX IF NOT EXISTS paper_purchase_day
                ON paper_purchase_ledger(owner,currency,day,demo);
            CREATE TABLE IF NOT EXISTS paper_limits(
                currency TEXT PRIMARY KEY, per_trade TEXT, daily TEXT);
            CREATE TABLE IF NOT EXISTS paper_switch(
                id INTEGER PRIMARY KEY, stopped INTEGER NOT NULL);
            INSERT OR IGNORE INTO paper_switch VALUES(1,0);
            CREATE TABLE IF NOT EXISTS paper_card_deliveries(
                intent TEXT PRIMARY KEY, chat INTEGER NOT NULL, dedupe TEXT NOT NULL,
                UNIQUE(chat,dedupe));
            CREATE TABLE IF NOT EXISTS paper_listing_links(
                intent TEXT PRIMARY KEY, url TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS paper_exit_constraints(
                intent TEXT PRIMARY KEY, terms TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS paper_purchase_audit(
                at REAL NOT NULL, intent TEXT NOT NULL, outcome TEXT NOT NULL);
        """)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def configure_limit(self, currency, per_trade, daily):
        if currency not in {"GRAM", "TON", "TONNEL", "USDT"} or not (
            money(per_trade, positive=True) and money(daily, positive=True) and per_trade <= daily
        ):
            raise ValueError("Invalid PAPER limits")
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO paper_limits VALUES(?,?,?)",
                (currency, str(per_trade), str(daily)),
            )

    def emergency_stop(self, stopped):
        if type(stopped) is not bool:
            raise ValueError("Invalid stop")
        with self.db:
            self.db.execute("UPDATE paper_switch SET stopped=? WHERE id=1", (stopped,))
            if stopped:
                self.db.execute(
                    "UPDATE paper_intents SET nonce=NULL,status='STOPPED' WHERE status='OPEN'"
                )

    @property
    def stopped(self):
        return bool(self.db.execute("SELECT stopped FROM paper_switch WHERE id=1").fetchone()[0])

    def create(
        self,
        market,
        collection,
        listing,
        currency,
        price,
        max_total,
        audience,
        *,
        expires_at,
        demo=False,
        delivery_key=None,
        exact_url=None,
        exit_terms=None,
    ):
        if exact_url is not None and (
            market != "portals" or exact_url != portals_share_url(listing)
        ):
            raise ValueError("Unverified Portals listing link")
        if (
            not money(price, positive=True)
            or not money(max_total, positive=True)
            or price > max_total
        ):
            raise ValueError("Invalid order price bound")
        if market not in {"portals", "tonnel", "mrkt"} or not all(
            isinstance(value, str) and 0 < len(value) <= 512
            for value in (collection, listing, currency)
        ):
            raise ValueError("Invalid market or listing")
        if not (
            all(type(value) is int for value in astuple(audience))
            and audience.owner > 0
            and audience.bot > 0
            and audience.chat < 0
            and audience.thread > 0
            and audience.message >= 0
            and type(demo) is bool
            and type(expires_at) in (int, float)
            and 0 < expires_at < float("inf")
        ):
            raise ValueError("Invalid card binding")
        key = secrets.token_urlsafe(12)
        with self.db:
            self.db.execute(
                "INSERT INTO paper_intents(key,market,collection,listing,currency,price,max_total,"
                "owner,bot,chat,thread,message,expires,demo) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    key,
                    market,
                    collection,
                    listing,
                    currency,
                    str(price),
                    str(max_total),
                    *astuple(audience),
                    expires_at,
                    demo,
                ),
            )
            if exact_url is not None:
                self.db.execute("INSERT INTO paper_listing_links VALUES(?,?)", (key, exact_url))
            if exit_terms is not None:
                if demo or market != "portals" or not isinstance(exit_terms, ExitTerms):
                    raise ValueError("Invalid PAPER route binding")
                self.db.execute(
                    "INSERT INTO paper_exit_constraints VALUES(?,?)",
                    (key, json.dumps(astuple(exit_terms))),
                )
            if delivery_key is not None:
                self.db.execute(
                    "INSERT INTO paper_card_deliveries VALUES(?,?,?)",
                    (key, audience.chat, delivery_key),
                )
        return key

    def delivery_key(self, key, audience):
        row = self.db.execute(
            "SELECT dedupe FROM paper_card_deliveries WHERE intent=? AND chat=?",
            (key, audience.chat),
        ).fetchone()
        return row[0] if row else None

    def delivery_intent(self, chat, dedupe):
        row = self.db.execute(
            "SELECT intent FROM paper_card_deliveries WHERE chat=? AND dedupe=?",
            (chat, dedupe),
        ).fetchone()
        return row[0] if row else None

    def abandon_unclaimed(self, key):
        with self.db:
            changed = self.db.execute(
                "UPDATE paper_intents SET status='UNSENT',nonce=NULL "
                "WHERE key=? AND message=0 AND status IN ('OPEN','STOPPED')",
                (key,),
            ).rowcount
            if changed:
                self.db.execute("DELETE FROM paper_card_deliveries WHERE intent=?", (key,))
        return changed == 1

    def bind_message(self, key, audience):
        if type(audience.message) is not int or audience.message <= 0:
            raise ValueError("Invalid message")
        with self.db:
            updated = self.db.execute(
                "UPDATE paper_intents SET message=? WHERE key=? AND owner=? AND bot=? "
                "AND chat=? AND thread=? AND message=0 AND status='OPEN'",
                (audience.message, key, *astuple(audience)[:4]),
            )
        return updated.rowcount == 1

    def bound(self, key, audience):
        return (
            self.db.execute(
                "SELECT 1 FROM paper_intents WHERE key=? AND owner=? AND bot=? AND chat=? "
                "AND thread=? AND message=? AND message>0",
                (key, *astuple(audience)),
            ).fetchone()
            is not None
        )

    def bound_share_url(self, key, audience):
        row = self.db.execute(
            "SELECT link.url,intent.listing FROM paper_listing_links link "
            "JOIN paper_intents intent ON intent.key=link.intent "
            "WHERE intent.key=? AND intent.owner=? AND intent.bot=? AND intent.chat=? "
            "AND intent.thread=? AND intent.message=? AND intent.message>0",
            (key, *astuple(audience)),
        ).fetchone()
        return row[0] if row and row[0] == portals_share_url(row[1]) else None

    def _intent(self, key, audience, now):
        row = self.db.execute(
            "SELECT * FROM paper_intents WHERE key=? AND owner=? AND bot=? AND chat=? "
            "AND thread=? AND message=? AND message>0 AND status='OPEN' AND expires>?",
            (key, *astuple(audience), now),
        ).fetchone()
        return row

    def _audit(self, key, now, outcome):
        self.db.execute("INSERT INTO paper_purchase_audit VALUES(?,?,?)", (now, key, outcome))

    async def _preflight(self, row, now):
        if self.stopped:
            return Preflight(reason="emergency_stop")
        if row["demo"]:
            return Preflight(Decimal(row["price"]), Decimal(row["max_total"]), Decimal(0))
        adapter = self.adapters.get(row["market"])
        if adapter is None:
            return Preflight(reason="manual_only_no_approved_listing_or_balance")
        try:
            terms = self.db.execute(
                "SELECT terms FROM paper_exit_constraints WHERE intent=?", (row["key"],)
            ).fetchone()
            intent = {**dict(row), "exit_terms": terms[0]} if terms else row
            result = await adapter.preflight(intent, now=now)
        except (OSError, ValueError, KeyError, TypeError, TimeoutError, DecimalException):
            return Preflight(reason="read_only_preflight_unavailable")
        if result.reason:
            return result
        if (
            not money(result.required, positive=True)
            or not money(result.available)
            or not money(result.frozen)
            or result.required > result.available
            or result.required > Decimal(row["max_total"])
        ):
            return Preflight(reason="cost_or_balance_invalid")
        return result

    async def preview(self, key, audience, *, now, clock=None):
        row = self._intent(key, audience, now)
        if row is None:
            return None
        result = await self._preflight(row, now)
        fresh = now if clock is None else clock()
        if result.valid_until is not None and result.valid_until <= fresh:
            return Preflight(reason="exit_expired")
        if result.reason or (
            not row["demo"]
            and not self._within_limits(
                row, result.required, datetime.fromtimestamp(fresh, UTC).date().isoformat()
            )
        ):
            reason = result.reason or "paper_limit"
            with self.db:
                self._audit(key, fresh, reason)
            return Preflight(reason=reason)
        nonce = secrets.token_urlsafe(9)
        with self.db:
            changed = self.db.execute(
                "UPDATE paper_intents SET nonce=?,nonce_expires=?,preview_total=? "
                "WHERE key=? AND status='OPEN' AND expires>? AND "
                "IFNULL(nonce,'')=IFNULL(?,'') AND NOT "
                "(SELECT stopped FROM paper_switch WHERE id=1)",
                (
                    nonce,
                    min(row["expires"], fresh + 60),
                    str(result.required),
                    key,
                    fresh,
                    row["nonce"],
                ),
            ).rowcount
            if changed:
                self._audit(key, fresh, "preview")
        if not changed:
            return Preflight(reason="preview_superseded_or_expired")
        return Preflight(
            result.required,
            result.available,
            result.frozen,
            nonce=nonce,
            currency=row["currency"],
        )

    async def confirm(self, key, nonce, audience, *, now, clock=None):
        row = self._intent(key, audience, now)
        if row is None or not nonce or row["nonce"] != nonce or row["nonce_expires"] <= now:
            return "rejected"
        result = await self._preflight(row, now)
        fresh = now if clock is None else clock()
        self.db.execute("BEGIN IMMEDIATE")
        with self.db:
            current = self._intent(key, audience, fresh)
            if (
                current is None
                or current["nonce"] != nonce
                or current["nonce_expires"] <= fresh
                or self.stopped
            ):
                return "rejected"
            self.db.execute("UPDATE paper_intents SET nonce=NULL WHERE key=?", (key,))
            if result.reason:
                self._audit(key, fresh, result.reason)
                return result.reason
            if result.valid_until is not None and result.valid_until <= fresh:
                self._audit(key, fresh, "exit_expired")
                return "exit_expired"
            if result.required != Decimal(row["preview_total"]):
                self._audit(key, fresh, "total_changed")
                return "total_changed"
            return self._commit(row, result.required, fresh)

    def _commit(self, row, required, now):
        day = datetime.fromtimestamp(now, UTC).date().isoformat()
        if not row["demo"] and not self._within_limits(row, required, day):
            self._audit(row["key"], now, "paper_limit")
            return "paper_limit"
        self.db.execute(
            "INSERT INTO paper_purchase_ledger VALUES(?,?,?,?,?,?,?,?)",
            (
                row["key"],
                now,
                day,
                row["owner"],
                row["market"],
                row["currency"],
                str(required),
                row["demo"],
            ),
        )
        status = "PAPER_DEMO" if row["demo"] else "PAPER"
        self.db.execute("UPDATE paper_intents SET status=? WHERE key=?", (status, row["key"]))
        self._audit(row["key"], now, status)
        return status

    def _within_limits(self, row, required, day):
        limits = self.db.execute(
            "SELECT per_trade,daily FROM paper_limits WHERE currency=?", (row["currency"],)
        ).fetchone()
        if not limits or required > Decimal(limits["per_trade"]):
            return False
        spent = sum(
            (
                Decimal(entry[0])
                for entry in self.db.execute(
                    "SELECT amount FROM paper_purchase_ledger WHERE owner=? AND currency=? "
                    "AND day=? AND demo=0",
                    (row["owner"], row["currency"], day),
                )
            ),
            Decimal(0),
        )
        return spent + required <= Decimal(limits["daily"])

    def recent(self, limit=3):
        return self.db.execute(
            "SELECT at,market,currency,amount,demo FROM paper_purchase_ledger "
            "ORDER BY at DESC LIMIT ?",
            (limit,),
        ).fetchall()

    def ledger(self):
        row = self.db.execute(
            "SELECT count(*) FILTER (WHERE demo=0), count(*) FILTER (WHERE demo=1) "
            "FROM paper_purchase_ledger"
        ).fetchone()
        return tuple(row)
