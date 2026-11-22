import asyncio
import hashlib
import re
import time

from telethon import errors, functions, types

from .storage import Store

READS = (
    functions.payments.GetUniqueStarGiftRequest,
    functions.payments.GetStarGiftsRequest,
    functions.payments.GetStarGiftUpgradeAttributesRequest,
    functions.payments.GetSavedStarGiftsRequest,
    functions.payments.GetResaleStarGiftsRequest,
    functions.contacts.ResolveUsernameRequest,
    functions.users.GetUsersRequest,
    functions.users.GetFullUserRequest,
    functions.users.GetRequirementsToContactRequest,
    functions.channels.SearchPostsRequest,
    functions.stories.SearchPostsRequest,
    functions.messages.GetHistoryRequest,
    functions.channels.GetFullChannelRequest,
    functions.channels.CheckSearchPostsFloodRequest,
    functions.messages.SearchRequest,
    functions.updates.GetChannelDifferenceRequest,
)
FLOOD_WAIT_ERRORS = (errors.FloodWaitError, errors.FloodPremiumWaitError)


class BudgetExhausted(Exception):
    pass


class SearchCooldown(Exception):
    """This public search must wait; other priority reads may proceed immediately."""


SEARCH_READS = (
    functions.channels.SearchPostsRequest,
    functions.stories.SearchPostsRequest,
    functions.messages.SearchRequest,
)


def reserve_search_dispatch(store, request):
    if type(request) not in SEARCH_READS:
        return
    now = time.time()
    scoped = type(request) is functions.messages.SearchRequest
    term = request.q if scoped else request.hashtag.lstrip("#")
    digest = hashlib.sha256(term.casefold().encode()).hexdigest()
    scope = f":{request.peer.channel_id}" if scoped else ""
    key = f"public_search_dispatch:{type(request).__module__}{scope}:{digest}"
    with store.db:
        claim = store.db.execute(
            "INSERT INTO state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE "
            "SET value=excluded.value WHERE CAST(state.value AS REAL)<=?",
            (key, str(now + 30), now),
        )
    if claim.rowcount != 1:
        raise SearchCooldown("Public search dispatch is limited to once per30 seconds")


def _safe_scoped_search(request):
    peer = request.peer
    if (
        type(peer) is not types.InputPeerChannel
        or type(peer.channel_id) is not int
        or peer.channel_id <= 0
        or type(peer.access_hash) is not int
        or not peer.access_hash
        or not isinstance(request.q, str)
        or not request.q.strip()
        or len(request.q) > 80
        or type(request.limit) is not int
        or not 1 <= request.limit <= 20
        or type(request.filter) is not types.InputMessagesFilterEmpty
        or any(
            getattr(request, k) is not None
            for k in ("from_id", "saved_peer_id", "saved_reaction", "top_msg_id")
        )
        or any(
            type(getattr(request, k)) is not int or getattr(request, k) != 0
            for k in ("offset_id", "add_offset", "max_id", "min_id", "hash")
        )
        or any(
            type(getattr(request, k)) is not int or not 0 <= getattr(request, k) < 2**31
            for k in ("min_date", "max_date")
        )
        or request.max_date != 0
        and request.max_date < request.min_date
    ):
        raise ValueError("Only bounded first-page public-channel search permitted")
    return functions.messages.SearchRequest(
        types.InputPeerChannel(peer.channel_id, peer.access_hash),
        request.q,
        types.InputMessagesFilterEmpty(),
        request.min_date,
        request.max_date,
        0,
        0,
        request.limit,
        0,
        0,
        0,
    )


def safe_read_request(request):
    if type(request) not in READS:
        raise ValueError("Only explicitly allowlisted read-only methods are permitted")
    if type(request) is functions.updates.GetChannelDifferenceRequest:
        channel = request.channel
        if (
            type(channel) is not types.InputChannel
            or type(channel.channel_id) is not int
            or not 0 < channel.channel_id < 2**63
            or type(channel.access_hash) is not int
            or not -(2**63) <= channel.access_hash < 2**63
            or not channel.access_hash
            or type(request.filter) is not types.ChannelMessagesFilterEmpty
            or type(request.pts) is not int
            or not 0 < request.pts < 2**31
            or type(request.limit) is not int
            or request.limit not in (10, 100)
            or request.force is not None
        ):
            raise ValueError("Only bounded native public channel differences permitted")
        return functions.updates.GetChannelDifferenceRequest(
            types.InputChannel(channel.channel_id, channel.access_hash),
            types.ChannelMessagesFilterEmpty(),
            request.pts,
            request.limit,
        )
    if type(request) is functions.messages.SearchRequest:
        return _safe_scoped_search(request)
    if type(request) is functions.channels.CheckSearchPostsFloodRequest:
        if request.query is not None and (
            not isinstance(request.query, str)
            or not request.query.strip()
            or len(request.query) > 80
        ):
            raise ValueError("Bounded nonempty public search query required")
        return functions.channels.CheckSearchPostsFloodRequest(query=request.query)
    if type(request) is functions.channels.GetFullChannelRequest:
        channel = request.channel
        if (
            type(channel) is not types.InputChannel
            or type(channel.channel_id) is not int
            or channel.channel_id <= 0
            or type(channel.access_hash) is not int
            or not channel.access_hash
        ):
            raise ValueError("Explicit channel identity and usable hash required")
        return functions.channels.GetFullChannelRequest(
            types.InputChannel(channel.channel_id, channel.access_hash)
        )
    if type(request) is functions.messages.GetHistoryRequest:
        if (
            type(request.peer) is not types.InputPeerChannel
            or type(request.peer.channel_id) is not int
            or request.peer.channel_id <= 0
            or type(request.peer.access_hash) is not int
            or not request.peer.access_hash
            or type(request.limit) is not int
            or not 1 <= request.limit <= 50
            or request.offset_date is not None
            or any(
                type(value) is not int or value != 0
                for value in (
                    request.offset_id,
                    request.add_offset,
                    request.max_id,
                    request.min_id,
                    request.hash,
                )
            )
        ):
            raise ValueError("Only bounded first-page channel history metadata permitted")
        return functions.messages.GetHistoryRequest(
            peer=types.InputPeerChannel(request.peer.channel_id, request.peer.access_hash),
            offset_id=0,
            offset_date=None,
            add_offset=0,
            limit=request.limit,
            max_id=0,
            min_id=0,
            hash=0,
        )
    if type(request) is functions.channels.SearchPostsRequest:
        if (
            request.allow_paid_stars is not None
            or request.query is not None
            or not isinstance(request.hashtag, str)
            or not re.fullmatch(r"\w{1,64}", request.hashtag)
            or type(request.limit) is not int
            or not 1 <= request.limit <= 20
            or type(request.offset_id) is not int
            or request.offset_id < 0
            or type(request.offset_rate) is not int
            or request.offset_rate < 0
        ):
            raise ValueError("Only bounded free hashtag searches are permitted")
        # Own the outgoing object: the caller cannot add a payment flag while RPC awaits.
        return functions.channels.SearchPostsRequest(
            offset_rate=request.offset_rate,
            offset_peer=request.offset_peer,
            offset_id=request.offset_id,
            limit=request.limit,
            hashtag=request.hashtag,
            query=None,
            allow_paid_stars=None,
        )
    if type(request) is functions.stories.SearchPostsRequest:
        if (
            request.peer is not None
            or request.area is not None
            or not isinstance(request.hashtag, str)
            or not re.fullmatch(r"#?\w{1,64}", request.hashtag)
            or type(request.limit) is not int
            or not 1 <= request.limit <= 20
            or not isinstance(request.offset, str)
            or len(request.offset) > 4096
        ):
            raise ValueError("Only bounded global public story hashtag searches are permitted")
        return functions.stories.SearchPostsRequest(
            offset=request.offset,
            limit=request.limit,
            hashtag=request.hashtag,
            peer=None,
            area=None,
        )
    return request


class Reader:
    """One shared serial RPC gate; FloodWait is never bypassed by another worker."""

    def __init__(
        self,
        rpc,
        store: Store,
        *,
        interval=2.0,
        timeout=20.0,
        budget=120,
        max_attempts=3,
        clock=time.monotonic,
        sleep=asyncio.sleep,
    ):
        if type(max_attempts) is not int or not 1 <= max_attempts <= 3:
            raise ValueError("max_attempts must be an integer from1 to3")
        self.rpc, self.store = rpc, store
        self.max_attempts = max_attempts
        self.interval, self.timeout, self.budget = interval, timeout, budget
        self.clock, self.sleep = clock, sleep
        self.calls = 0
        self.lock = asyncio.Lock()
        self.next_at = clock() + max(0, store.get_state("flood_until", 0) - time.time())

    async def call(self, request):
        safe_read_request(request)
        async with self.lock:
            for attempt in range(self.max_attempts):
                if self.calls >= self.budget:
                    raise BudgetExhausted("Explicit MTProto read budget exhausted")
                await self.sleep(max(0, self.next_at - self.clock()))
                outgoing = safe_read_request(request)
                reserve_search_dispatch(self.store, outgoing)
                self.calls += 1
                started = self.clock()
                self.next_at = started + self.interval
                method = (
                    "channels.searchPosts"
                    if type(outgoing) is functions.channels.SearchPostsRequest
                    else "stories.searchPosts"
                    if type(outgoing) is functions.stories.SearchPostsRequest
                    else "messages.search"
                    if type(outgoing) is functions.messages.SearchRequest
                    else type(outgoing).__name__
                )
                try:
                    result = await asyncio.wait_for(self.rpc(outgoing), self.timeout)
                except FLOOD_WAIT_ERRORS as exc:
                    self.next_at = self.clock() + exc.seconds + 1
                    self.store.set_state("flood_until", time.time() + exc.seconds + 1)
                    self.store.record_request(
                        method, "error", self.clock() - started, type(exc).__name__
                    )
                    raise
                except asyncio.CancelledError:
                    self.store.record_request(
                        method, "interrupted", self.clock() - started, "CancelledError"
                    )
                    raise
                except (TimeoutError, ConnectionError, OSError) as exc:
                    self.store.record_request(
                        method, "error", self.clock() - started, type(exc).__name__
                    )
                    self.next_at = max(self.next_at, self.clock() + 2**attempt)
                    if type(outgoing) in SEARCH_READS or attempt + 1 == self.max_attempts:
                        raise
                except errors.RPCError as exc:
                    self.store.record_request(
                        method, "error", self.clock() - started, type(exc).__name__
                    )
                    raise
                else:
                    self.store.record_request(method, "ok", self.clock() - started)
                    return result
