"""Targeted direct checks of previously observed positive inputs, not an ID scan."""

from telethon import errors, functions

from .models import as_dict
from .transport import FLOOD_WAIT_ERRORS, BudgetExhausted


async def probe_missing(hunt, actor, page):
    from .profile_hunt import Observation, _gift, native_craft_input

    attempted = hunt.missing_attempted
    for slug, before in hunt.entries[actor].items():
        identity = (actor, before.gift.id)
        if slug in page or not native_craft_input(before.raw) or identity in attempted:
            continue
        if hunt.missing_cycle_calls >= 2 or len(attempted) >= 8:
            hunt.counts["missing_probe_capped"] += 1
            continue
        attempted.add(identity)
        hunt.missing_cycle_calls += 1
        hunt.counts["missing_probe_attempts"] += 1
        try:
            envelope = as_dict(
                await hunt.reader.call(functions.payments.GetUniqueStarGiftRequest(slug))
            )
            raw = as_dict(envelope["gift"])
            gift = _gift(raw, envelope=envelope)
            if (gift.id, gift.gift_id, gift.slug) != (before.gift.id, before.gift.gift_id, slug):
                raise ValueError("Direct missing-input identity mismatch")
            if gift.burned or not gift.crafted:
                hunt.counts[
                    "missing_probe_burned" if gift.burned else "missing_probe_ordinary"
                ] += 1
                continue
            current = Observation(gift, raw, hunt._wall())
            # A prior failed profile candidate is not this direct observation.
            hunt.pending.pop((actor, slug), None)
            if await hunt._confirm(actor, before, current, origin="direct_disappearance_probe"):
                hunt.counts["missing_probe_confirmed"] += 1
        except (BudgetExhausted, *FLOOD_WAIT_ERRORS):
            raise
        except (
            errors.RPCError,
            OSError,
            TimeoutError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
        ) as exc:
            hunt.failure("missing_probe", exc)
