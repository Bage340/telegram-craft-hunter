import pytest


def test_market_key_is_owner_bound_encrypted_and_cannot_silently_rotate(tmp_path):
    from craft_hunter.market_credentials import PortalsKey, load_key, save_key

    path = tmp_path / "keys" / "portals.dpapi"
    key = PortalsKey("fixture-secret-" + "x" * 25, 77, 100)
    assert key.token not in repr(key)
    save_key(path, key)
    assert key.token.encode() not in path.read_bytes()
    assert load_key(path, owner_id=77) == key
    save_key(path, key)
    with pytest.raises(ValueError):
        load_key(path, owner_id=88)
    with pytest.raises(ValueError):
        save_key(path, PortalsKey("other-" + "x" * 30, 77, 100))


@pytest.mark.parametrize("token", ["", "password with spaces", "x" * 15, "x" * 4097])
def test_invalid_market_credential_never_reaches_disk(tmp_path, token):
    from craft_hunter.market_credentials import PortalsKey, save_key

    path = tmp_path / "key"
    with pytest.raises(ValueError):
        save_key(path, PortalsKey(token, 77, 100))
    assert not path.exists()
