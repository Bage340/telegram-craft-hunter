import asyncio
from types import SimpleNamespace

from telethon import functions

from craft_hunter.discovery_probe import discover, model_ids, select_inputs
from craft_hunter.storage import Store


def raw(number, *, crafted=False, burned=False, model=9):
    return {
        "_": "StarGiftUnique",
        "id": number + 100,
        "gift_id": 7,
        "title": "Example",
        "slug": f"Example-{number}",
        "num": number,
        "crafted": crafted,
        "burned": burned,
        "attributes": [
            {
                "_": "StarGiftAttributeModel",
                "name": "M",
                "crafted": crafted,
                "document": {"id": model},
                "rarity": {},
            }
        ],
    }


def test_model_ids_are_craft_only_actual_documents_not_names():
    attrs = [
        raw(1, crafted=True)["attributes"][0],
        raw(2)["attributes"][0],
        {"_": "StarGiftAttributeModel", "crafted": True, "document": {"id": True}},
        {"_": "StarGiftAttributeBackdrop", "crafted": True, "document": {"id": 88}},
    ]
    assert model_ids(attrs) == [9]


def test_input_cohort_is_bounded_normal_same_collection_not_burned_or_first_seen_fresh():
    rows = [
        raw(1),
        raw(2, crafted=True),
        raw(3, burned=True),
        raw(4) | {"gift_id": 8},
        raw(5),
        raw(1),
    ]
    assert [g["slug"] for g in select_inputs(rows, gift_id=7, limit=2)] == [
        "Example-1",
        "Example-5",
    ]


def test_server_filtered_discovery_never_calls_numeric_slug_guess_or_promotes_fresh(tmp_path):
    class Reader:
        def __init__(self):
            self.calls = []

        async def call(self, request):
            self.calls.append(request)
            if isinstance(request, functions.payments.GetStarGiftUpgradeAttributesRequest):
                return SimpleNamespace(attributes=[raw(1, crafted=True)["attributes"][0]])
            assert isinstance(request, functions.payments.GetResaleStarGiftsRequest)
            assert request.gift_id == 7
            if request.for_craft:
                return SimpleNamespace(gifts=[raw(2)])
            assert request.attributes[0].document_id == 9
            return SimpleNamespace(gifts=[raw(1, crafted=True)])

    with Store(tmp_path / "db") as store:
        reader = Reader()
        result = asyncio.run(discover(reader, store, 7, limit=2, max_models=1, now=100))
        assert result["input_slugs"] == ["Example-2"]
        assert result["crafted_slugs"] == ["Example-1"]
        assert len(reader.calls) == 3
        assert store.events()[0]["kind"] == "historical_crafted"
        assert store.events()[0]["delivery"] == "disabled"
        assert store.get_state("discovery:model_ids:7") == [9]


def test_filtered_response_mismatch_is_not_silently_accepted(tmp_path):
    class Reader:
        async def call(self, request):
            if isinstance(request, functions.payments.GetStarGiftUpgradeAttributesRequest):
                return SimpleNamespace(attributes=[raw(1, crafted=True)["attributes"][0]])
            return SimpleNamespace(gifts=[raw(1, crafted=True, model=999)])

    with Store(tmp_path / "db") as store:
        result = asyncio.run(discover(Reader(), store, 7, limit=2, max_models=1, now=100))
        assert result["crafted_slugs"] == []
        assert result["rejected_rows"] >= 1
        assert store.events() == []
