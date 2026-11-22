"""Scoped public-update ingestion for a bounded, read-only research pilot."""

import time
from collections import Counter, deque
from datetime import datetime

from telethon import types


def difference_state(response, previous_pts):
    if type(response) not in (
        types.updates.ChannelDifferenceEmpty,
        types.updates.ChannelDifference,
    ):
        raise ValueError("Unsupported or TooLong public difference; coverage gap")
    pts, timeout = response.pts, response.timeout
    if (
        type(pts) is not int
        or not 0 < pts < 2**31
        or pts < previous_pts
        or not response.final
        and pts == previous_pts
        or timeout is not None
        and (type(timeout) is not int or not 0 <= timeout < 2**31)
    ):
        raise ValueError("Invalid or stalled public channel state")
    return pts, (1 if timeout is None else timeout) if response.final else 0


class PublicUpdateBuffer:
    """Keep only scoped native identities; public text is never persisted here."""

    def __init__(self, channel_id, observer_id, *, after_message_id, now=time.time):
        if type(after_message_id) is not int or not 0 < after_message_id < 2**31:
            raise ValueError("Positive native public message checkpoint required")
        self.channel_id, self.observer_id = channel_id, observer_id
        self.after_message_id, self.now = after_message_id, now
        self.authors, self.services = deque(), deque()
        self.seen_messages, self.seen_authors = set(), set()
        self.counts, self.message_ages = Counter(), []
        self.ages_by_route = {"raw_handler": [], "difference": []}

    def scoped(self, message):
        peer = getattr(message, "peer_id", None)
        return type(peer) is types.PeerChannel and peer.channel_id == self.channel_id

    def raw(self, update):
        if type(update) is not types.UpdateNewChannelMessage or not self.scoped(update.message):
            return
        entities = getattr(update, "_entities", {})
        self.accept(update.message, entities.values(), route="raw_handler")

    def accept(self, message, users, *, route):
        if route not in {"raw_handler", "difference"}:
            raise ValueError("Explicit native public delivery route required")
        if not self.scoped(message):
            return
        self.counts[f"scoped_{route}"] += 1
        now, date = self.now(), getattr(message, "date", None)
        if (
            type(message) not in (types.Message, types.MessageService)
            or type(message.id) is not int
            or not 0 < message.id < 2**31
            or not isinstance(date, datetime)
            or date.tzinfo is None
            or date.utcoffset() is None
        ):
            self.counts["stale_or_malformed"] += 1
            return
        if message.id <= self.after_message_id:
            self.counts["before_checkpoint"] += 1
            return
        if message.id in self.seen_messages:
            self.counts[f"duplicate_{route}"] += 1
            return
        if len(self.seen_messages) >= 2048:
            self.counts["message_cap_rejected"] += 1
            return
        self.seen_messages.add(message.id)
        self.counts["new_public_messages"] += 1
        self.counts[f"new_{route}"] += 1
        self.message_ages.append(now - date.timestamp())
        self.ages_by_route[route].append(now - date.timestamp())
        action = getattr(message, "action", None)
        if type(action) is types.MessageActionStarGiftUnique and action.craft is True:
            self.counts["native_craft_actions"] += 1
            if self.counts["services_admitted"] < 10:
                self.services.append(message)
                self.counts["services_admitted"] += 1
            else:
                self.counts["service_queue_overflow"] += 1
        actor = getattr(message, "from_id", None)
        if type(actor) is not types.PeerUser or type(actor.user_id) is not int:
            return
        uid = actor.user_id
        if uid <= 0 or uid == self.observer_id or uid in self.seen_authors:
            return
        user = next((u for u in users if type(u) is types.User and u.id == uid), None)
        if (
            user is None
            or user.bot
            or user.deleted
            or user.min
            or user.is_self
            or type(user.access_hash) is not int
            or not user.access_hash
        ):
            self.counts["unusable_author"] += 1
            return
        if len(self.seen_authors) >= 24:
            self.counts["author_cap_rejected"] += 1
            return
        self.seen_authors.add(uid)
        self.authors.append(types.InputPeerUser(uid, user.access_hash))
        self.counts["eligible_authors"] += 1
