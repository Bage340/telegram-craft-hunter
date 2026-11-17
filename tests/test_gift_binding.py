from types import SimpleNamespace

import pytest
from telethon import types

from craft_hunter.gift_binding import official_binding


def test_official_binding_cannot_accept_wrong_slug_or_missing_traits():
    gift = SimpleNamespace(slug="Gift-1", attributes=[])
    with pytest.raises(ValueError):
        official_binding(gift, "Gift-2", observed_at=100)
    with pytest.raises(ValueError):
        official_binding(gift, "Gift-1", observed_at=100)


def test_official_binding_preserves_ids_without_owner_data():
    model = types.StarGiftAttributeModel("Model", SimpleNamespace(id=123), 5)
    backdrop = types.StarGiftAttributeBackdrop("Black", 7, 0, 0, 0, 0, 5)
    gift = SimpleNamespace(
        slug="Gift-1",
        id=9,
        gift_id=8,
        num=1,
        crafted=True,
        burned=False,
        attributes=[model, backdrop],
    )
    result = official_binding(gift, "Gift-1", observed_at=100)
    assert result["model_id"] == "123" and result["id"] == "9"
    assert result["crafted"] is True and "owner" not in result
