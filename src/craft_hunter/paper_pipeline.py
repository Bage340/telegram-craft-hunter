"""Evidence-only paper evaluation and a durable local notification outbox.

No transport or financial operations live here. Callers supply verified facts;
missing evidence is persisted as a review decision, never filled with estimates.
"""

import hashlib
import json
import math
import sqlite3
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from decimal import Decimal, DecimalException
from pathlib import Path
from typing import Literal

from .markets import FeeSchedule, PaperProfit, Quote, TransferRoute, paper_profit
from .valuation import (
    GiftTraits,
    MarketEvidence,
    PairKey,
    ValuationPolicy,
    ValuationResult,
    VisualMatch,
    score_opportunity,
)


@dataclass(frozen=True)
class DemandEvidence:
    """Explicit caller measurements, not inferred from a price or trait label."""

    source: str
    observed_at: float
    confidence: float
    demand_score: float
    recent_sales: int
    comparable_sales: int
    verified: bool = False


@dataclass(frozen=True)
class PaperCandidate:
    gift_id: str
    traits: GiftTraits
    ask: Quote | None = None
    bid: Quote | None = None
    fees: FeeSchedule | None = None
    route: TransferRoute | None = None
    traits_source: str = ""
    traits_verified: bool = False
    demand: DemandEvidence | None = None
    risk_reserve: Decimal | None = None
    input_reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class PaperEvaluation:
    candidate: PaperCandidate
    policy: ValuationPolicy
    evaluated_at: float
    mode: Literal["same_market", "cross_market", "unknown"]
    profit: PaperProfit
    market: MarketEvidence | None
    result: ValuationResult
    reasons: tuple[str, ...]
    paper_only: bool = True


def _finite(value: object) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _candidate_errors(c: PaperCandidate, p: ValuationPolicy, now: float) -> list[str]:
    errors = list(c.input_reasons)
    if c.traits_verified is not True or not c.traits_source.strip():
        errors.append("traits_unverified")
    if not c.gift_id or not c.ask or c.ask.item_id != c.gift_id:
        errors.append("gift_identity_unknown")
    if c.ask:
        attributes = dict(c.ask.attributes)
        if (
            c.ask.collection_id != c.traits.collection_id
            or not c.traits.model_id
            or not c.traits.backdrop_id
            or attributes.get("model") != c.traits.model_id
            or attributes.get("backdrop") != c.traits.backdrop_id
            or len(attributes) != len(c.ask.attributes)
        ):
            errors.append("traits_mismatch")
    for quote in (c.ask, c.bid):
        if quote is None:
            continue
        if (
            not _finite(quote.observed_at)
            or (
                quote.source_at is not None
                and (not _finite(quote.source_at) or quote.source_at > now)
            )
            or (quote.expires_at is not None and not _finite(quote.expires_at))
        ):
            errors.append("invalid_quote_time")
        if quote.currency != p.currency:
            errors.append("currency_mismatch")
        if quote.attributes_verified is not True:
            errors.append("attributes_unverified")
        if not quote.source.strip():
            errors.append("source_unverified")
    if c.fees and not c.fees.source.strip():
        errors.append("missing_fees")
    if c.route and (
        c.route.verified is not True or c.route.unlocked is not True or not c.route.source.strip()
    ):
        errors.append("route_unverified")
    if (
        not isinstance(c.risk_reserve, Decimal)
        or not c.risk_reserve.is_finite()
        or c.risk_reserve < 0
    ):
        errors.append("risk_reserve_unknown")
    d = c.demand
    if d is None:
        errors.append("demand_missing")
    elif (
        d.verified is not True
        or not d.source.strip()
        or not _finite(d.observed_at)
        or not 0 <= now - d.observed_at <= p.max_market_age_seconds
        or any(not _finite(v) or not 0 <= v <= 1 for v in (d.confidence, d.demand_score))
        or type(d.recent_sales) is not int
        or d.recent_sales < 1
        or type(d.comparable_sales) is not int
        or d.comparable_sales < p.min_comparable_sales
    ):
        errors.append("demand_unverified")
    return errors


def evaluate_candidate(
    candidate: PaperCandidate,
    policy: ValuationPolicy,
    *,
    now: float,
    visual_cache: Mapping[PairKey, VisualMatch] | None = None,
) -> PaperEvaluation:
    """Combine conservative executable-bid economics and the existing tier policy.

    Quote age uses observation time, not a listing's creation time. Source event
    times are preserved and checked for invalid/future timestamps. No FX exists:
    all quotes, complete all-leg fees and policy must use the exact same ticker.
    """
    if not _finite(now):
        raise ValueError("Invalid evaluation time")
    c = candidate
    errors = _candidate_errors(c, policy, now)
    mode = "unknown"
    if c.ask and c.bid:
        mode = "same_market" if c.ask.market == c.bid.market else "cross_market"
    # Invalid optional quote times must not reach less strict legacy arithmetic.
    if "invalid_quote_time" in errors:
        profit = PaperProfit(reasons=("invalid_quote_time",))
    else:
        try:
            profit = paper_profit(
                c.ask,
                c.bid,
                c.fees or FeeSchedule(),
                c.route or TransferRoute("", ""),
                now=now,
                max_age=min(30, policy.max_market_age_seconds),
            )
        except (DecimalException, OverflowError):
            profit = PaperProfit(reasons=("invalid_arithmetic",))
    errors.extend(profit.reasons)
    market = None
    if not errors and profit.profit is not None:
        assert c.ask and c.bid and c.demand and c.fees and c.route
        market = MarketEvidence(
            collection_id=c.traits.collection_id,
            model_id=c.traits.model_id,
            backdrop_id=c.traits.backdrop_id,
            source="; ".join((c.ask.source, c.bid.source, c.fees.source, c.demand.source)),
            observed_at=min(c.ask.observed_at, c.bid.observed_at, c.demand.observed_at),
            currency=c.ask.currency,
            conservative_sale=c.bid.price,
            acquisition_cost=c.ask.price,
            total_fees=c.bid.price - profit.profit - c.ask.price,
            risk_reserve=c.risk_reserve,
            entry_fees=profit.buy_all_in - c.ask.price,
            confidence=c.demand.confidence,
            demand_score=c.demand.demand_score,
            recent_sales=c.demand.recent_sales,
            comparable_sales=c.demand.comparable_sales,
            exit_kind="BID",
            active_bids=c.bid.depth,
            exit_executable=True,
            costs_complete=True,
            fx_verified=True,  # Exact ticker equality; no currency conversion.
            transfer_verified=True,
            material_attributes_match=True,
        )
    try:
        result = score_opportunity(c.traits, market, policy, now=now, visual_cache=visual_cache)
    except DecimalException:
        market = None
        errors.append("invalid_arithmetic")
        result = score_opportunity(c.traits, None, policy, now=now, visual_cache=visual_cache)
    reasons = tuple(dict.fromkeys((*errors, *result.reasons)))
    result = replace(result, reasons=reasons)
    return PaperEvaluation(c, policy, now, mode, profit, market, result, reasons)


def _json_value(value: object) -> object:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    return value


def _encode(value: object) -> str:
    return json.dumps(_json_value(value), sort_keys=True, ensure_ascii=False, allow_nan=False)


def _opportunity_id(c: PaperCandidate, p: ValuationPolicy) -> str:
    # Identity/economics, not repeated snapshot time, controls alert deduplication.
    quotes = []
    for q in (c.ask, c.bid):
        quotes.append(
            None
            if q is None
            else {
                key: value
                for key, value in asdict(q).items()
                if key
                in {
                    "market",
                    "collection_id",
                    "item_id",
                    "native_id",
                    "side",
                    "price",
                    "currency",
                    "scope",
                    "attributes",
                }
            }
        )
    identity = {
        "gift_id": c.gift_id,
        "traits": asdict(c.traits),
        "quotes": quotes,
        "fees": asdict(c.fees) if c.fees else None,
        "route": asdict(c.route) if c.route else None,
        "risk_reserve": c.risk_reserve,
        "policy": asdict(p),
    }
    return hashlib.sha256(_encode(identity).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SavedEvaluation:
    opportunity_id: str
    inserted: bool
    evaluation: PaperEvaluation


@dataclass(frozen=True)
class OutboxEntry:
    outbox_id: str
    opportunity_id: str
    payload: str
    status: str
    detail: str
    expires_at: float


class PaperStore:
    """Atomic evaluation/outbox persistence; claimed sends are never auto-replayed."""

    def __init__(self, path: str | Path):
        self.db = sqlite3.connect(path, timeout=5)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS paper_opportunities(
                opportunity_id TEXT PRIMARY KEY, evaluated_at REAL NOT NULL,
                status TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS paper_notification_outbox(
                outbox_id TEXT PRIMARY KEY, opportunity_id TEXT NOT NULL UNIQUE,
                payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending','sending','sent','failed','uncertain')),
                detail TEXT NOT NULL DEFAULT '', expires_at REAL NOT NULL);
        """)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def evaluate_and_save(
        self,
        candidate: PaperCandidate,
        policy: ValuationPolicy,
        *,
        now: float,
        visual_cache: Mapping[PairKey, VisualMatch] | None = None,
    ) -> SavedEvaluation:
        evaluation = evaluate_candidate(candidate, policy, now=now, visual_cache=visual_cache)
        key, payload = _opportunity_id(candidate, policy), _encode(asdict(evaluation))
        with self.db:
            inserted = (
                self.db.execute(
                    "INSERT OR IGNORE INTO paper_opportunities VALUES(?,?,?,?)",
                    (key, now, evaluation.result.status, payload),
                ).rowcount
                == 1
            )
            self.db.execute(
                "UPDATE paper_opportunities SET evaluated_at=?,status=?,payload=? "
                "WHERE opportunity_id=?",
                (now, evaluation.result.status, payload, key),
            )
            if evaluation.result.status == "ACCEPT":
                assert candidate.ask and candidate.bid and candidate.demand
                expires_at = min(
                    min(candidate.ask.observed_at, candidate.bid.observed_at)
                    + min(30, policy.max_market_age_seconds),
                    candidate.demand.observed_at + policy.max_market_age_seconds,
                    candidate.ask.expires_at or math.inf,
                    candidate.bid.expires_at or math.inf,
                )
                self.db.execute(
                    "INSERT OR IGNORE INTO paper_notification_outbox"
                    "(outbox_id,opportunity_id,payload,expires_at) VALUES(?,?,?,?)",
                    (key, key, payload, expires_at),
                )
                # These failures occur before any dispatch; refreshed evidence is safe.
                self.db.execute(
                    "UPDATE paper_notification_outbox SET status='pending',detail='' "
                    "WHERE outbox_id=? AND status='failed' "
                    "AND detail IN ('snapshot_expired','evaluation_no_longer_accepted')",
                    (key,),
                )
                self.db.execute(
                    "UPDATE paper_notification_outbox SET payload=?,expires_at=? "
                    "WHERE outbox_id=? AND status='pending'",
                    (payload, expires_at, key),
                )
            else:
                self.db.execute(
                    "UPDATE paper_notification_outbox SET status='failed',"
                    "detail='evaluation_no_longer_accepted' WHERE outbox_id=? AND status='pending'",
                    (key,),
                )
        return SavedEvaluation(key, inserted, evaluation)

    def get(self, opportunity_id: str) -> dict | None:
        row = self.db.execute(
            "SELECT payload FROM paper_opportunities WHERE opportunity_id=?",
            (opportunity_id,),
        ).fetchone()
        return json.loads(row[0]) if row else None

    def pending(self, *, limit: int = 100) -> tuple[OutboxEntry, ...]:
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("Outbox limit must be between 1 and 1000")
        return tuple(
            OutboxEntry(*row)
            for row in self.db.execute(
                "SELECT outbox_id,opportunity_id,payload,status,detail,expires_at "
                "FROM paper_notification_outbox WHERE status='pending' ORDER BY rowid LIMIT ?",
                (limit,),
            )
        )

    def claim(self, outbox_id: str, *, now: float) -> OutboxEntry | None:
        if not _finite(now):
            raise ValueError("Invalid dispatch time")
        with self.db:
            self.db.execute(
                "UPDATE paper_notification_outbox SET status='failed',detail='snapshot_expired' "
                "WHERE outbox_id=? AND status='pending' AND expires_at<=?",
                (outbox_id, now),
            )
            row = self.db.execute(
                "UPDATE paper_notification_outbox SET status='sending' "
                "WHERE outbox_id=? AND status='pending' AND expires_at>? "
                "AND EXISTS(SELECT 1 FROM paper_opportunities p "
                "WHERE p.opportunity_id=paper_notification_outbox.opportunity_id "
                "AND p.status='ACCEPT' AND p.evaluated_at<=?) "
                "RETURNING outbox_id,opportunity_id,payload,status,detail,expires_at",
                (outbox_id, now, now),
            ).fetchone()
        return OutboxEntry(*row) if row else None

    def settle(
        self,
        outbox_id: str,
        status: Literal["sent", "failed", "uncertain"],
        *,
        detail: str = "",
    ) -> None:
        if status not in {"sent", "failed", "uncertain"}:
            raise ValueError("Invalid terminal outbox status")
        with self.db:
            updated = self.db.execute(
                "UPDATE paper_notification_outbox SET status=?,detail=? "
                "WHERE outbox_id=? AND status='sending'",
                (status, detail, outbox_id),
            ).rowcount
            if updated != 1:
                raise ValueError("Outbox entry is not sending")
