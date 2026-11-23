# Craft Hunter: project rules

- Current user priority v1.5 (23.11): PAPER flipping across Portals, Tonnel and MRKT.
- Craft hunting is paused. Preserve its modules, protected session and runtime data.
- Never label historical crafted or first_seen as a fresh unknown craft. MRKT browser
  access is DOM-only; no auth-token extraction or standalone closed-API calls.

- Continue the existing project; preserve the protected session and runtime state.
- Desktop layout: edit `1_working`; `2_github` is a clean managed source export;
  `3_run` holds the installed wheel and the only physical data directory.
- Old Documents path and `1_working/data` are compatibility junctions. Do not
  recursively delete, replace or independently copy these junction targets.
- Use `scripts/publish_source.ps1` before committing in `2_github`.
- Only `Bage340/telegram-craft-hunter`, confirmed private, is the intended origin.
  Use `codex/` branches for subsequent feature work. No force-push/reset/clean.
- Secrets, .env, sessions, vaults, databases, raw owner responses and logs stay local.
- Tests: pytest, Ruff check/format, pip check; real API checks bounded and read-only.
- Dedicated bot: @Craft_Hunter_bot only. Never import another project's bot token.
- v1.5 permits only read-only market requests and local PAPER records. Financial writes are disabled.
- Any future financial operations require separate explicit permission. Replay/current state
  does not prove a new craft, contactable owner, executable profit or global recall.
- Read docs/TASKS.md and the latest STAGE_13_COMPLETION.md before continuing.
