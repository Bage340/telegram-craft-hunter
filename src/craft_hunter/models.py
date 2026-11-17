import hashlib
import json
import re
from dataclasses import asdict, dataclass

SLUG = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,100}-[1-9][0-9]{0,11}\Z")


def validate_slug(value: str) -> str:
    if not SLUG.fullmatch(value):
        raise ValueError("Expected a collectible slug, e.g. DeskCalendar-123")
    return value


def as_dict(obj):
    return obj.to_dict() if hasattr(obj, "to_dict") else obj


def peer_identity(peer: dict | None) -> tuple[str | None, int | None]:
    for field, kind in (("user_id", "user"), ("channel_id", "channel"), ("chat_id", "chat")):
        if peer and field in peer:
            return kind, peer[field]
    return None, None


def entity_username(entity: dict) -> tuple[str | None, str]:
    """Use only server-linked active names; TL optional vectors may be None."""
    candidates = [entity.get("username")]
    aliases = entity.get("usernames")
    if isinstance(aliases, list):
        candidates.extend(
            x.get("username") for x in aliases if isinstance(x, dict) and x.get("active") is True
        )
    for name in candidates:
        if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_]{1,32}", name):
            return name, "present"
    if any(candidates):
        return None, "invalid"
    if aliases is not None and not isinstance(aliases, list):
        return None, "unknown"
    return None, "absent" if "username" in entity or "usernames" in entity else "unknown"


def resolve_owner(gift: dict, users: list, chats: list) -> dict:
    kind, owner_id = peer_identity(gift.get("owner_id"))
    if gift.get("owner_address"):
        return {
            "status": "blockchain_wallet",
            "address": gift["owner_address"],
            "host": gift.get("host_id"),
            "contact": "unknown",
        }
    if owner_id is None:
        name = gift.get("owner_name")
        return {
            "status": "display_name_only" if name else "hidden",
            "display_name": name,
            "contact": "unknown",
        }
    owner = {"id": owner_id, "peer_type": kind, "contact": "unknown"}
    entity = next(
        (x for x in (users if kind == "user" else chats) if x.get("id") == owner_id), None
    )
    if entity is None or entity.get("min") or entity.get("_") in {"UserEmpty", "ChatEmpty"}:
        return owner | {"status": "public_id_entity_unavailable"}
    username, username_status = entity_username(entity)
    owner["username_status"] = username_status
    owner["status"] = "public_id_username" if username else "public_id_no_username"
    if username and re.fullmatch(r"[A-Za-z0-9_]+", username):
        owner.update(username=username, profile_url=f"https://t.me/{username}")
    else:
        owner["profile_uri"] = f"tg://user?id={owner_id}" if kind == "user" else None
    if entity.get("deleted") or entity.get("_", "").endswith("Forbidden"):
        owner["contact"] = "unavailable"
    elif entity.get("contact_require_premium"):
        owner["contact"] = "premium_requirement_hint"
    elif kind != "user":
        owner["contact"] = "channel_not_personal_dm"
    return owner


@dataclass(frozen=True)
class Gift:
    id: str
    gift_id: str
    title: str
    slug: str
    num: int
    crafted: bool
    burned: bool
    attributes: list[dict]
    owner: dict
    contact_evidence: dict | None = None
    listing_status: str = "unknown"
    listing_evidence: dict | None = None
    valuation_evidence: dict | None = None

    @property
    def fingerprint(self) -> str:
        data = json.dumps(self.attributes, sort_keys=True, ensure_ascii=False).encode()
        return hashlib.sha256(data).hexdigest()[:24]

    def to_dict(self) -> dict:
        # Typed market inputs remain transient; persisted results are not reusable approvals.
        data = asdict(self)
        data.pop("valuation_evidence", None)
        return data | {
            "fingerprint": self.fingerprint,
            "url": f"https://t.me/nft/{self.slug}",
        }


def inspect_gift(envelope) -> Gift:
    envelope = as_dict(envelope)
    gift = envelope["gift"]
    if gift.get("_", "StarGiftUnique") != "StarGiftUnique":
        raise ValueError("Expected StarGiftUnique")
    attributes = []
    for attr in gift.get("attributes", []):
        kind = attr.get("_", "")
        if kind not in {
            "StarGiftAttributeModel",
            "StarGiftAttributePattern",
            "StarGiftAttributeBackdrop",
        }:
            continue
        item = {
            "type": kind,
            "name": attr.get("name"),
            "id": attr.get("backdrop_id", attr.get("document", {}).get("id")),
        }
        rarity = attr.get("rarity", {})
        item["rarity"] = rarity.get("_", "").removeprefix("StarGiftAttributeRarity") or None
        item["rarity_permille"] = rarity.get("permille", attr.get("rarity_permille"))
        attributes.append(item)
    return Gift(
        str(gift["id"]),
        str(gift["gift_id"]),
        gift["title"],
        validate_slug(gift["slug"]),
        gift["num"],
        bool(gift.get("crafted")),
        bool(gift.get("burned")),
        attributes,
        resolve_owner(gift, envelope.get("users", []), envelope.get("chats", [])),
    )
