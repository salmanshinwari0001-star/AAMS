# Phase 5 — Test Plan, Executed Results and Residual Risks

Adeeb Management System (AAMS) · Phase 5

## 1. Test environment

* Python 3.11.2 in `.venv/` (sandbox), SQLAlchemy 2.1.10, PySide6 6.12.1,
  pydantic 2.14.4, pytest 9.2.0, smolagents 1.26.1.
* Offscreen Qt via `QT_QPA_PLATFORM=offscreen` with stub GL/EGL/xkb/dbus
  libraries on `LD_LIBRARY_PATH` (sandbox-only helper; not committed).
* Command: `LD_LIBRARY_PATH=/tmp/qtstubs QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q -rs`

## 2. Test files

| File | Focus |
|---|---|
| `tests/test_ai_phase5.py` (NEW, 28 tests) | closed-period AI write, duplicate WhatsApp draft/send, unverified recipient, uncertain/destructive transcription, draft-only no-send, AI self-approval refused, OPT_IN consent, approval gating of WhatsApp/result/export tools, provider registry & privacy gate, provider failure tolerance, authorization service, sensitive read gating, results validation, report export validation, execution/audit tables, retention policy/purge, migration 11, report registry alignment |
| `tests/test_ai_security.py` | 8 core synthetic scenarios + SSRF / markdown / offline search |
| `tests/test_ai_tools.py` | read tools across modules, write gating, forbidden tools, smolagents wrappers |
| `tests/test_ai_approvals.py` | approval execute-once, reject, admin auth, audit |
| `tests/test_ai_agent.py` | assistant conversation/config |
| `tests/test_ai_voice.py` | voice import, validation, TTS, history |
| `tests/test_ai_database.py` | DB inventory, safe start fresh |
| `tests/test_gui.py` | main window + AI window navigation/retranslation (updated for Phase 5) |
| `tests/test_i18n_theme.py` | 3-language catalog + every `i18n.t(...)` literal known |
| schema/migration/workflow tests | `test_financial_schema.py`, `test_teacher_migration.py` (schema now == 11), `test_db_invariants.py`, `test_database_workflows.py`, `test_security_validation.py`, `test_teacher_reports.py` |

## 3. Executed results

* `pytest -q tests/test_ai_phase5.py` → **28 passed**.
* Full suite `pytest -q -rs` → **181 passed** (153 pre-existing + 28 new),
  0 failed, 0 skipped, in ~23 s.
* `python -m compileall -q app tests windows_smoke_test.py main.py` → OK.
* `ruff check app tests` (same gate as CI) → **All checks passed!** (`ruff 0.17.8` installed in the venv).

## 4. Manual / GUI verification performed

* Instantiating `AIMainWindow` after `initialize_database()` → 13 sidebar
  buttons, 10 stack pages, all screens construct; provider badge non-empty.
* `test_ai_assistant_window_navigation_and_retranslation` navigates all 12 slots,
  switches languages ps/fa/en and confirms titles + widget column counts.

## 5. What was NOT verified here (environment limits)

* Windows-only smoke test (`windows_smoke_test.py`) cannot run on Linux; it was
  updated to require the 4 new tables + the WhatsApp guard trigger.
* Real Faster-Whisper transcription, microphone capture, Ollama/remote model
  calls, and live WhatsApp provider calls were not executed (optional deps /
  network not available in the sandbox); they are exercised through
  monkeypatched boundaries in tests.
* No live internet call to any external AI provider was made.

## 6. Residual risks

See `03_prompt_injection_and_security_controls.md` §3 for the full list. In short:
injection detection is heuristic; the local model's *text* is not authoritative;
sensitive-read gating checks that an Administrator is configured (writes
re-verify credentials); WhatsApp delivery depends on the provider; local storage
is unencrypted by design; no independent security audit has been performed.
