import math
import re
from dataclasses import dataclass, field

from .models import validate_slug


def number(env, key, default, minimum):
    value = float(env.get(key, default))
    if not math.isfinite(value) or value < minimum:
        raise ValueError(f"Invalid {key}")
    return value


@dataclass
class Config:
    api_id: int = 0
    api_hash: str = field(default="", repr=False)
    session: str = "data/hunter"
    database: str = "data/hunter.sqlite3"
    interval: float = 2.0
    poll_interval: float = 30.0
    timeout: float = 20.0
    budget: int = 120
    ranges: list = field(default_factory=list)
    slugs: list = field(default_factory=list)
    peers: list = field(default_factory=list)
    peer_interval: float = 120.0
    catalog_interval: float = 300.0
    attribute_interval: float = 30.0
    notify: bool = False
    bot_token: str = field(default="", repr=False)
    bot_chat_id: str = field(default="", repr=False)
    vault: str = ""
    bot_vault: str = ""
    control_database: str = ""

    @classmethod
    def from_env(cls, env):
        vault = env.get("TG_VAULT", "")
        if vault:
            from .vault import ProtectedSession

            protected = ProtectedSession.from_vault(vault)
            env = dict(env) | {
                "TG_API_ID": str(protected.api_id),
                "TG_API_HASH": protected.api_hash,
            }
        ranges = []
        for value in filter(None, env.get("SCAN_RANGES", "").split(",")):
            prefix, low, high = value.strip().split(":")
            low, high = int(low), int(high)
            validate_slug(f"{prefix}-{low}")
            validate_slug(f"{prefix}-{high}")
            if high < low or high - low > 100_000:
                raise ValueError("Invalid or excessive SCAN_RANGES span")
            ranges.append((prefix, low, high))
        slugs = [
            validate_slug(x.strip()) for x in env.get("WATCH_SLUGS", "").split(",") if x.strip()
        ]
        peers = [
            x.strip().removeprefix("@") for x in env.get("WATCH_PEERS", "").split(",") if x.strip()
        ]
        if any(not re.fullmatch(r"[A-Za-z0-9_]{1,64}", p) for p in peers):
            raise ValueError("WATCH_PEERS accepts only usernames or me")
        enabled = env.get("NOTIFY_ENABLED", "false").lower()
        if enabled not in {"true", "false"}:
            raise ValueError("NOTIFY_ENABLED must be true/false")
        token, chat = env.get("BOT_TOKEN", ""), env.get("BOT_CHAT_ID", "")
        if enabled == "true" and not env.get("BOT_VAULT"):
            raise ValueError("Notifications require the pinned dedicated BOT_VAULT")
        budget = int(env.get("MAX_REQUESTS", "120"))
        if not 1 <= budget <= 1_000_000:
            raise ValueError("MAX_REQUESTS out of bounds")
        api_id = int(env.get("TG_API_ID") or "0")
        api_hash = env.get("TG_API_HASH", "")
        if api_id < 0 or (api_hash and not re.fullmatch(r"[a-fA-F0-9]{32}", api_hash)):
            raise ValueError("Invalid Telegram API credentials format")
        return cls(
            api_id=api_id,
            api_hash=api_hash,
            session=env.get("TG_SESSION", "data/hunter"),
            database=env.get("HUNTER_DB", "data/hunter.sqlite3"),
            interval=number(env, "REQUEST_INTERVAL", 2, 0.1),
            poll_interval=number(env, "POLL_INTERVAL_SECONDS", 30, 30),
            timeout=number(env, "REQUEST_TIMEOUT", 20, 1),
            budget=budget,
            ranges=ranges,
            slugs=list(dict.fromkeys(slugs)),
            peers=peers,
            peer_interval=number(env, "PEER_INTERVAL", 120, 30),
            catalog_interval=number(env, "CATALOG_INTERVAL", 300, 30),
            attribute_interval=number(env, "ATTRIBUTE_INTERVAL", 30, 30),
            notify=enabled == "true",
            bot_token=token,
            bot_chat_id=chat,
            vault=vault,
            bot_vault=env.get("BOT_VAULT", ""),
            control_database=env.get("CONTROL_DATABASE", ""),
        )

    def require_credentials(self):
        if not self.api_id or not self.api_hash:
            raise ValueError("Fill TG_API_ID and TG_API_HASH locally in .env; see README")
