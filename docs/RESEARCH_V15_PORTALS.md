# Portals v1.5 research — 2026-11-23

Scope: official documentation and bounded GET-only diagnostics. Financial writes: **0**. No new login, Telegram user client, key rotation, paid plan, token extraction, or authorization bypass. Source files were not modified by this research. Historical craft priorities in AGENTS.md are superseded by the current user task: CRAFT PAUSED / FLIPPING PAPER.

## Current evidence

Sanitized local evidence: `data/secure-discovery/v15-portals-20261123/probes.json` (protected data junction; do not publish raw owner data). The initial series at 11:01:49 UTC used the existing DPAPI `load_key` helper and existing `BrowserGet` (ordinary temporary Chrome, scripts disabled, explicit GET allowlist). There was no direct HTTP attempt or transport fallback.

| Attempt | Result | Evidence |
|---|---:|---|
| `/partners/market/config` | 200 | `commission="0.02"`; response has `commission,cooldown,deposit_wallet,rub_course,usd_course,user_cashback`. `cooldown` is an integer in runtime, despite the documented string. |
| `/partners/nfts/search`, collection `6d216503-7294-4204-aece-ac11534640a4`, listed/price asc/offset0/limit20 | 429 | Stopped immediately; no retries. |

Both responses had `x-ratelimit-limit="1"`, `x-ratelimit-remaining="0"`, `x-ratelimit-reset="1"`. `Retry-After` was absent. Documentation defines reset as **relative seconds until reset**, not an absolute epoch. No gifts, sales or bids were obtained in this initial series. Prior 17 November ask20/bid20/purchase20 results are historical evidence only.

A pacing error was identified: spacing wrapper starts by 1.15s is insufficient when the first wrapper includes cold browser startup. The first call lasted 1.7554s, then the second call began immediately after its completion. A continuation must wait at least 1.2s after every completed call; a robust shared gate must account for actual dispatch/bootstrap. No existing quote cache was changed by these raw schema probes. An expired cooldown does not authorize resuming a stopped series; the orchestrator controls any separate continuation.

## Authorized separate continuation — current runtime evidence

The orchestrator authorized a fresh bounded continuation after cooldown. Eight GETs ran serially with a 1.5s wait **after** every response completion, from 11:04:33 to 11:04:46 UTC. No403/429 occurred. Evidence: `continuation.json` and aggregate `summary.json` in the local directory above. Including the initial stopped series: **10 authenticated GETs total,8 HTTP200,1 HTTP429,1 HTTP422; financial writes0**.

| Probe | HTTP | Result |
|---|---:|---|
| Asks offset0,limit20 | 200 | 20 listed Myth Mask; runtime total_count0 |
| Asks offset20,limit20 | 200 | 20 more, no overlapping UUIDs; runtime total_count0 |
| Collection bids limit20 | 200 | `{offers,total_count}`;20 bids returned; total_count285 |
| Purchases period seven_days | 200 |20 `purchase` records |
| Purchases period fourteen_days | 200 |20 `purchase` records |
| Purchases period one_month | 200 |20 `purchase` records |
| Purchases one_month offset700 | 200 |empty `actions` |
| Filter action_types=purchase | 422 |Not accepted; runtime input alias is `buy`, output event type is `purchase` |

The40 distinct asks have prices9.27–9.39 GRAM, actual photo_url40/40, own gifts0/40 and unlock timestamps40/40. This is a bounded two-page sample, **not a complete market scan**. `total_count=0` is demonstrably inconsistent with results: do not stop pagination on that value alone; use empty/short page, deduplication and explicit budget/coverage. No exact link/url/deeplink field appeared.

Sanitized example: Portals NFT/listing UUID `01a2076a-ad9f-7556-abe9-a9d4901df94d`, `tg_id=MythMask-172264`, number172264, `price="9.27"`, `status="listed"`, `is_owned=false`, `listed_at=2026-11-23T10:53:17.987278Z`, `unlocks_at=2026-11-23T07:37:30Z`; model Uni Dream, symbol Firebird, backdrop Khaki Green. Actual image field: `https://nft.fragment.com/gift/mythmask-172264.large.jpg`; actual animation field ends `.lottie.json`. The image was not downloaded/decoded in this series. Runtime attributes use `type,value,rarity_per_mille`; do not silently reinterpret rarity units.

The highest returned bid is444 GRAM, remaining depth1, pending/no expiry, scoped specifically to **Enderman AND Black**; it does not apply to Uni Dream/Khaki Green. Historical bid created/updated dates may be old even when its pending status is freshly observed. The API gives no guarantee that bid acceptance will still succeed after buying.

History rows have `amount,bundle,created_at,nft,offer_id,type`; **no independent event ID**. The NFT UUID identifies the gift, not a unique sale. History NFT objects have number/name/traits/photo but no tg_id in this sample. Across the three overlapping20-row windows there are21 distinct conservative fingerprints `(created_at,amount,nft.id,type)`, spanning `2026-11-23T10:52:33.445514Z` through `2026-11-23T11:04:23.488631Z`. All returned types are purchase. This does **not** establish full7/14/30-day retention: only page0 and offset700 were sampled; intermediate pagination and filter-specific coverage remain untested. Both source changes between requests and limited retention can explain differences; no stronger explanation is established. No window mean/count is approved as full-period statistics. `bundle` values were not retained by the sanitizer; validate nonbundle/per-item semantics before treating every amount as a comparable per-gift sale.

The existing parser successfully parsed20 asks and20 bids from these sanitized runtime rows. Scope matching remains a separate eligibility check, and no executable profit or trading alert was established. BalanceGET remains docs-only pending the reviewed exact allowlist extension. Exact-listing URL remains unverified. Network ownership can now be handed back to the orchestrator; do not launch overlapping account reads.

## Official contracts checked today

- [Partners API](https://docs.portals.tg/developers/api/): account-wide free tier 1 request/s across all methods; the key supports reads and writes, so our transport must enforce the read-only boundary. Keys stay server side. Decimal strings represent money. Other users' IDs are omitted; own IDs can be present.
- [OpenAPI source](https://docs.portals.tg/api/partners.en.json): useful for schema review, not a substitute for runtime evidence.
- [Search](https://docs.portals.tg/developers/api/get-nfts-search): GET `/partners/nfts/search`; `collection_id`, `ids`, `tg_ids`, `is_owned`, status, model/backdrop/symbol-name filters, sorting, limit and offset. Envelope `results,total_count`. NFT UUID is the Portals identity; `tg_id` may be a Telegram slug **or** an owned-gift ID. `name,external_collection_number,attributes,photo_url,price,status,listed_at,unlocks_at,is_owned` support normalized listings. Exact price is a decimal GRAM string; floor price is separate collection evidence. `photo_url` denotes the actual returned gift image, not a generated substitute.
- [Completed activity](https://docs.portals.tg/developers/api/get-market-actions): GET `/partners/market/actions/`; limit1..20, offset0..700, periods `seven_days,fourteen_days,one_month`; filters include collection, gift number, attributes and price. Output `actions`; count only `type="purchase"`, using `created_at` UTC and `amount` GRAM. No total count is documented. Returned NFT state can be current state, not necessarily historical state at sale. Runtime filter alias `buy` was established in historical project evidence; current filter acceptance has not yet been reprobed. Window parameters are not a retention/coverage guarantee. Cap coverage at the observed oldest sale/page boundary and treat full pages at offset700 as truncated. A period named one_month is not proof of exact trailing30-day UTC semantics; compute windows independently.
- [Collection bids](https://docs.portals.tg/developers/api/get-collection-offers-collection-id-all): GET `/partners/collection-offers/{collection_id}/all`, limit20/default up to100; scope broad/trait. Documented grouped offers envelope differs from historically observed `{offers,total_count}`; support proven envelopes explicitly. Pending, expiry, amount, max/current NFT counts and name-based scope determine eligibility and remaining depth. Own sender IDs must be excluded without retaining them in public evidence.
- [Wallet](https://docs.portals.tg/developers/api/get-users-wallets): officially documented GET `/partners/users/wallets/`; `balance,frozen_funds` decimal GRAM. Current local allowlist does not permit this path, so no wallet probe occurred. Add that exact GET path only if implementing balance reads; do not generalize `/users/*` or expose balances in logs/reports.
- [Listing purchase](https://docs.portals.tg/developers/api/post-nfts): future contract is POST `/partners/nfts` with `nft_details:[{id,price}]`, price must equal expected/current price. Per-item partial success, invalid NFT reasons and changed prices require explicit handling. No documented idempotency key was found. A timeout therefore requires inventory/balance/action reconciliation, never automatic retry. No POST was performed.
- [Accept collection offer](https://docs.portals.tg/developers/api/post-collection-offers-offer-id-accept): future POST with expected `amount` and `nft_ids`, response204. This is the matched-bid route; no invocation occurred.
- [Relist](https://docs.portals.tg/developers/api/post-nfts-nft-id-list): future POST `/partners/nfts/{nft_id}/list` with GRAM price, response204. Relisting creates an ask, not completed proceeds. No invocation occurred.

## Route-specific economics

Current [official fee table](https://docs.portals.tg/marketplace/fees): listing buyer pays listing price; seller pays base2%; some collections are exempt. Placing/changing an offer costs0.01 GRAM (collection offers per item, nonrefundable). Gift withdrawal is0.35 GRAM. Internal sending and incoming gift deposit are free from Portals. Depositing/withdrawing GRAM entails TON-network cost, with no exact per-route amount established here. Fiat adds markup/payment fees and a transfer/sale lock, so exclude from immediate internal flips.

[Gift custody/transfer](https://docs.portals.tg/getting-started/gifts) and [funding](https://docs.portals.tg/getting-started/deposits-and-withdrawals) explicitly separate internal off-chain trading from external network operations. Consequently, internal buy→matched-bid or buy→relist must **not** automatically add gift-withdraw0.35, funding cashout or offer-creation0.01: they apply only if that route performs the corresponding action. Charge seller fee once on exit. A future purchase uses the internal [GRAM balance](https://docs.portals.tg/getting-started/your-balance), not a direct TON-wallet transfer for each NFT. Preserve GRAM without an assumed TON/Stars FX.

Historical `docs/STAGE_13_COMPLETION.md` recorded `withdrawal_fee=0.3`. The current authenticated config no longer includes this field and current fee docs state0.35. Preserve the historical claim as history, use0.35 for documented gift-withdraw scenarios, and keep missing current runtime/exemption evidence visible. The current config confirms the base seller rate but does not identify exempt collections. Collection-specific exact net remains uncertain. No precision step, executable FX, deposit fee, or on-chain transfer amount was established; do not invent these.

## Exact links and image limits

[Official identity list](https://docs.portals.tg/security/official-links) confirms `@portals`, `app.portals.tg`, `portals.tg` and `docs.portals.tg`. The inspected docs/API schema do not provide a documented exact-listing link field or template. A guessed `startapp=...` or `/nft/...` URL is not verified evidence. Preserve an optional `exact_url` plus verification source/status; emit degraded mode until official link generation/visible UI establishes the template for a returned UUID. A Telegram NFT slug URL proves gift identity, not the Portals listing destination.

No current `photo_url` value was obtained in the stopped initial series. Preserve the actual API field once accessible and validate HTTPS host/content/size before sending or caching; do not replace with a collection/model approximation. Search-by-ids is the documented detail/preflight mechanism, but the current browser transport's query allowlist does not yet include `ids`, `tg_ids`, `is_owned`, or the documented attribute-name filters.

## Repository architecture and recommendations

- `src/craft_hunter/markets.py`: sync injected `HttpGet`, immutable `Quote/FeeSchedule/MarketSnapshot`, `PortalsAdapter`, SQLite `MarketCache`, fail-closed paper economics. Reuse these instead of another credential/network stack.
- `market_read.py`: exact path allowlist and GET-only urllib transport; known directHTTP403 history. `browser_market.py`: existing ordinary Chrome GET transport with strict route/query/header policy and1MiB body cap. Add only documented read paths/params needed by features.
- `market_credentials.py`: owner-bound DPAPI helper, hidden token repr, guarded rotation. Do not change credentials.
- `market_binding.py`: scope matching is OR within trait values, AND across categories; separate Telegram binding verifies identity. Do not confuse market UUID with Telegram slug.
- `paper_live.py`: one20-item diagnostic pass and optional Telegram verification; not a full paginator, historical statistics engine or reliable alert feed. No new Telegram user-client flow is needed for this task.
- Tests cover envelopes, buy→purchase distinction, invalid schemas, stale cache, fees, scopes and transport restrictions. `pyproject.toml`: Python>=3.12, Telethon1.45.0, python-dotenv1.2.4, optional Playwright1.62.0; pytest9.2.0/Ruff0.17.5.

Extend normalized evidence with listing/native UUID, optional Telegram slug, photo and exact URL, collection/number/three canonical trait names and provenance, is_owned, timestamps and age, immutable sale event key and sale price, coverage/truncation status, per-route fee timestamp/payer/exemption status. History docs do not promise an event ID: if absent, preserve a conservative composite fingerprint and its limitation rather than claiming true global deduplication. Keep raw owner fields local or discard them.

Use one account-wide serialized persistent rate gate for every Portals method/alias and page; `portals` and `portals_public` currently have different cache gate keys. Parse relative reset correctly. Cache pagination state; mark drift/duplicates because offset scans are not atomic. HTTP200 with empty results differs from unavailable/429. Retain `source_at` separately from `observed_at`; never invent listing time from retrieval time. A source listing can be old while the observed quote is freshly revalidated.

An async interface can wrap the existing sync transport in a dedicated worker thread with one owner/context; ordinary `asyncio.to_thread` calls may use different threads, whereas synchronous Playwright context is thread-affine. Do not share one BrowserGet across arbitrary worker threads. The async contract should expose explicit capabilities, page cursor/offset, source/evidence and blocked/error status. No new runtime dependency is required solely for this wrapper.

Next bounded continuation, only after orchestrator authorization and proper gate: asks offset0/20, detail via documented ids (after allowlist update), bids, purchase history7/14/30 + deepest permitted offset, optional exact walletGET, actual photo fetch and official exact-link verification. Stop all account probes on403/429, preserve sanitized counts and coverage, zero financial writes.
