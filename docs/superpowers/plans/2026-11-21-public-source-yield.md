# Public source yield implementation plan

> Execute inline with superpowers:executing-plans. No access to secrets by reviewers.

**Goal:** find a productive cohort of previously unknown ordinary gift holders,
then test a real ordinary→crafted transition. Fresh success remains unachieved.

**Architecture:** reuse existing Reader/ProfileHunt/protected session and separate
experiment DB. Native departure repeat completed1800.015s/92RPC/0fresh; do not
repeat it blindly. Test official channel-linked public discussion metadata and
broader real-author samples. No gift-number enumeration or external indexer feed.

**Spec:** user request, AGENTS.md, MASTER_PLAN53, TRANSITION_HUNT_REPORT.

## Constraints and acceptance

- Preserve desktop layout/session/main199 snapshots/bot/topics, no money/owner DMs.
- Public metadata only; no joins/participant enumeration/private-chat history.
- Reader2s shared dispatch, one attempt, persisted FloodWait, bounded physical RPC.
- History first50, valid source identity, actual Message.from_id authors only.
- Profile first50, raw owner match, supported ordinary count before any long watch.
- Fresh proof requires own before and matching direct after; first crafted is historical.
- Main global/fresh issue stays open on0; unknown contact/listing remains excluded.

## Steps

- [x] TDD immutable GetFullChannel read request: valid InputChannel only; reject
  empty/from-message/wrong types/zero hashes before dispatch. Source must separately
  be verified official public channel; no broad new write methods.
- [x] Probe @portals_community metadata once; use only a returned public linked
  supergroup with usable hash, otherwise stop and document unavailable.
- [x] Measure broader actual-author profile yield (<=24 authors from50 messages,
  <=95RPC/900s, <=2 selected supported profiles/600s observation). Save original
  selection pages as baseline and refuse empty long watches.
- [x] Investigate attribute counters as aggregate signals, not individual craft
  proof. Check real scope/filter behavior before assuming global craft counts.
- [x] Review results, test/lint/security preflight, update docs/issues/private GitHub,
  CI and installed runtime if production code changed.

Review focus: malformed peer aliases; queued caller mutation; source publicness;
linked private groups; profile raw owner mismatch; incomplete pages; unsupported
collections; interrupted runner; no global-recall inference from a tiny cohort.

## Ledger21.11

Metadata3RPC/nolink; wider Portals9RPC/6authors/0inputs; counter5RPC listinglike;
observedthirdcollection2RPC/52models0crafted. EN20authors454rows/6inputs, selected4;
RU20authors293rows/3inputs, selected2. Both600s/63RPC/0events/0errors.
Selected6gift IDs/4owners distinct, no overlapmain or savedrankedpilot.
Review caught hardcoded sourceprovenance and missingvaultpreflight; RED→GREEN.
Public CLI refactor extraction NameError reproduced inpositive integration thenfixed.
726wholePASS, independent82PASS; Aislop source81/scripts83/security0/newCLIdiags0.
Long extension exactint30..3600, default600/95RPC, longer300RPC, total+300s,
same30sprofile cadence. Onehourbackgroundrun actually started with4inputs; no
claim ofcompletedhour/globalcoverage/freshcraft. Privatehealth/owncontrolaggregate.

Actual RUCLI completed644.498s total/600.038swatch/63RPC/0events0errors;
EN644.502/600.047/63RPC/0events0errors. Cohortunion6gifts/4owners, nooverlapmain
or savedrankedpilot (notglobal noveltyproof). Physical completion→dispatch min
30.300EN/30.263RU, n38 intervals each. 726tests PASS dev+cleanexport.
Installed52modulehashesmatch, privateentries0/pipPASS, wheel6345fba1c800c5a4e5838b4ede2387535f97fc331a2ddba5c2c8de133287da53.
Onehour process independently running with4inputs; notcompletedhour.
