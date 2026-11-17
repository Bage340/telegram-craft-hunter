"""Durable paper-alert bridge; never performs financial operations."""

import asyncio
import json
import time
from collections import Counter


async def dispatch_pending(store, router, *, clock=time.time, limit=20):
    counts = Counter()
    for entry in store.pending(limit=limit):
        claimed = store.claim(entry.outbox_id, now=clock())
        if claimed is None:
            counts["skipped"] += 1
            continue
        payload = json.loads(claimed.payload)
        candidate, result = payload["candidate"], payload["result"]
        text = (
            "PAPER — расчётная возможность, без покупки или оффера.\n"
            f"Подарок: {str(candidate['gift_id'])[:128]}\n"
            f"Маршрут: {str(candidate['ask']['market'])[:32]} → "
            f"{str(candidate['bid']['market'])[:32]}\n"
            f"Тир: {result['tier']}; net: {result['net_profit']} {result['currency']}; "
            f"ROI: {result['roi']}\n"
            "Цены и исполнимость требуют повторной проверки перед любым действием."
        )
        try:
            delivery = await router.send("flipping", text, "paper:" + entry.outbox_id)
            status = (
                delivery.status
                if delivery.status in {"sent", "failed", "uncertain"}
                else "uncertain"
            )
        except asyncio.CancelledError:
            store.settle(entry.outbox_id, "uncertain", detail="dispatch_cancelled")
            raise
        except Exception:
            status = "uncertain"  # An external send may have succeeded before disconnection.
        store.settle(entry.outbox_id, status)
        counts[status] += 1
    return dict(counts)
