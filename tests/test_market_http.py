import pytest


def test_market_transport_cannot_send_key_to_another_host():
    from craft_hunter.market_read import public_get

    for url in (
        "http://portal-market.com/partners/market/config",
        "https://evil.example/partners/market/config",
        "https://portal-market.com@evil.example/partners/market/config",
    ):
        with pytest.raises(ValueError):
            public_get(url, params={}, headers={"Authorization": "partners fixture"})


def test_read_allowlist_rejects_private_wallet_and_write_routes_even_as_get():
    from craft_hunter.market_read import validate_read_url

    for path in (
        "/partners/nfts/withdraw",
        "/partners/users/wallets/",
        "/partners/arena/state",
        "/partners/../api/partner/key",
        "/partners/nfts/fixture/list",
    ):
        with pytest.raises(ValueError):
            validate_read_url("https://portal-market.com" + path)
    assert (
        validate_read_url("https://portal-market.com/partners/market/config")
        == "/partners/market/config"
    )
