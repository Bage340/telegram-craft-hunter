import importlib.util
import json
from pathlib import Path

import pytest


def load_probe():
    spec = importlib.util.spec_from_file_location(
        "mrkt_ui_probe", Path(__file__).parents[1] / "scripts/probe_mrkt_ui.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_http200_shell_is_not_ui_or_market_data():
    result = load_probe().summarize_ui(200, [], "")
    assert result["status"] == "empty_ui"
    assert result["price_extraction_implemented"] is False


def test_visible_text_still_needs_verified_schema_and_never_persists_raw_secrets():
    secret = "private-user-and-token-do-not-copy"
    result = load_probe().summarize_ui(200, [], f"Example-17 100 TON {secret}")
    assert result["status"] == "visible_ui_unverified"
    assert "quotes" not in result
    assert secret not in json.dumps(result)
    assert load_probe().summarize_ui(200, [403], "100 TON")["status"] == "access_blocked"


@pytest.mark.parametrize(
    "url",
    [
        "https://user:secret@cdn.tgmrkt.io:8443/index.html",
        "https://cdn.tgmrkt.io:8443/index.html",
        "https://cdn.tgmrkt.io.evil.test/index.html",
    ],
)
def test_unexpected_launch_authority_is_rejected_without_logging_it(url):
    with pytest.raises(ValueError, match="unexpected_app_origin"):
        load_probe().validate_launch_url(url)
