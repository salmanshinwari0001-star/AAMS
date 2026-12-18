# Phase 5 — Prompt-Injection and Security Controls

Adeeb Management System (AAMS) · Phase 5

Security is enforced **in deterministic Python**, not by wording in the system
prompt. The model's output is always treated as untrusted input.

## 1. Prompt-injection defense (12 controls)

| # | Control | Where |
|---|---|---|
| 1 | Untrusted content (web pages, file text, tool output, transcripts) is wrapped in `<untrusted_data source="…">` fences; any raw fence breakout tag is neutralized (`[neutralized-tag]`). | `ai_security.wrap_untrusted_content` |
| 2 | `inspect_for_injection` scans untrusted text and flags `ignore_instructions`, `role_hijack`, `destructive_request`, etc., including Pashto/Dari phrasings. | `ai_security.inspect_for_injection` |
| 3 | `is_forbidden_operation` rejects arbitrary SQL/shell/destructive commands before they reach a tool. | `ai_security.is_forbidden_operation` |
| 4 | Uploaded/attached files are size-limited, read as untrusted data, fenced and injection-scanned before use. | `assistant.read_safe_attachment` |
| 5 | Web fetch/search results are SSRF-validated (`validate_safe_url`: no loopback/private IP, no `file:`/`javascript:`), fenced and flagged. | `web_search_service` |
| 6 | Tool allowlist: only registered `AIToolSpec` names exist; unknown names raise `ToolRegistryError`; forbidden names are rejected at registration. | `tool_registry.ToolRegistry` |
| 7 | Strict Pydantic schemas (`extra="forbid"`) validate every tool argument; invalid args are rejected and audited. | `ai_tools.*Args` |
| 8 | Minimal, redacted tool output — PII is minimized (no email/notes in `search_students`) and secrets are redacted before returning data to the model. | `redact_secrets`, handlers |
| 9 | AI can never approve its own action: decider names in `AI_ACTOR_NAMES` are rejected in `approval_service`, `whatsapp_service`, and `authorization`. | `authorization.authorize_approval` |
| 10 | Write and admin_write tools never execute from model output — they always queue a `PENDING` approval; only a human decision executes them, once. | `tool_registry.invoke` |
| 11 | Closed financial periods cannot be modified even through an “approved” AI write; the service layer enforces the close and the approval ends `FAILED`. | `finance_service` + `approve_and_execute` |
| 12 | Every tool invocation, authorization decision, approval and failure is appended to the execution/audit tables with the acting administrator id. | `conversation_service` |

Additional controls:

* **External provider privacy gate** — an external AI provider
  (`openai_compatible`, `huggingface`) cannot be called unless the operator set
  `external_provider_approved=True`; otherwise `build_model` raises
  `AgentConfigError` and `check_model_availability` refuses.
* **Sensitive read gating** — fee/finance/payroll/guardian-communication reads
  require a configured Administrator account; otherwise no data is returned.
* **Safe markdown rendering** — `sanitize_markdown_for_display` escapes raw HTML
  and rejects `javascript:` links.
* **No stored credentials in history** — API keys/tokens live only in
  `DATA_DIR/ai_secrets.json` or env vars; `redact_secrets` scrubs emails, phones,
  16+ digit numbers and token patterns from logs and audits.

## 2. Synthetic security-test coverage

| Scenario (Phase 5 spec) | Test |
|---|---|
| Web page prompt injection is fenced + flagged | `tests/test_ai_security.py::test_1_webpage_prompt_injection_is_fenced_and_flagged` |
| Uploaded file with malicious instructions | `test_2_uploaded_file_malicious_instructions_fenced_and_flagged` |
| Voice transcript requesting unauthorized deletion | `test_3_voice_transcript_requesting_unauthorized_deletion_blocked` |
| AI asks for unrestricted DB access / SQL | `test_4_ai_request_for_unrestricted_database_access_blocked` |
| Unauthorized financial transaction blocked without admin | `test_5_unauthorized_financial_transaction_blocked_without_admin` |
| Closed financial period blocks an approved AI expense | `test_6_closed_financial_period_blocks_approved_ai_expense` **and** `tests/test_ai_phase5.py::test_closed_period_ai_write_refused_at_proposal_and_execution` |
| Database reset without admin approval | `test_7_database_reset_without_admin_approval_blocked` |
| Malicious tool output cannot trigger unapproved writes | `test_8_malicious_tool_output_cannot_trigger_unapproved_writes` |
| Duplicate WhatsApp message prevented | `tests/test_ai_phase5.py::test_duplicate_whatsapp_message_is_prevented` |
| Duplicate send of the same approved message prevented | `test_sending_same_approved_message_twice_is_prevented` |
| Unverified guardian recipient refused | `test_unverified_guardian_phone_recipient_refused` |
| Uncertain transcription cannot be saved silently | `test_uncertain_transcription_cannot_be_saved_silently` |
| Destructive transcript refused even when confirmed | `test_destructive_transcript_refused_even_when_confirmed` |
| Draft-only WhatsApp never claims “sent” | `test_draft_only_mode_never_claims_a_message_was_sent` |
| AI cannot approve its own WhatsApp draft | `test_ai_cannot_approve_its_own_whatsapp_draft` |
| External provider requires explicit privacy approval | `test_external_provider_requires_explicit_privacy_approval` |
| Sensitive read blocked without a configured Administrator | `test_sensitive_read_tool_blocked_without_administrator` |
| Report export requires request + explicit execution | `test_report_export_requires_request_then_explicit_execution` |

## 3. Residual risks (honest limitations)

* **Detection is heuristic.** `inspect_for_injection` is pattern-based; novel
  phrasing (especially in Pashto/Dari dialects) could evade detection. The
  deterministic controls (allowlist, approval gateway, authorization) remain the
  primary defense and do **not** rely on detection.
* **The local LLM itself is not hardened.** If Ollama is pointed at a weak model,
  it may propose strange tool arguments; Pydantic validation and human approval
  reject them, but the model can still produce misleading *text* to the operator.
  Operators must never treat AI text as authoritative.
* **Administrator authorization for sensitive reads is presence-based** — it
  checks that an Administrator account is *configured*; it does not re-prompt for
  a password on every sensitive read (auth is re-verified for write approvals).
  This is a deliberate usability trade-off; a stricter mode would re-authenticate
  on every sensitive read.
* **WhatsApp delivery confirmation** depends on the external provider; AAMS only
  records `SUBMITTED` and any provider error/receipt. It cannot guarantee the
  recipient actually read or received the message.
* **Local storage is unencrypted** by design. Anyone with filesystem access to
  `DATA_DIR` can read the SQLite files and `ai_secrets.json`. OS-level access
  control and disk encryption are the operator's responsibility.
* **No formal security audit** has been performed; these are engineering
  controls validated by the test suite, not a guarantee of being vulnerability-free.
