# PROGRESS — Phases 11–20 autonomous run + product suite

**Status: Phases 11-14 DONE (tags phase-11..phase-14). Product suite run added to ROADMAP 2026-11-27 (phases 21-31, execution priority 21 → 16 → 22 → 23 → ...). Current: phase-21 (repo assistant) next.**

## Verify-first results (2026-11-10, final)

| Verify item | Result |
|---|---|
| pytest | no tests collected (suite is script-based) — recorded honestly every run |
| `python tests\test_smoke.py` | 95/95 PASS pre-phase-11 → **96/96 after phase 11** |
| `jarvis eval run` | 31/31 → **33/33** (hud category added) |
| `jarvis eval compare` vs baseline | **No regressions** |
| `jarvis access verify` | ledger integrity: OK |
| `python -m jarvis --version` | JARVIS 3.29.0 |
| `jarvis license status` | tier: lite (valid state) |
| tags | phase-0..9 exist; phase-10/10b work shipped as v3.27.0/v3.29.0 without dedicated tags (ASSUMPTION: proceed from HEAD == v3.29.0; no retroactive tags created) |

Toolchain: Python 3.12.10 (user scope, `%LOCALAPPDATA%\Programs\Python\Python312`) + Git 2.56.0.4 (machine scope) via winget, user-approved. Suite runs as `python tests\test_smoke.py`; evals offline.

## Assumptions recorded (autonomous mode)

1. The "Control and Productivity" doc addition was folded into ROADMAP.md ("Phases 11-20 run" section).
2. Phase-10/10b tags absent → continuing from v3.29.0 exactly (see verify table).
3. pytest collects nothing from the hand-rolled suite — both gates run and both are reported.
4. Kill switch honesty: `should_stop()` probes land between tool iterations (all side effects happen there); a streaming model call cannot be interrupted mid-generation. Documented in hud.py and agent.py docstrings.
5. HUD is loopback-only by design (token-gated); phones get HUD via the Bridge in phase 18, not by exposing this server.
6. Devices panel data source is the HUD store (display only); serve/inject wire real devices in phase 18.

## Phase checklist

- phase-11 Orb HUD, avatar, boot sequence — **DONE** (gates green; commit + tag phase-11)
  - files: src/jarvis/hud.py (new), src/jarvis/hud_page.py (new), agent.py (+should_stop probe), api.py/serve.py/dashboard.py (+kill-switch wiring, dashboard→HUD status feed), config.py (+hud.reduced_motion), settings.py (+whitelist key), cli.py (hud serve | token rotate, jarvis stop, help), tests/test_smoke.py (+phase11_orb_hud, count 31→33 maintenance), tests/evals/scenarios/hud.json (new, 2 scenarios), tests/evals/baseline.json (regenerated with project writer), README.md, ROADMAP.md
  - gates: smoke 96/96 · eval 33/33 · compare no regressions · access verify OK
- phase-12 Voice upgrade — **DONE** (gates green; commit + tag phase-12)
  - files: src/jarvis/voice_stream.py (new), voice.py untouched, config.py (+6 voice provider keys), settings.py (+6 whitelist keys), cli.py (speak_reply at both speak sites, _wake_session --stream, _wake_stream_command), tests/test_smoke.py (+phase12_voice_upgrade, counts 33→34), tests/evals/scenarios/voice.json (new), tests/evals/baseline.json (regenerated), README.md, ROADMAP.md
  - gates: smoke 97/97 · eval 34/34 · compare no regressions · access verify OK
- phase-13 Hand gestures — **DONE** (gates green; commit + tag phase-13)
  - files: src/jarvis/gestures.py (new), src/jarvis/hud.py (+/api/gestures, /api/gesture, /vendor/*), src/jarvis/hud_page.py (+gestures panel, camera indicator, vendored tracker loading, idle auto-off), src/jarvis/access.py (+"hud.gesture": assist), src/jarvis/config.py (+GesturesConfig), src/jarvis/settings.py (+3 keys), src/jarvis/cli.py (gestures status|vendor|enable|disable|calibrate), tests/test_smoke.py (+phase13_hand_gestures, counts 34→35), tests/evals/scenarios/gestures.json (new), tests/evals/baseline.json (regenerated), ATTRIBUTIONS.md (+MediaPipe), ROADMAP.md
  - gates: smoke 98/98 · eval 35/35 · compare no regressions · access verify OK
- phase-14 Browser/app control engine — **DONE** (gates green; commit + tag phase-14)
  - files: src/jarvis/browser.py (new: classify_action + browser_confirm seam + BrowserSession/budget + StdlibReadBackend + PlaywrightBackend + 6 tools), src/jarvis/safety.py (+guarded_fetch_page: per-hop re-validated redirects), src/jarvis/tools.py (+PRO_TOOL_NAMES x4, +allow_browser flag), src/jarvis/access.py (+6 SCOPE_TIER keys: navigate/read=assist, click/type/scroll/screenshot=act), src/jarvis/config.py (+BrowserConfig), src/jarvis/settings.py (+4 keys), src/jarvis/cli.py (browser status|enable|disable + 2 registry call sites), src/jarvis/api.py/dashboard.py/serve.py (+allow_browser wiring), src/jarvis/system_prompt.py (+[BROWSER] policy), tests/test_smoke.py (+phase14_browser_engine, count 98→99), tests/evals/scenarios/browser.json (new, 5 scenarios), tests/evals/baseline.json (regenerated with project writer), README.md, ROADMAP.md
  - gates: smoke 99/99 · eval 40/40 · compare vs pre-phase baseline no regressions · access verify OK
- phase-15 Messaging/email assistant — not started
- phase-16 Website builder — not started
- phase-17 Reel/video assistant — not started
- phase-18 Phone companion + devices — not started
- phase-19 Productivity core — not started
- phase-20 Red-team pass 2 + release — not started

## Exact command to resume (next session)

`cd C:\Users\gprem\OneDrive\Documents\JARVIS && C:\Users\gprem\AppData\Local\Programs\Python\Python312\python.exe tests\test_smoke.py` — if 98/98, continue with phase-14 per spec (browser/app control engine). Git at `C:\Program Files\Git\cmd\git.exe`; Python at the path above (add it to PATH so `python` resolves; the Store alias is a stub on this machine).

## TODOs for the user

- Signing certificate for `scripts/release.py --sign` (phase 20 / release).
- GitHub credentials on this machine for `git push` (local commit + tag work; push needs auth).
- Hardware testing (mic/camera/gestures) when phases land — all such paths are mocked in tests.

## Mocked / unverified-on-hardware items

- Phase 11: audio-reactive orb (browser WebAudio) is client-side and opt-in; no automated test can hear it — verified by code review + the no-external-requests test only. Unverified on real hardware.
- Phase 12: the microphone InputStream loop in `_wake_stream_command` (cli.py) and real Vosk/Whisper/SAPI behavior are hardware paths — the provider abstraction, wake loop, gates, captions, and latency budget are tested with scripted providers and a fake clock. Unverified on real hardware until the user runs `jarvis wake --stream` with a mic.
- Phase 13: the browser hand tracker (vendored MediaPipe Hands) and camera pipeline are hardware paths — classification, action mapping, grants, rate limiting, and the kill switch are tested with synthetic landmark streams. Unverified on real hardware until the user runs `jarvis gestures vendor && jarvis gestures enable` with a camera.
- Phase 14: the playwright backend (headless Chromium, route-guard interception, click/type/scroll/screenshot) is a hardware path — the guard chain, seam, gates, budgets, labeling, and the stdlib fetch backend's SSRF refusals are tested with a scripted backend + pre-socket refusals; the redirect re-validation loop (`safety.guarded_fetch_page`) is tested on refusal paths only, not against a live redirecting site. Unverified on real hardware until the user installs `pip install "jarvis-ai[browser]"` + `playwright install chromium` and drives a real page. The money/credential classifier is heuristic and advisory — the hard guarantee is the always-refusing seam.
