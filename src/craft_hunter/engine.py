import hashlib
import json

from .models import Gift
from .storage import Store


class Engine:
    def __init__(self, store: Store):
        self.store = store

    def observe(
        self,
        gift: Gift,
        source: str,
        at: float,
        *,
        action_key: str | None = None,
        detected_at: float | None = None,
        service_time: float | None = None,
    ) -> dict | None:
        previous = self.store.last(gift.slug)
        old = json.loads(previous["payload"]) if previous else None
        kind = None
        if gift.crafted and not gift.burned:
            if action_key:
                recent = service_time is not None and -5 <= at - service_time <= 120
                kind = "confirmed_service_event" if recent else "historical_service_event"
            elif old is None or old["id"] != gift.id or old["gift_id"] != gift.gift_id:
                kind = "historical_crafted"
            elif not old["crafted"] and not old["burned"]:
                kind = "confirmed_transition"
            elif old["crafted"] and old["fingerprint"] != gift.fingerprint:
                kind = "crafted_attribute_change"
        link = None
        if action_key:
            if self.store.linked(action_key):
                kind = None
            elif old and old["crafted"] and old["fingerprint"] == gift.fingerprint:
                transition = self.store.unlinked_transition(gift)
                if transition:
                    link = (action_key, transition)
                    kind = None
        event = None
        if kind:
            identity = f"{gift.id}:{kind}:{gift.fingerprint}"
            if kind == "confirmed_transition":
                identity += f":{previous['observed_at']}"
            key = (
                "service:" + action_key
                if action_key
                else hashlib.sha256(identity.encode()).hexdigest()
            )
            if not self.store.has_event(key):
                confirmed = kind in {"confirmed_service_event", "confirmed_transition"}
                event = {
                    "event_key": key,
                    "slug": gift.slug,
                    "kind": kind,
                    "source": source,
                    "detected_at": detected_at if detected_at is not None else at,
                    "verified_at": at,
                    "owner_resolved_at": at,
                    "craft_time": None,
                    "service_time": service_time,
                    "window_start": previous["observed_at"]
                    if kind == "confirmed_transition"
                    else None,
                    "window_end": at if kind == "confirmed_transition" else None,
                    "payload": json.dumps(gift.to_dict(), ensure_ascii=False),
                    "delivery": "pending" if confirmed else "disabled",
                }
                if action_key:
                    link = (action_key, key)
        self.store.save_observation(gift, at, event, link)
        return event
