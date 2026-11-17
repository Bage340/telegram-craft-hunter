from decimal import Decimal

import pytest

from craft_hunter.owners import normalize_owner, prepare_offer


def test_none_alias_vector_and_absent_username_are_not_hidden_owner_or_error():
    owner = normalize_owner(
        {"owner_id": {"user_id": 42}},
        [{"id": 42, "username": None, "usernames": None, "access_hash": 99}],
        [],
        observed_at=100,
        now=101,
    )
    assert owner["status"] == "owner_peer_verified" and owner["username_status"] == "absent"
    assert owner["profile_url"] is None and owner["input_peer"]["user_id"] == 42


def test_premium_user_flag_is_only_hint_until_effective_conditions_are_read():
    owner = normalize_owner(
        {"owner_id": {"user_id": 42}},
        [{"id": 42, "username": "x", "contact_require_premium": True}],
        [],
        observed_at=100,
        now=101,
    )
    assert owner["contact"] == "premium_requirement_hint" and not owner["can_message"]
    assert owner["username"] == "x"


def test_name_host_released_and_wallet_never_become_contact():
    g = {"owner_name": "@not_verified", "host_id": {"user_id": 5}, "released_by": {"user_id": 6}}
    o = normalize_owner(g, [], [], observed_at=100, now=101)
    assert o["status"] == "display_name_only" and o["profile_url"] is None
    assert not o["can_message"]
    assert (
        normalize_owner(g | {"owner_address": "wallet"}, [], [], observed_at=100, now=101)["status"]
        == "wallet_only"
    )
    assert normalize_owner({}, [], [], observed_at=100, now=101)["status"] == "hidden"


def test_owner_entity_must_match_and_expiry_never_enables_contact():
    g = {"owner_id": {"user_id": 5}}
    o = normalize_owner(g, [{"id": 6, "username": "wrong"}], [], observed_at=100, now=101)
    assert o["status"] == "owner_peer_verified" and o["profile_url"] is None
    o = normalize_owner(
        g, [{"id": 5, "username": "verified", "access_hash": 42}], [], observed_at=100, now=101
    )
    assert o["status"] == "username_verified" and o["profile_url"] == "https://t.me/verified"
    assert not o["can_message"]  # A public username does not establish DM permission.
    assert normalize_owner(g, [], [], observed_at=100, now=150)["status"] == "stale"


def test_offer_is_only_a_local_descriptor_and_requires_exact_fresh_owner():
    g = {"slug": "MythMask-1", "owner_id": {"user_id": 5}, "offer_min_stars": 10}
    o = normalize_owner(g, [{"id": 5, "access_hash": 42}], [], observed_at=100, now=101)
    d = prepare_offer(g, o, currency="STARS", price=Decimal("12"), duration=21600, now=101)
    assert d["execution_enabled"] is False and d["server_eligibility"] == "unverified"
    assert d["peer"]["user_id"] == 5
    for changes in [
        {"price": Decimal("1")},
        {"price": Decimal("nan")},
        {"duration": 120},
        {"currency": "GRAM"},
    ]:
        kw = {"currency": "STARS", "price": Decimal("12"), "duration": 21600, "now": 101} | changes
        with pytest.raises(ValueError):
            prepare_offer(g, o, **kw)
    with pytest.raises(ValueError):
        prepare_offer(
            g | {"owner_id": {"user_id": 6}},
            o,
            currency="TON",
            price=Decimal("1"),
            duration=21600,
            now=101,
        )


def test_offer_draft_rejects_mismatched_input_peer():
    from decimal import Decimal

    import pytest

    from craft_hunter.owners import prepare_offer

    g = {"owner_id": {"user_id": 42}, "slug": "MythMask-1"}
    owner = {
        "status": "owner_peer_verified",
        "id": 42,
        "peer_type": "user",
        "observed_at": 100,
        "input_peer": {"kind": "user", "user_id": 43, "access_hash": 123},
    }
    with pytest.raises(ValueError):
        prepare_offer(g, owner, currency="TON", price=Decimal("1"), duration=21600, now=100)
