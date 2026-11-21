# Rolling public activity implementation plan

**Goal:** test whether fresh public activity supplies more unknown native craft
inputs per RPC than watching one unchanging profile for an hour.
**Spec:** current user craft-hunting priorities; MASTER_PLAN55; NATIVE_INPUT_REPORT.
**Architecture:** new experimental script reuses public_profile_hunt _source,
_select, _watch and unchanged ProfileHunt. Filter only new public messages no older
than120s, then ordinary native-positive/raw-owner-matched first pages. Watch each
selected cohort90s; refresh at least60s after source completion. No known ID sweep.
Existing active-hour source/engine files stay unchanged until its completion.
**Constraints:** one protected session/client/event loop, new experiment DB,main
only shared gates, <=24authors/trial,<=2active profiles,150explicitRPC,120..900s total,
one read attempt,>=2s dispatch,>=30s profile interval; no trade alerts/contact
claims/joins/owner messages/financial calls. Historic first crafted remains historic.
**Review focus:** private/wrong peer or stale/replayed/future messages must not seed;
new author baseline cannot borrow another owner's ordinary state; total caps before
API/path effects, no overlapping user clients; failures categorized without secrets.

- [x] TDD fresh public message filter with actual TL message/user objects.
- [x] Implement bounded rolling script, using existing detector/read-only transport.
- [x] TDD runner failclosed/preflight/source refresh/total author cap/baseline reuse
      and false fresh rejection; independent offline security/acceptance review.
- [x] Full pytest/Ruff/pip/Aislop; preserve running experiment hashes/main199/topics.
- [ ] Complete current hour before new MTProto run. Execute bounded rolling trial;
      if waiting for current worker, serial launcher must verify final summary,
      deadline and unchanged source hashes, never bypass instance locks.
- [ ] Publish report/master/tasks/private GitHub/CI after actual evidence. Main
      fresh unknown craft goal remains OPEN unless a real verified transition occurs.

Ruling: user already authorizes independent implementation/experiments and has
opted out of routine questions. Preserve canonical1_working/managed2_github layout
instead of another worktree; changes isolated on codex/rolling-public-activity.

Review rulings: unhandled TimeoutError is timed_out, not normal deadline; next
native step remains blocked. Launch attempt failure is launch_uncertain and never
not_started; no kill/retry. Both fixed and accepted by independent static review;
17activity tests plus mocked PS pre/post-launch RED-to-GREEN scenarios passed.
773full tests passed in dev/clean export. Runtime52modules/main199/3topics preserved.
Actual live new trials remain queued; documented passive public Updates without
join is the next event-source pilot, not a claimed global craft-success stream.
