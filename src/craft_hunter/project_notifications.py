"""Active monitor notifications use only the dedicated encrypted bot identity."""

import time
from pathlib import Path

from .dedicated_bot import DedicatedBotTransport
from .forum import CraftEligibility, ForumRouter
from .storage import Store


class ProjectNotifier:
    def __init__(self, config):
        self.config = config

    async def __call__(self, gift, event):
        if not self.config.bot_vault:
            return "failed", "dedicated_bot_vault_required"
        if event["kind"] not in {"confirmed_service_event", "confirmed_transition"}:
            return "failed", "historical_signal_filtered"
        if not 0 <= time.time() - event["detected_at"] <= 120:
            return "stale", "observation_expired"
        status = {
            "public_id_username": "username_verified",
            "public_id_no_username": "owner_peer_verified",
            "public_id_entity_unavailable": "owner_peer_verified",
        }.get(gift.owner["status"], gift.owner["status"])
        evidence = CraftEligibility(
            gift.crafted and not gift.burned,
            True,
            status,
            getattr(gift, "listing_status", "unknown"),
        )
        if not evidence.eligible:
            return "failed", "craft_owner_or_unlisted_evidence_missing"
        # Local import avoids a bootstrap -> main -> runtime import cycle.
        from .bot_setup import load_identity

        identity = load_identity(self.config.bot_vault)
        text = (
            f"Craft Hunter: {event['kind']}\nhttps://t.me/nft/{gift.slug}\n"
            f"Владелец: {gift.owner.get('profile_url') or status}\n"
            "Время крафта неизвестно; возможность личного сообщения не проверена."
        )
        with Store(Path(self.config.bot_vault).parent / "bot.sqlite3") as db:
            transport = DedicatedBotTransport(identity, db)
            bot_id = await transport.verify_identity()
            if identity.approved_chat_id is None:
                return "failed", "forum_not_connected"
            router = ForumRouter(
                db,
                transport,
                approved_chat_id=identity.approved_chat_id,
                owner_user_id=identity.owner_id,
                bot_user_id=bot_id,
            )
            result = await router.send("craft", text, event["event_key"], craft=evidence)
            return result.status, result.error
