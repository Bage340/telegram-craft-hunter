"""Reproduce a compact schema snapshot; fetched full documents remain private in data/."""

import hashlib
import json
import re
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

SOURCES = {
    "unique": "https://core.telegram.org/constructor/starGiftUnique.md",
    "action": "https://core.telegram.org/constructor/messageActionStarGiftUnique.md",
    "model": "https://core.telegram.org/constructor/starGiftAttributeModel.md",
    "get_unique": "https://core.telegram.org/method/payments.getUniqueStarGift.md",
    "get_saved": "https://core.telegram.org/method/payments.getSavedStarGifts.md",
    "get_catalog": "https://core.telegram.org/method/payments.getStarGifts.md",
    "get_resale": "https://core.telegram.org/method/payments.getResaleStarGifts.md",
    "get_attributes": "https://core.telegram.org/method/payments.getStarGiftUpgradeAttributes.md",
    "get_craftable": "https://core.telegram.org/method/payments.getCraftStarGifts.md",
    "craft": "https://core.telegram.org/method/payments.craftStarGift.md",
    "craft_fail": "https://core.telegram.org/constructor/updateStarGiftCraftFail.md",
}
output = Path("data/research-snapshot")
output.mkdir(parents=True, exist_ok=True)
manifest = []
for name, url in SOURCES.items():
    try:
        with urllib.request.urlopen(url, timeout=20) as response:
            body = response.read(500_000)
        text = body.decode("utf-8")
        (output / (name + ".md")).write_text(text, encoding="utf-8")
        manifest.append(
            {
                "name": name,
                "url": url,
                "at": datetime.now(UTC).isoformat(),
                "sha256": hashlib.sha256(body).hexdigest(),
                "signature": re.findall(r"^\S+#[0-9a-f]+ .*;$", text, re.M),
                "user_only": "Only users can use this method" in text,
                "status": "fetched",
            }
        )
    except (OSError, UnicodeError) as exc:
        manifest.append({"name": name, "url": url, "status": type(exc).__name__})
(output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
print(
    json.dumps(
        {
            "fetched": sum(x["status"] == "fetched" for x in manifest),
            "sources": len(manifest),
            "manifest": str(output / "manifest.json"),
        }
    )
)
