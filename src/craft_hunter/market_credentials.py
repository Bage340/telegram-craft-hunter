"""Owner-bound DPAPI market keys, separate from Telegram sessions and logs."""

import hmac
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .vault import load_vault, save_vault


@dataclass(frozen=True)
class PortalsKey:
    token: str = field(repr=False)
    owner_id: int
    created_at: float
    read_only_confirmed: bool = False

    def __post_init__(self):
        if not isinstance(self.token, str) or not re.fullmatch(r"[!-~]{16,4096}", self.token):
            raise ValueError("Invalid market key format")
        if type(self.owner_id) is not int or self.owner_id <= 0:
            raise ValueError("Verified owner required")
        if type(self.created_at) not in {int, float} or not math.isfinite(self.created_at):
            raise ValueError("Invalid credential timestamp")
        if type(self.read_only_confirmed) is not bool:
            raise ValueError("Invalid credential access evidence")


def load_key(path, *, owner_id):
    payload = load_vault(path)
    if payload.get("kind") != "craft-hunter-portals-v1":
        raise ValueError("Wrong market vault type")
    key = PortalsKey(**payload["credential"])
    if type(owner_id) is not int or owner_id != key.owner_id:
        raise ValueError("Market credential owner mismatch")
    return key


def save_key(path, key):
    path = Path(path)
    if path.exists():
        previous = load_key(path, owner_id=key.owner_id)
        if not hmac.compare_digest(previous.token, key.token):
            raise ValueError("Market key rotation needs explicit reconciliation")
        return
    save_vault(path, {"kind": "craft-hunter-portals-v1", "credential": asdict(key)})
