# Completion of stage v1.3 — implementation plan

> For agentic workers: execute tasks in the existing checkout; independent pipeline work may be delegated. Preserve the protected session and user database.

Goal: close all implementable items of CODEX_NEXT_TASK_2026-11-16, and document evidence-based external limits instead of declaring unavailable live data successful.
Architecture: keep official Telegram/user session, dedicated bot DPAPI and SQLite; add protected market credentials and a read-only paper pipeline. Real market metadata/trades inform valuation; missing data blocks opportunities rather than supplying fake premiums.
Tech stack: existing Python 3.13/asyncio/Telethon/SQLite/pytest.
Spec: ../../MASTER_PLAN.md sections42–48; original attached CODEX_NEXT_TASK_2026-11-16.md.

Constraints: no purchases, transfers, offers, bets, deposits or paid plans. No new public tunnel without explicit approval. Secrets remain on HOME-PC, never printed or captured in Codex/browser snapshots. Own official mini-app login is authorized; no other session/mini-app tokens. Gift polling >=30s; account gate2s; market cache >=30s; external rate limits persisted.
Review focus: API key is NOT read-only (all plans allow writes), credential redaction, schema variation/bids lacking an NFT, source timestamps/fees/route uncertainty, legitimate scope vs fake global discovery.

- [x] Access: verify official Portals partner API guide/deep link, inspect official frontend for legitimate own-account key provisioning; no key rotation or paid subscription by assumption. If phone required, prepare encrypted/local intake and precise steps before asking.
- [x] Credentials/transport: DPAPI store, official GET allowlist, no redirects, size/time bounds, auth/schema/rate-limit classification, pinned local key; test secret handling and restart.
- [x] Pipeline: consume Quote/FeeSchedule/TransferRoute + real matching trade evidence; paper_profit → valuation → durable opportunity/outbox. Missing bid/fees/identity remains rejected/review. Three independent adapters explicit.
- [x] Valuation: construct only source-backed trait data; offline visual palette precompute and lookup with evidence, bounded official-data sample. Do not infer monetary premiums from number/rarity or text names.
- [x] Owner/discovery: bounded complementary current controls when available, no endless ID scan; distinguish channel vs human/host/wallet; preserve original source-state and original experiment counts.
- [x] Live: lawful authenticated GET where available; one same-market paper series and three-topic diagnostics, owner-only settings and restart. Offline/blocked sources reported separately from live quotes.
- [x] Validate: full pytest/Ruff/pip check, Aislop, security/secret review, DB checks, update report/status matrix and phone instructions. No global recall/craft latency without ground truth.

Verified 17.11: Portals access obtained locally without phone key transfer. Live 20/20/20 market series, bounded identity/owner controls and 100 visual entries completed. These are implementation/available-experiment tasks, not proof of global discovery, profitable execution or complete external acceptance. Current open criteria: docs/TASKS.md.
