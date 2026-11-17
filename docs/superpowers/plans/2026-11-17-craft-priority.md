# Craft hunting and free human owners — implementation plan

**Goal:** prioritize independent fresh-craft discovery; deny trading alerts unless current human ownership, account-specific free contact, fresh craft, listing scope and reliable profitable valuation all pass.

**Architecture:** retain the existing MTProto session, Reader gate, SQLite, forum and all flipping modules. Add a strict owner eligibility boundary shared by live probes and notifications. Research discovery independently from pricing. MRKT browser reads use rendered DOM only, no API tokens or standalone closed API calls. All periodic refresh >=30 seconds.

**Spec:** user task17.11.2026; docs/MASTER_PLAN.md and SECOND_TASK_FINAL_REPORT.md are historical baseline, latest user requirements take precedence.

**Constraints:** no money, offers, probe DMs, anti-bot bypass, private owner inference, new projects, session clones or raw secret logging. Preserve199 snapshots. Active flipping development paused; existing modules unchanged except shared safety boundaries if required.

## Tasks and evidence

- [x] Research fresh discovery: new primary sources, accessible update audiences, bounded novel experiment; classify historical/transition/service/independent evidence. Public researchers do not use the session.
- [x] TDD owner policy: exact eight statuses, bot/deleted/min/community/wallet/hidden/unknown/stale/paid>=1/Premium; bind evidence to current observer and current gift owner. Recheck immediately before alert.
- [x] Integrate strict gate before valuation and at forum delivery. Require existing T1/T2/T3 reliable economic decision plus freshness and scoped listing evidence; missing evidence denies. Regression tests prove zero sends for every excluded status and stale/mismatched evidence.
- [x] Test ordinary MRKT public beta and own official WebView using a single owned session and ordinary browser. No token extraction/storage; no direct private API calls. Build MRKTReadOnlyBrowser for verified visible UI only, SQLite attempt/cache >=30s, safe unavailable/error states, no invented depth/history/units.
- [x] Real bounded probes: existing paid owner and additional explicit public references, different peer types; report people count separate gifts count, no DM. Bounded event observation and source experiment, no mass ID scan. Measure browser/cache latency and absence of trading sends.
- [x] Full tests/Ruff/pip, targeted quality gate and independent final review; preserve session/data, install tested wheel, update reports/MASTER_PLAN/Issues and export source only. Final server CI/merge evidence is tracked in PR#9 and Actions.

## Review focus

Cached free conditions after price/owner/account change must fail closed; username is never identity by itself. Public channel forward or first_seen cannot prove global fresh craft. DOM asking prices cannot become executable bid or sold history. UI errors/403/auth/challenge stop normally. Diagnostic messages never carry a trade signal.

## Ledger

Ruling: use the existing desktop canonical source and managed export branch rather than duplicating the protected runtime in a worktree; project AGENTS.md explicitly defines this layout. User delegated routine implementation choices and already authorized necessary Telegram commands and private GitHub maintenance.

Ruling: MRKT UI returned200/empty DOM with all native launch parameters; no quote adapter can be accepted. Publish a diagnostic only, use Portals cache. No invented bridge/auth token workaround.

Verified:109RPC/600s/0errors,10historical/0fresh;5gifts/0FREE owners; Portals cache0.562ms;574 tests. Native-dispatch expiry and transient-server retry defects fixed RED→GREEN and independently reviewed. Deployment/privateGitHub/CI remain final publication gate.

Installed smoke:45 package modules match canonical source, installed real owner probe5RPC rejected PAID_MESSAGES, bot heartbeat listening. Runtime wheel4eee129fdf870b7b1613aa276f19a9c1ea529a0ce22eb454f7b50c1da998fb23. Private publication/CI: https://github.com/Bage340/telegram-craft-hunter/pull/9 .
