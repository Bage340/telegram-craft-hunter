from decimal import Decimal
from uuid import UUID

from craft_hunter.flipping_sources import PortalsSource
from craft_hunter.markets import HttpResponse, PortalsAdapter

A, B = (str(UUID(int=i)) for i in (1, 2))


def test_portals_market_head_read_preserves_collection_identity_and_floor():
    def row(i, collection):
        return {
            "collection_id": collection,
            "id": str(UUID(int=i)),
            "price": "7.02",
            "floor_price": "7.00",
            "status": "listed",
        }

    def get(url, *, params, headers):
        assert url.endswith("/nfts/search")
        assert params == {
            "limit": "20",
            "offset": "0",
            "status": "listed",
            "sort_by": "listed_at desc",
        }
        return HttpResponse(200, {"results": [row(111, A), row(222, B)]})

    snapshot = PortalsSource(PortalsAdapter(get, partner_key="test")).market_head()
    assert [q.collection_id for q in snapshot.quotes] == [A, B]
    assert all(q.market_floor == Decimal("7") and q.exact_url for q in snapshot.quotes)
