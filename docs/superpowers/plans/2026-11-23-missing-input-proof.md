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

- [x] Write RED cases: absent success, ordinary/burned/mismatch, no prior baseline,
      default off, per-cycle/run caps, repeat suppression, restored gap, verification
      mismatch, transient failures, FloodWait/budget/cancellation propagation.
- [x] Implement helper, provenance, optional runner wiring and preflight tests.
- [x] Run scoped/full/Ruff/pip/Aislop and independent review before live.
- [x] Actual bounded public seed/watch; classify actual probe count independently
      of enabling the feature. No manufactured removal counts as a real disappearance.
- [x] Reconcile completed prior long-watch, update reports/Issues/private PR/CI.

Evidence23.11:883tests dev/clean export, reviewer116GO. Prior long-watch accepted
6runs/367RPC/0fresh. New600.038s live:62RPC/39profile reads/4nonpositive missing,
0eligible missing probes/0fresh. Separate injected-trigger actual API control:
5RPC/2direct ordinary/0events. ENseed55.487s/28RPC/22potential inputs at2other
owners relative to4RUowners; readiness22UNKNOWN. New bounded ENwatch ongoing,
not final acceptance. Core frozen through active processes. PR17 code CI passed;
publication/Issues integration recorded separately after final docs.

Files: src/craft_hunter/profile_missing.py, profile_hunt.py;
scripts/passive_public_hunt.py; tests/test_profile_missing.py/test_passive_script.py.
Session/main199/topic DBs preserved. No paid calls, ownerDM or market evaluation.
