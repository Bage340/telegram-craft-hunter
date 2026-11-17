# Desktop and private repository plan

Goal: preserve the existing project and live state, provide three understandable desktop folders and a private GitHub development history with tasks.

Architecture: `1_working` owns source and development tools; `2_github` is an allowlisted, inspected source export and Git checkout; `3_run` owns the installed application and the only runtime data directory. A compatibility junction preserves old absolute configuration paths. Runtime is installed from a local wheel, not an independently edited source copy.

Constraints: no financial operations; no secret/runtime exports; no other bot changes; keep protected sessions and SQLite state. GitHub creation/push/issues authorized by the user's current request. No new tunnels.

- [x] Finish pending binding implementation and green baseline; record remaining stage v1.3 acceptance honestly.
- [x] Implement tested source export, sensitive-file checks and deterministic manifest; add Russian README, task templates and CI.
- [x] Verify no running project processes; move the existing project on the same volume, preserve old path through junction; move data once into runtime and verify hashes/SQLite.
- [x] Build/install local wheel into isolated runtime environment; provide start, status and bounded experiment launchers.
- [x] Authenticate GitHub CLI, create a private repository only, commit inspected source, push and verify privacy/head; create Russian tasks linked to actual unfinished acceptance.
- [x] Full pytest/Ruff/pip checks, scoped Aislop and independent review. Smoke-test runtime and bot delivery, document exact paths and limitations.

Decision: preserve the old absolute path as a junction, rather than rewriting every private profile or duplicating sessions. Existing development virtualenv remains usable through this path. The clean source export never copies data, local profiles, logs or attachments.

17.11: source review Important manifest finding reproduced and fixed with malicious .git/drive-relative/ADS and relative-target regressions. Runtime native PowerShell status/start/stop/restart and installed market/monitor checks succeeded. GitHub device authorization and workflow scope confirmed; private repository, push, six Issues and milestone verified. First CI44024893249 passed. Research acceptance remains separate from repository delivery.
