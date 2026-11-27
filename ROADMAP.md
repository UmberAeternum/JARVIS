# UMBRA — ROADMAP (the single numbering)

_This file is the one source of truth for what "done" means. Every mark maps
to shipped commits; every open phase has an exit gate. Do not renumber: new
work appends._

## Definition of done (fixed, applies to every phase)

1. Code + tests, tests written against the CONTROL first (a reach feature
   without its control-test is not done).
2. Smoke suite green (`python tests/test_smoke.py`), CI green including the
   gitleaks secret-scan.
3. Independent verification: the gate commands run on the live machine and
   their outputs quoted.
4. Docs touched: this file's phase table + the affected user docs.

## Canonical mapping (prompt numbering ↔ shipped history)

The XXVI–XXXI prompt re-ordered marks relative to the shipped history. The
shipped chain is canonical; prompt numbers map as follows:

| Prompt mark | Topic | Shipped as | Commits |
|---|---|---|---|
| XXVI living presence | wake, ambient, personality | Mark XXVIII | `d88b5ce` |
| XXVII voice + HUD | voice profile, HUD, intro | Mark XXIX | `5443556` |
| XXVIII app injection | API, overlay, scaffolds | Mark XXVI | `cd8aa49` |
| XXIX device injection | scan/install/bundle | Mark XXVII | `32064e6` |
| XXX docs + release | README, storefront | Mark XXX | `f9168c4`+`4e8aaf4` (v3.17.0) |
| XXXI GA hardening | EDITH + armor | Mark XXXI | `0c372b1` (EDITH) · `6ced59c`+`ac42345` (GA) · `d540991` (v3.19.0) |

## Phases and exit gates

| Phase | Goal | Exit gate | Status |
|---|---|---|---|
| 0. Freeze + audit | This file; independent audit of the EDITH work | Audit 9/9 PASS; mapping table committed | **DONE** |
| 1. Policy spine | Central `authorize()`, tiered grants, `jarvis access verify` | Every gated command default-denies; per-tier expiry; tamper detected | **this phase** |
| 2. JARVIS quality | Eval suite (20–30 scenarios), prompt-injection defenses on fetched content, `jarvis doctor`, multi-provider abstraction | Evals run on every model swap | open |
| 3. EDITH hardening | Pairing handshake, least-privilege tool scopes, red-team pass | "scan with no command = zero installs" + all bypass attempts fail | open |
| 4. GA | Code signing, signed updates, payment→key pipeline, license hardening, PRIVACY/REFUND | Clean-machine install, update round-trip, secret scan green | **partially done** (updates/license/legal/hygiene shipped in XXXI; signing + clean-VM install open) |
| 5. Polish | HUD, voice, branding, docs site | Demo video recorded end to end | open |

## Grant tiers (SETTLED — Phase 1 design)

One "full" switch was too coarse. Reach is granted per tier, each expiring
independently:

| Tier | Unlocks | Typical holder |
|---|---|---|
| `observe` | read-only status surfaces (API /health, access log) | dashboards |
| `assist` | API chat + tools, overlay attachment | the user's own editor/browser extensions |
| `act` | PRO tools reachable through the API (screen control etc., still tier-gated by license) | power users, explicitly requested |
| `install` | `jarvis inject install` execution | the host machine doing a deliberate deploy |

- `jarvis access grant --full` grants **all** tiers — the rare case, kept for
  compatibility.
- `jarvis access grant --tiers assist,install [--window-hours N]` grants
  exactly the named tiers, each expiring N hours out (default 24).
- The typed confirmation phrase is required for every grant, whatever the
  tier. Config can change the window length; it can never create a grant.

## Pairing design (SETTLED — Phase 3 scope)

Target-side consent for devices that already run UMBRA:

1. On the target: `jarvis pair` prints a 6-digit one-time code + fingerprint,
   valid 5 minutes, single use.
2. On the host: `jarvis inject install --pair 123456 ...` — the code is
   verified by running `jarvis pair --verify <code>` on the target through
   the same ssh/adb session; a mismatch aborts before any file is pushed.
3. First-ever install has nothing to pair with yet — it still authenticates
   through SSH keys / adb (documented nuance; pairing governs reach to
   already-instrumented devices, which is where a worm would spread).

Implemented in Phase 3. This section is the design of record.

## Working method

- Tests first: the failing control-test is written before the capability.
- Independent verification at every gate: agent summaries are claims; run
  the suite and the gate commands yourself (or via a separate auditor).

## Phases 11-20 run (spec of 2026-11-10, autonomous)

Continues from v3.29.0. Gates per phase: smoke suite, `jarvis eval compare`
(no regression), `jarvis access verify`, commit + tag `phase-N`.

| Phase | Goal | Status |
|---|---|---|
| 11. Orb HUD, avatar, boot sequence | Token-gated display-only HUD (127.0.0.1:8776): particle orb with the six state colors, status ring, live action log, devices, captions, boot line with honorific, minimal/hud/scanline themes, reduced-motion/high-contrast/keyboard a11y. Global kill switch (`jarvis stop`, HUD KILL button, agent `should_stop` probe between tool calls). 1 new smoke check, 2 new eval scenarios (hud category) | **DONE** (96/96 smoke · 33/33 eval · no regressions · ledger OK) |
| 12. Voice upgrade | Streaming STT/TTS provider abstraction (`voice_stream.py`): local-first (Vosk partials), cloud opt-in twice + endpoint SSRF gate + sensitive-text refusal for cloud TTS; live HUD captions, listening indicator, sentence-chunked speech with barge-in, wake loop with wake-word stripping, measured latency budget (fake-clock tested). `jarvis wake --stream`, `jarvis stop` halts capture. 1 new smoke check, 1 new eval scenario (voice category) | **DONE** (97/97 smoke · 34/34 eval · no regressions · ledger OK) |
| 13. Hand gestures | `gestures.py`: 21-landmark geometry classification (synthetic-stream tested), gesture→HUD-action map, fist = kill switch, `gesture_confirm()` refuses every HIGH-CONSEQUENCE class (control-tested), assist-grant + rate limit + explicit enable on the landmark feed, camera stays in the browser (coordinates only cross the API), vendored MediaPipe Hands via `jarvis gestures vendor` (no CDN at runtime), calibration + idle timeout. Gestures panel in the HUD page | **DONE** (98/98 smoke · 35/35 eval · no regressions · ledger OK) |
| 14. Browser/app control | action DSL through authorize(), MONEY stop-before-final-step | **DONE** (99/99 smoke · 40/40 eval · no regressions · ledger OK) |
| 15. Messaging/email | draft-only, per-message confirmation | open |
| 16. Website builder | original templates, clone-brand refusal, publish gate | open |
| 17. Reel/video assistant | ffmpeg non-destructive pipeline | open |
| 18. Phone companion + devices | PWA upgrade, device grants, scoped tokens | open |
| 19. Productivity core | tasks/calendar/notes/automations under HIGH-CONSEQUENCE rules | open |
| 20. Verify and release | red-team pass 2, fresh-clone CI, docs, release dry-run | open |
- Red-team pass per phase: try to bypass the new controls via config, env
  var, API, and restart. Any success is a bug fixed in the same phase.

## Phases 21-27 run (spec of 2026-11-27, user — supersedes the earlier suite sketch)

Autonomous run protocol: phases in order, no questions; verify-first battery;
gates per phase (pytest, eval compare no-regression, access verify, CI);
commit + tag phase-N; PROGRESS.md updated after every commit. HIGH-CONSEQUENCE
rules unchanged: MONEY/SEND/PUBLISH/DELETE-OVERWRITE/ACCOUNT always need a
per-action confirmation with exact target and content, even under full access
and inside automations; the kill switch halts everything including plugins and
automations.

| Phase | Goal | Status |
|---|---|---|
| 21. Repo assistant | `jarvis code explain\|review\|test\|docs\|commitmsg <path>` read-only default; changes only as patch file or working branch; applying needs confirmation showing the diff; never push/force-push/delete branches without confirmation; dependency risk check (offline local advisory file) + secret scan (findings show file/line/type, NEVER the value); CI log analysis; log/code content is DATA | **DONE** (100/100 smoke · 45/45 eval · no regressions · ledger OK) |
| 22. App and site builder | extends phase 16: `jarvis build site\|app\|api "<goal>"` — original templates (landing, login, CRUD, REST API w/ SQLite), local preview, export zip, a11y/SEO checks; DEPLOY/PUBLISH confirm-gated; brand-clone requests refused with an original alternative | **DONE** (101/101 smoke · 49/49 eval · no regressions · ledger OK) |
| 23. Knowledge base | `jarvis kb add\|list\|search\|ask\|remove\|wipe` — local RAG (txt/md/pdf/docx/html/csv), chunk+metadata, stdlib keyword/BM25 first, optional brain-gateway embeddings behind the privacy gate; answers cite file+page/section; "not found in your files" instead of guessing; remove/wipe leave zero residue | **DONE** (102/102 smoke · 54/54 eval · no regressions · ledger OK) |
| 24. Data analyst | `jarvis data load\|profile\|chart\|report` — CSV/XLSX profiling, stdlib SVG charts (optional plotting dep), HTML/MD report; originals never modified; generated analysis code runs in a restricted subprocess (temp dir, no network, limits, allowlisted imports, kill-switch halted); formula-injection/huge-cell handling | **DONE** (103/103 smoke · 59/59 eval · no regressions · ledger OK; CSV-only this phase, XLSX with connectors-era extras) |
| 25. Automations and connectors | rule builder (trigger → conditions → actions, permission summary at creation); webhooks HMAC+timestamp replay protection, loopback default, `--lan` only with warning; OAuth connectors (GitHub, Google Calendar/Gmail-drafts/Drive-read, Slack, Notion) minimum scopes, keyring/0600 tokens, never logged, revoke clears; automations can never do HIGH-CONSEQUENCE without per-action confirmation (skip + log); rate limits + per-rule run cap | **DONE** (104/104 smoke · 64/64 eval · no regressions · ledger OK; paste-token connector path ships, browser-OAuth deferred and labeled) |
| 26. Plugin SDK, public API, usage dashboard | manifest declares name/version/permissions/entry; local-only install from folder or zip with a permission prompt; no silent auto-update; plugins reach tools only through authorize() with their own limited tier; isolated plugin processes with resource limits; uninstall removes everything. Versioned loopback API + stdlib Python client, scoped expiring tokens. Usage/cost dashboard, backup/export (encrypted option) + restore | **DONE** (105/105 smoke · 67/67 eval · no regressions · ledger OK; plugin domains declared-not-live in v1, stated) |
| 27. Verify and release | red-team pass 3 (malicious docs/sheets, sandbox escape, plugin permission escape, webhook forgery/replay, token leakage, zip-slip, command injection via paths, SSRF via connectors); fresh-clone CI on Linux/Windows/macOS; docs incl. "What UMBRA does not do"; version bump, SHA256SUMS, release dry-run | **DONE** (106/106 smoke · 67/67 eval · no regressions · ledger OK · v3.30.0 · dry-run verified) |

**Mapping notes (supersede rows above):** phase 22 extends the phase-16 site
builder spec (original templates, clone refusal, publish gate); phase 25
absorbs the automation slice of 19 and adds connectors; phase 27 replaces 20
as the release gate. Phases 15 (messaging/email), 17 (reel/video), 18 (phone
companion) are NOT in this run — parked open, unchanged. The earlier 21-31
sketch from this same day is withdrawn; this table is the spec of record.

- Red-team pass per phase: try to bypass the new controls via config, env
  var, API, and restart. Any success is a bug fixed in the same phase.


## Phases 28-34 run (spec of 2026-11-28, user)

Continues after the 21-27 run; same gates and HIGH-CONSEQUENCE rules.

| Phase | Goal | Status |
|---|---|---|
| 28. Business suite (local-first) | `jarvis biz invoice\|quote\|client\|task\|report`: clients CRM, quotes/invoices with unique numbering, line items, tax fields; PDF/HTML/CSV export; task board; sending is SEND (draft + per-message confirmation); amounts/tax user-entered, no tax/legal advice; totals+rounding, numbering unique, exports formula-safe | **DONE** (107/107 smoke · 72/72 eval · no regressions · ledger OK; PDF deferred, HTML print-ready) |
| 29. Study and learning mode | `jarvis study notes\|flashcards\|quiz\|plan`: summaries/flashcards/quizzes from notes or kb docs; SM-2 spaced repetition; planner around deadlines; citations to source; "not in your material" when unsupported; forget removes progress | **DONE** (108/108 smoke · 77/77 eval · no regressions · ledger OK) |
| 30. Local model manager and offline mode | `jarvis models list\|pull\|remove\|bench\|use` (Ollama/llama.cpp, hardware detect, checksum when published); `jarvis offline on\|off`: zero outbound network, cloud/connectors/updates disabled and saying so; socket-guard tested | **DONE** (109/109 smoke · 81/81 eval · no regressions · ledger OK; real-server pull/bench unverified - MOCKED) |
| 31. Workspaces and roles | personal/project/team workspaces each with own memory/kb/automations/plugins; roles owner/editor/viewer; per-workspace hash-chained audit + grants; sharing via encrypted bundle, no cloud sync | **DONE** (110/110 smoke · 84/84 eval · no regressions · ledger OK) |
| 32. Security center | `jarvis security status\|review\|selftest`: grants, tokens, plugin permissions, connector scopes, ports, camera/mic state, log verification, fixes; selftest runs the built-in red-team regressions; rate-limited alerts | **DONE** (111/111 smoke · 87/87 eval · no regressions · ledger OK) |
| 33. Mobile and PWA upgrade | offline-capable PWA (service worker with cache versioning), push-style reminders via the local companion, quick actions, "pair this phone" flow with single-use code + expiring token, per-device revoke | **DONE** (112/112 smoke · 87/87 eval · no regressions · ledger OK; real push unverified - MOCKED) |
| 34. Signed plugin marketplace and release | local registry format: plugin zips with Ed25519-signed manifests, publisher fingerprint, hashes; revocation list at install+runtime; unsigned refused unless per-plugin opt-in; red-team pass 4; fresh-clone CI on Linux/Windows/macOS; docs incl. "What UMBRA does not do"; version bump, SHA256SUMS, release dry-run | **DONE** (113/113 smoke · 87/87 eval · no regressions · ledger OK) |
