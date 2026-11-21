# Free public craft-intent search: experimental plan

**Goal:** discover public exact gift references or real people announcing craft
intent, before the result, instead of polling unchanged inventories repeatedly.
User request and MASTER_PLAN54 remain the spec; no paid operations/owner DMs.

**Evidence:** completed hour259RPC/236profile polls/4 supported inputs/0events,
0errors, own control summary19. It proves this cohort stayed unchanged, not that
unknown global crafts are impossible. Previous public search was hashtag-only.

Official channels.checkSearchPostsFlood is read-only. It exposes query_is_free
(no slot consumption), remaining free slots, wait and fallback Stars price.
Full text search must never pass allow_paid_stars. Potential Premium requirement
is an access limitation, not permission to buy anything or a required subscription.

1. TDD immutable bounded CheckSearchPostsFlood read; keep general full-text reject.
2. Real quota-only probe<=6RPC for<=4 short intent queries. No search/payment yet.
3. Only if useful free access exists, design one explicit free-only query path:
   fresh same-query quota evidence, shared physical30s gate, immutable query,
   first page<=20, no retries, no payment flag ever, stale/paid/malformed failclosed.
   General Reader.call full text remains rejected; no generic validator bypass.
4. Bounded real trial of free queries; first crafted is historical/claim, not proof.
   Only exact native refs, own ordinary-before, and matching direct after qualify.
5. Independent review/TDD, appropriate tests/lint, reports/private GitHub/CI.

Acceptance is measured source yield and honest limits, not automatic completion
of the still-open fresh unknown craft goal. Never repurpose post_time as craft_time.
Preserve session/main199snapshots/three topics; flipping stays paused.

## Evidence ruling

Real quota-only5RPC returned10 remaining slots but query_is_free=False for all4,
observer Premium=False. This does not prove full-text access. Do NOT implement
the optional global text dispatch path or weaken its existing ban.

Next bounded source: messages.search within a verified public source channel,
one first page<=20, recent24h, fixed craft intent query. It has no payment field.
Add immutable exact peer/filter/offset guards and shared30s scoped-query dispatch
gate; no network retries. Reuse actual-author/ProfileHunt code via optional
--intent flag, preserving default history mode. Stop at access errors without
joining. Source posts are intent/claims, never successful-craft proof.

## Implemented outcome22.11

Scoped reads/TDD/review accepted; global text stays denied. Positive controls
confirmed date-limited public chat search; source craft queries gave sparse yield.
New public gift community verified by first-party link + native peer identity.
Native per-instance craft_chance_permille replaces fixed2-type candidate rule;
Calendar/Bells crafted-model catalog control demonstrated need for generic input.
756tests passed; source/scoped/new-type adversarial review passed. Completed hour
3600.048s/259RPC/0fresh; new community600s2inputs/0fresh and30s3inputs/0fresh.
Next bounded active-source hour started, actual completion remains pending.
Acceptance/fresh unknown craft remains OPEN. Report: docs/NATIVE_INPUT_REPORT.md.
