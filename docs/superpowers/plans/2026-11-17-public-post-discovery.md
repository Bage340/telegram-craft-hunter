# Official public-post discovery plan

**Goal:** test a new independent source of unknown gift candidates: Telegram global public hashtag posts, without joining channels, paid search or inferring craft time from a post.

**Architecture:** reuse protected session/shared Reader, Engine and strict owner policy. Add a bounded public-reference parser and persistent provenance/query gate in a separate experiment Store. Main199 snapshots stay untouched. Flipping remains paused. Public historical self-reports are separate controls, never live discoveries.

**Spec:** current craft-priority user task, docs/CRAFT_PRIORITY_REPORT.md, current AGENTS.md.

- [x] Verify official channels.searchPosts semantics, free hashtag vs Premium/paid full-text, available pinned TL types. No messages.searchGlobal/private-history substitute.
- [x] TDD Reader parameter guard: only hashtag; query/allow_paid_stars strictly None; bounded limit; disallowed variants never reach RPC. Keep financial method denylist behavior.
- [x] TDD source parser: only server-linked public broadcast channels, exact canonical NFT URLs, UTF16 hidden URL/quote offsets, safe provenance, zero owner/freshness inference, dedupe and persisted>=30s attempt gate.
- [x] Implement bounded public discovery CLI:3hashtags max,1..5cycles (default2),30s after each batch,<=10 logical reference/service inspections plus<=2 public profile samples, shared physical RPC budget80/FloodWait and one owned user session; original service listener reused; no notifications or market evaluation.
- [x] Live free-hashtag trials (initial3cycles; guarded2cycles; corrected scheduler2cycles) and8 explicit historical gift controls. Stop on payment/Premium/flood restrictions, never change auth/proxy/membership. Measure actual scope/results/unknowns and false-signal count.
- [x] Tests/Ruff/pip, scoped static quality and independent review; install tested wheel, preserve runtime data, private PR/Issues/CI updates and explicit results report. PR#10; initial push/PR CI44130151553/44130265315 success, subsequent checks tracked on the PR.

## Review focus

SearchPosts has an optional financial authorization flag despite looking read-only: reject it before dispatch, including after a queued wait. No URL lookalikes, hidden-link owner guessing, quote/final-input conflation, editable preview as immutable pre-state, or post timestamp as craft_time. Only independently observed state transitions/original authenticated craft actions can reach existing freshness evaluation.

Ruling: use free hashtag search only. Full-text search requires Premium/free slots/payment and documented manual initiation; no full-text quota is consumed by this automated experiment. Existing desktop managed-source layout overrides generic worktree duplication.

## Evidence-driven additions and review

Official stories.searchPosts added as a second global source, with active public
StoryItem, native MediaAreaStarGift, safe caption references and optional bounded
profile sampling. Missing access_hash never guessed; publisher never assumed owner.
Expired pinned stories are excluded from this fresh-candidate experiment. Public
claims/first seen remain historical; query publication date is not craft_time.

Independent review found and tests fixed: protected DB/hardlink/ACL targeting;
network retries bypassing physical search interval; service inspections outside
the cap. Dedicated DB ownership marker now precedes reuse; existing unmarked pilot
is preserved and rejected for further writes. A live round exposed start-relative
waits causing gated batches; regression test and post-batch30s pause fixed it.
The final live pair dispatched30.2537s apart. Review: PASS WITH NON-BLOCKING NOTES.
Detailed outcomes and remaining coverage limits: PUBLIC_DISCOVERY_REPORT.md.
