# Missing positive-input verification

Execute inline with superpowers:executing-plans and TDD; final independent review.

Goal: detect an observed ordinary gift becoming crafted even when it disappears
from its owner's first public profile page. Existing polling/Updates stay bounded.
This is a targeted extension, not global discovery or proof of an unlisted gift.

Architecture: optional --probe-missing requires --continuous. ProfileHunt invokes
a small profile_missing helper before removing absent baselines. Only native
positive ordinary inputs are eligible; <=2 probes/cycle and <=8 distinct probes/run,
one attempt per actor/native ID. Same Reader budget/gates/clock guard. No new API.
GetUnique first classifies absence: ordinary/burned/mismatch/error remain noncraft.
Only same native ID/base ID/exact slug, crafted/unburned after proceeds through
the existing independent second read. Proof names its direct origin; owner match
and contactability remain separate. Research delivery remains disabled.

Known limits: page movements/hiding/transfers do not identify why a gift vanished.
No restored baseline is fresh until a new ordinary read. Cap exhaustion/failed
second read may miss a transition; no unbounded retry or slug guessing. The default
mode must make exactly the previous requests. No code edits during active trials.

- [ ] Write RED cases: absent success, ordinary/burned/mismatch, no prior baseline,
      default off, per-cycle/run caps, repeat suppression, restored gap, verification
      mismatch, transient failures, FloodWait/budget/cancellation propagation.
- [ ] Implement helper, provenance, optional runner wiring and preflight tests.
- [ ] Run scoped/full/Ruff/pip/Aislop and independent review before live.
- [ ] Actual bounded public seed/watch; classify actual probe count independently
      of enabling the feature. No manufactured removal counts as a real disappearance.
- [ ] Reconcile completed prior long-watch, update reports/Issues/private PR/CI.

Files: src/craft_hunter/profile_missing.py, profile_hunt.py;
scripts/passive_public_hunt.py; tests/test_profile_missing.py/test_passive_script.py.
Session/main199/topic DBs preserved. No paid calls, ownerDM or market evaluation.
