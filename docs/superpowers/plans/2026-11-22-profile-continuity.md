# Persistent public-profile baselines

> Execute inline with superpowers:executing-plans; one independent review before live.

Goal: keep a discovered positive-input cohort across the complete bounded run and
resume its own observations after process restart. No fresh unknown craft claim
without actual ordinary-before and independent matching crafted-after evidence.

Architecture: reuse ProfileHunt and native public Updates runner. Optional
--continuous retains <=2 selected human profiles instead of retiring after90s;
encrypted checkpoint in the dedicated experiment SQLite state contains minimal
raw observations and peer hashes, bound to observer/source/database. --resume
requires that existing marked DB and protected checkpoint; archives each run report.
Shared Reader/FloodWait, instance locks,180RPC/120..600s,30s profiles remain.

Files: profile_hunt.py (continuity evidence/unknown restart interval);
profile_continuity.py (bounded codec and state validation);
passive_public_hunt.py (opt-in continuous/resume orchestration, clock guard);
tests for roundtrip, identity/path/source mismatch, stale checkpoint, restart gap,
fresh ordinary refresh, duplicate suppression and runner/cancellation paths.

- [x] TDD checkpoint state and restore, DPAPI ciphertext only in SQLite.
- [x] First restored crafted transition is restart-gap UNKNOWN, never fresh.
- [x] Continuous bounded watch, guarded clocks, optional resume and unique archives.
- [x] Full tests/Ruff/pip/Aislop and independent security/acceptance review.
- [x] Actual initial trial + same-DB separate-process resume. Report actual reads,
      baseline continuity, fresh count, limitations and preservation.
- [x] Update report/master/tasks/private GitHub Issues/PR/CI.

23.11 evidence:863full tests, final reviewer22scoped PASS, public seed CLI live
26RPC/51.281s, main199 and3topics preserved. Four long-watch rounds completed,
fifth interrupted; no full-hour acceptance and0fresh. New600s resume completed
600.035s watch/63RPC/0fresh. Counter-cohort excluded two prior owners, selected
two others/3inputs;58restored/120.025s watch/15RPC/0fresh. Its separate bounded
long-watch ongoing (own control31 SENT). PR16 code CI passed; final documentation
CI/integration tracked in local continuation record. Issues1/6 OPEN with evidence.
Do not mutate the active core files before verified child completion.

Rulings: no cross-process monotonic inference; restored baselines require a new
ordinary read before freshness can be accepted. Checkpoint rows inconsistent with
committed snapshots are discarded (interrupted-page safety), not reinterpreted.
All craft notifications remain disabled in research; raw data stays local. Existing
default90s-cohort behaviour unchanged. Work in canonical1_working, export2_github;
no new project/worktree, paid calls, joins, owner messages or OS-clock changes.
