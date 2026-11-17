from dataclasses import replace
from decimal import Decimal

from craft_hunter.markets import Quote


def test_restrictive_bid_does_not_apply_to_cheaper_unrelated_traits():
    from craft_hunter.market_binding import scope_matches

    q = Quote(
        "portals",
        "collection",
        "ask",
        Decimal("11"),
        "GRAM",
        100,
        raw_attributes=(
            '[{"type":"model","value":"Cuban Pete"},{"type":"backdrop","value":"Roman Silver"}]'
        ),
    )
    bid = replace(
        q,
        side="bid",
        scope="trait",
        raw_attributes='{"models":["Enderman"],"backdrops":["Black"],"symbols":[]}',
    )
    assert scope_matches(q, bid) is False
    assert (
        scope_matches(
            q,
            replace(
                bid,
                raw_attributes='{"models":["Cuban Pete","Enderman"],"backdrops":[],"symbols":[]}',
            ),
        )
        is True
    )
    assert scope_matches(q, replace(bid, raw_attributes='{"unknown_rule":[]}')) is None


def test_binding_requires_same_slug_and_exact_official_trait_names():
    from craft_hunter.market_binding import bind_ask

    q = Quote(
        "portals",
        "collection",
        "ask",
        Decimal("11"),
        "GRAM",
        100,
        telegram_reference="MythMask-1",
        native_id="venue-id",
        raw_attributes=(
            '[{"type":"model","value":"Steel Wisdom"},{"type":"backdrop","value":"Black"}]'
        ),
    )
    b = dict(
        slug="MythMask-1",
        model_name="Steel Wisdom",
        model_id="123",
        backdrop_name="Black",
        backdrop_id="7",
        number=1,
        crafted=True,
        burned=False,
        observed_at=100,
    )
    quote, traits, verified = bind_ask(q, b, now=100)
    assert verified and quote.item_id == "MythMask-1"
    assert dict(quote.attributes) == {"model": "123", "backdrop": "7"}
    assert traits.model_id == "123"
    assert not bind_ask(q, b | {"model_name": "Other"}, now=100)[2]
    assert not bind_ask(q, b | {"slug": "MythMask-2"}, now=100)[2]
    assert not bind_ask(q, b, now=131)[2]
