import asyncio
import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime


class BotNotifier:
    def __init__(self, config, store):
        self.config, self.store = config, store

    def _send(self, text):
        body = urllib.parse.urlencode(
            {"chat_id": self.config.bot_chat_id, "text": text, "disable_web_page_preview": "true"}
        ).encode()
        url = "https://api.telegram.org/bot" + self.config.bot_token + "/sendMessage"
        request = urllib.request.Request(url, data=body, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                payload = json.load(response)
            if payload.get("ok") and payload.get("result", {}).get("message_id"):
                return "sent", None
            return "uncertain", "unexpected_bot_response"
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                try:
                    delay = max(1, int(json.load(exc)["parameters"]["retry_after"]))
                except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException):
                    delay = 3600
                return "pending", delay
            return ("failed" if 400 <= exc.code < 500 else "uncertain"), f"http_{exc.code}"
        except (
            urllib.error.URLError,
            OSError,
            TimeoutError,
            ValueError,
            http.client.HTTPException,
        ):
            return "uncertain", "send_not_acknowledged"

    async def __call__(self, gift, event):
        detected = datetime.fromtimestamp(event["detected_at"], UTC).isoformat()
        owner = gift.owner
        text = (
            f"Craft Hunter: {event['kind']}\nhttps://t.me/nft/{gift.slug}\n"
            f"ID: {gift.id}; collection: {gift.title}\n"
            f"Owner: {owner.get('profile_url') or owner.get('id') or owner['status']}\n"
            f"Contact: {owner.get('contact', 'unknown')}\n"
            f"Observed: {detected}\nCraft time: unknown\n"
            f"Attributes: {json.dumps(gift.attributes, ensure_ascii=False)}"
        )
        return await self.send_text(text[:4000])

    async def send_text(self, text):
        if time.time() < self.store.get_state("bot_until", 0):
            return "pending", "rate_limited"
        status, detail = await asyncio.to_thread(self._send, text)
        if status == "pending":
            self.store.set_state("bot_until", time.time() + detail + 1)
            return status, "rate_limited"
        return status, detail
