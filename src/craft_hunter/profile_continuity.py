"""Protected continuity checkpoints for a bounded public-profile experiment."""

import base64
import binascii
import json
import math
import time
from pathlib import Path

from telethon import types

from .profile_hunt import Observation, ProfileHunt, _gift, _owned
from .vault import dpapi

KEY = "profile_continuity_v1"
MAX_BYTES = 1_048_576


class ClockChanged(RuntimeError):
    pass


class ClockGuard:
    def __init__(self, *, wall=time.time, mono=time.monotonic):
        self.wall, self.mono = wall, mono
        self.origin_wall, self.origin_mono = wall(), mono()

    def check(self):
        elapsed_wall = self.wall() - self.origin_wall
        elapsed_mono = self.mono() - self.origin_mono
        if (
            elapsed_mono < 0
            or not math.isfinite(elapsed_wall + elapsed_mono)
            or abs(elapsed_wall - elapsed_mono) > 1
        ):
            raise ClockChanged("Local clock changed; fresh interval not accepted")

    async def call(self, reader, request):
        self.check()
        result = await reader.call(request)
        self.check()
        return result


def _database(store):
    return str(Path(store.db.execute("pragma database_list").fetchone()[2]).resolve())


def _consistent(store, observation):
    row = store.last(observation.gift.slug)
    return (
        row is not None
        and row["observed_at"] == observation.at
        and json.loads(row["payload"]) == observation.gift.to_dict()
    )


def pack(hunt, *, observer):
    peers = []
    for peer in hunt.peers:
        peers.append(
            {
                "user_id": peer.user_id,
                "access_hash": peer.access_hash,
                "observations": [
                    o.evidence()
                    for o in hunt.entries[peer.user_id].values()
                    if _consistent(hunt.store, o)
                ],
            }
        )
    return {
        "version": 1,
        "observer": observer,
        "database": _database(hunt.store),
        "source_channel": hunt.source_channel,
        "saved_at": time.time(),
        "peers": peers,
    }


def unpack(payload, store, reader, *, observer, source_channel):
    if (
        not isinstance(payload, dict)
        or type(payload.get("version")) is not int
        or payload["version"] != 1
        or type(payload.get("observer")) is not int
        or payload["observer"] != observer
        or payload.get("database") != _database(store)
        or payload.get("source_channel") != source_channel
        or type(payload.get("saved_at")) not in (int, float)
        or not math.isfinite(payload["saved_at"])
        or payload["saved_at"] <= 0
        or not isinstance(payload.get("peers"), list)
        or not 1 <= len(payload["peers"]) <= 2
    ):
        raise ValueError("Checkpoint identity or schema mismatch")
    peers, entries, identities = [], {}, set()
    stats = {"restored_observations": 0, "discarded_observations": 0}
    for row in payload["peers"]:
        if (
            not isinstance(row, dict)
            or type(row.get("user_id")) is not int
            or not 0 < row["user_id"] < 2**63
            or row["user_id"] in entries
            or type(row.get("access_hash")) is not int
            or not -(2**63) <= row["access_hash"] < 2**63
            or not row["access_hash"]
            or not isinstance(row.get("observations"), list)
            or len(row["observations"]) > 50
        ):
            raise ValueError("Invalid checkpoint peer")
        actor = row["user_id"]
        peers.append(types.InputPeerUser(actor, row["access_hash"]))
        entries[actor] = {}
        for item in row["observations"]:
            if not isinstance(item, dict) or not isinstance(item.get("raw"), dict):
                raise ValueError("Invalid checkpoint observation")
            raw, at = item["raw"], item.get("observed_at")
            gift = _gift(raw)
            if (
                not _owned(raw, actor)
                or gift.id in identities
                or type(at) not in (int, float)
                or not math.isfinite(at)
                or at <= 0
            ):
                raise ValueError("Invalid checkpoint baseline identity")
            identities.add(gift.id)
            observation = Observation(gift, raw, at, continuity_verified=False)
            if at > payload["saved_at"] + 1 or not _consistent(store, observation):
                stats["discarded_observations"] += 1
                continue
            entries[actor][gift.slug] = observation
            stats["restored_observations"] += 1
    hunt = ProfileHunt(store, reader, peers, source_channel=source_channel)
    hunt.entries = entries
    hunt.initialized = {actor for actor, page in entries.items() if page}
    return hunt, stats


def save(store, hunt, *, observer):
    plaintext = json.dumps(pack(hunt, observer=observer), ensure_ascii=False).encode()
    if len(plaintext) > MAX_BYTES:
        raise ValueError("Checkpoint size cap exhausted")
    encrypted = base64.b64encode(dpapi(plaintext)).decode("ascii")
    store.set_state(KEY, encrypted)


def load(store, reader, *, observer, source_channel):
    encrypted = store.get_state(KEY)
    if not isinstance(encrypted, str) or len(encrypted) > MAX_BYTES * 2:
        raise ValueError("Protected checkpoint unavailable")
    try:
        plaintext = dpapi(base64.b64decode(encrypted, validate=True), decrypt=True)
        if len(plaintext) > MAX_BYTES:
            raise ValueError("Checkpoint size cap exhausted")
        payload = json.loads(plaintext)
    except (binascii.Error, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid protected checkpoint") from exc
    return unpack(payload, store, reader, observer=observer, source_channel=source_channel)
