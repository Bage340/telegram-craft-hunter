# Bounded public Updates pilot

Goal: test documented non-member public update reception, then seed the existing
ordinary-to-crafted profile detector from actual new public authors. Public posts
are activity, never craft proof. No global event-stream claim.

Owner: root executes inline, one final independent review. Existing Desktop layout
and codex branch; protected session/main DB/three topics preserved. No paid calls,
joins, owner messages, trade alerts or token extraction.

- [x] Recover interrupted hour honestly from its last checkpoint. Run previously
      unstarted rolling/native trials serially; never overlap MTProto clients.
- [x] TDD guarded updates.getChannelDifference: owned InputChannel/filter, positive
      native pts, fixed10or100, no force; keep existing Reader budget/FloodWait gate.
- [x] TDD source-scoped raw/difference sink, dedup/age/author/caps, native pts and
      timeout handling. Reject private/unrelated updates before persistence.
- [x] Implement bounded CLI: bootstrap actual pts, one public non-member source,
      <=2 active profile baselines, <=24 sampled authors, >=30s profile interval,
      <=180 explicit RPC/120..600s. Renew per server timeout; global gate>=2s.
      Native service craft actions require existing direct verifier. No delivery.
- [x] Offline tests, independent security/acceptance review; run actual stream
      pilot only after existing serial trials exit. Measure socket vs difference
      paths and public-message age separately from craft latency.
- [ ] Full project checks, report/master/tasks, private GitHub PR/CI, runtime
      preservation. Keep main unknown fresh-craft issue open unless proven.

Ruling: use documented Telethon Raw events and catch_up=False for this pilot,
avoiding deliberate startup history catch-up. Telethon may still make internal
update-state/gap calls; explicit Reader counts do not include them. No private
message contents enter the pilot sink/database/logs. No internal-library hacks.
Initial design failed closed on TooLong. Live reproduced final=True/timeout30
TooLong; revised ruling: discard partial payload, explicitly mark gap, resync same
public peer from native GetHistory pts via shared Reader, respect timeout, retain
own profile baselines. Invalid/regressing pts still fail closed. Page100 bounded;
deadline_with_gaps never means complete coverage.52targeted+11adversarial checks
and825full tests PASS, independent review GO. Raw handler may include internal
Telethon gap recovery and is not socket-only proof.
Further live evidence: clock-based admission loses messages with ±6s offset.
Replaced by immutable positive native source message-ID checkpoint, unchanged at
resync; ages explicitly uncalibrated.62targeted/835full tests PASS and review GO.
Final live125.013s/16RPC/47posts/7profiles/4inputs/0fresh/0errors accepted. Previous
600s37RPC/50posts/3inputs completed but uses earlier date gate. Do not merge samples
or call these delays craft latency. Global/fresh unknown goal remains OPEN.
Inactive baseline cohorts retire after90s, allowing new event-sourced authors.
