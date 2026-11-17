import hashlib
import itertools
import json
import math

from .storage import Store


class Scanner:
    """Round-robin sampling, deliberately revisiting old numbers after wraparound."""

    def __init__(self, store: Store, ranges: list, slugs: list):
        self.store, self.ranges, self.slugs = store, ranges, slugs

    def next_slug(self):
        sources = len(self.ranges) + bool(self.slugs)
        if not sources:
            return None
        turn = self.store.get_state("scan_turn", 0)
        index = turn % sources
        self.store.set_state("scan_turn", turn + 1)
        if self.slugs and index == 0:
            cursor = self.store.get_state("watch_cursor", 0)
            self.store.set_state("watch_cursor", cursor + 1)
            return self.slugs[cursor % len(self.slugs)]
        prefix, low, high = self.ranges[index - bool(self.slugs)]
        key = f"range:{prefix}:{low}:{high}"
        number = self.store.get_state(key, low)
        self.store.set_state(key, low if number >= high else number + 1)
        return f"{prefix}-{number}"


class PollScanner:
    """Durable unique full sweeps with a minimum period, separate from the RPC gate."""

    def __init__(self, store, ranges, slugs, *, interval=30):
        if not math.isfinite(interval) or interval < 30:
            raise ValueError("Poll cycle period must be at least 30 seconds")
        self.store, self.interval = store, interval
        self.watch = list(dict.fromkeys(slugs))
        merged = []
        for prefix, low, high in sorted(ranges):
            if merged and merged[-1][0] == prefix and low <= merged[-1][2] + 1:
                merged[-1] = (prefix, merged[-1][1], max(high, merged[-1][2]))
            else:
                merged.append((prefix, low, high))
        self.ranges = merged
        signature = hashlib.sha256(json.dumps([merged, self.watch]).encode()).hexdigest()
        self.state = store.get_state("poll_cycle", {})
        if self.state.get("signature") != signature:
            self.state = {
                "signature": signature,
                "cursor": 0,
                "started_at": None,
                "complete": False,
            }
        self.iterator = itertools.islice(self._slugs(), self.state["cursor"], None)
        self.pending_slug = None

    def _slugs(self):
        yield from self.watch
        seen = set(self.watch)
        for prefix, low, high in self.ranges:
            for number in range(low, high + 1):
                slug = f"{prefix}-{number}"
                if slug not in seen:
                    yield slug

    def next_slug(self, now):
        state = self.state
        if state["started_at"] is None:
            state["started_at"] = now
        if state["complete"]:
            if now < state["started_at"] + self.interval:
                return None
            state.update(cursor=0, started_at=now, complete=False)
            self.iterator = iter(self._slugs())
        while True:
            slug = self.pending_slug or next(self.iterator, None)
            if slug is None:
                break
            previous = self.store.last(slug)
            if previous and now - previous["observed_at"] < self.interval:
                self.pending_slug = slug
                return None
            self.pending_slug = None
            state["cursor"] += 1
            self.store.set_state("poll_cycle", state)
            return slug
        state["complete"] = True
        self.store.set_state("poll_cycle", state)
        return None
