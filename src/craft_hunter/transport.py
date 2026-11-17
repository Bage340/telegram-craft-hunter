import asyncio
import time

from telethon import errors, functions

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
)
FLOOD_WAIT_ERRORS = (errors.FloodWaitError, errors.FloodPremiumWaitError)


class BudgetExhausted(Exception):
    pass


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
        clock=time.monotonic,
        sleep=asyncio.sleep,
    ):
        self.rpc, self.store = rpc, store
        self.interval, self.timeout, self.budget = interval, timeout, budget
        self.clock, self.sleep = clock, sleep
        self.calls = 0
        self.lock = asyncio.Lock()
        self.next_at = clock() + max(0, store.get_state("flood_until", 0) - time.time())

    async def call(self, request):
        if type(request) not in READS:
            raise ValueError("Only explicitly allowlisted read-only methods are permitted")
        async with self.lock:
            for attempt in range(3):
                if self.calls >= self.budget:
                    raise BudgetExhausted("Explicit MTProto read budget exhausted")
                await self.sleep(max(0, self.next_at - self.clock()))
                self.calls += 1
                started = self.clock()
                self.next_at = started + self.interval
                method = type(request).__name__
                try:
                    result = await asyncio.wait_for(self.rpc(request), self.timeout)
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
                    if attempt == 2:
                        raise
                except errors.RPCError as exc:
                    self.store.record_request(
                        method, "error", self.clock() - started, type(exc).__name__
                    )
                    raise
                else:
                    self.store.record_request(method, "ok", self.clock() - started)
                    return result
