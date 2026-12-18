# Phase 5 — WhatsApp Integration and Draft Workflow

Adeeb Management System (AAMS) · Phase 5

## 1. Policy

AAMS **never** automates a personal WhatsApp account and never uses an
unsupported/unofficial method. Two modes exist:

* **Draft-only (default).** Messages are composed and stored as `DRAFT`; nothing
  is ever transmitted. If the operator clicks *Send via provider* without a
  configured authorized provider, the UI clearly states **“The message was NOT
  sent.”**
* **Authorized WhatsApp Business provider (`meta_cloud`).** Only when the
  operator explicitly configures `whatsapp_provider="meta_cloud"`,
  `whatsapp_enabled=True`, `whatsapp_phone_number_id`, and an access token
  (in `DATA_DIR/ai_secrets.json` or `AMS_WHATSAPP_TOKEN`), does `send_message`
  POST to the provider. Even then, a message must first be `APPROVED` by a human
  and every guard below must pass.

## 2. Service API (`app/ai/whatsapp_service.py`)

| Function | Purpose |
|---|---|
| `normalize_phone`, `is_verified_phone_number` | E.164 validation (`^\+[1-9]\d{7,14}$`) |
| `record_consent(guardian_id, phone, status, source, notes, actor)` | record OPT_IN / OPT_OUT / UNKNOWN |
| `get_consent(phone)` | latest consent for a phone |
| `verified_guardian_recipient(student_id, guardian_id=None)` | resolve + verify a linked guardian with an E.164 phone |
| `create_draft(student_id, template_kind, language, guardian_id, custom_body, context, created_by, conversation_id, dedupe_window, force_new)` | create a DRAFT message with duplicate protection |
| `get_message`, `list_messages`, `guardian_communication_history` | read/inspect |
| `approve_message(message_id, decided_by)`, `reject_message`, `cancel_message` | human decision |
| `provider_status(settings)` | `{provider, can_send, reason}` |
| `send_message(message_id, decided_by, settings)` | attempt provider delivery **only** if approved + verified + opted-in + provider configured |
| `list_consents`, `communication_summary` | reporting |

Templates: `FEE_REMINDER`, `COURSE_ANNOUNCEMENT`, `EXAM_RESULT`,
`CERTIFICATE_READY`, `GENERAL` across languages `ps`, `fa`, `en`
(`BODY_TEMPLATES`).

## 3. Guards on `create_draft`

* Student must exist and have a linked guardian whose phone is stored in
  verified international E.164 format — otherwise `WhatsAppError`.
* `GENERAL` custom body or extra context is scanned for injection and rejected
  if it contains instruction-like content.
* `body` is cleaned and secret-redacted; length capped.
* **Duplicate protection**: a `dedupe_key` (sha256 of student/guardian/phone/
  template/language/body/day) is unique; a second identical draft returns the
  existing message with `duplicate=True`. `force_new=True` still cannot bypass
  the unique constraint. An active identical message (DRAFT/APPROVED/QUEUED/
  SUBMITTED/SENT/DELIVERED/READ) also returns the existing row.
* Consent status is snapshotted; the draft is created regardless of consent but
  `send_message` will refuse to send without `OPT_IN`.

## 4. Guards on `approve_message`

* Only `DRAFT` can be approved.
* The decider must be a human operator; any name in `AI_ACTOR_NAMES` raises
  `WhatsAppError("A human operator (not the AI assistant) must approve a message.")`.
* The recipient is re-verified before approval (a draft whose guardian phone
  became invalid cannot be approved).

Approval **does not send** — it only marks the message `APPROVED`.

## 5. Guards on `send_message`

In order:

1. Message must be `APPROVED`.
2. If `provider_message_id` already exists → duplicate send refused (`sent=False`).
3. Recipient re-verified.
4. Consent must be `OPT_IN`; otherwise `sent=False`, reason mentions `OPT_IN`.
5. `provider_status` must report `can_send=True`; otherwise `sent=False`,
   message stays `APPROVED`, and a `WHATSAPP_NOT_SENT` activity is logged
   (never claims sent).
6. Only now is `_post_to_provider(settings, token, phone, body)` called (the
   single monkeypatch point for tests). On success the row becomes `SUBMITTED`
   with `provider_message_id` and provider set to `meta_cloud`; on error it
   becomes `FAILED` with a redacted error.

## 6. Audit and DB protection

* Every draft/approve/reject/cancel/send/not-sent event is logged to
  `ai_activity_logs`.
* `whatsapp_messages` has a guard trigger `trg_whatsapp_message_no_delete_sent`
  that blocks deletion of any row that has a `provider_message_id`.
* The AI tool `propose_message_draft` (permission `write`, action category
  `MESSAGE`) queues a human approval; the approved execution only creates a
  `DRAFT` — the AI can never send.

## 7. GUI

`app/ui/ai/whatsapp_widget.py` (sidebar *WhatsApp messages*):

* Provider status banner (draft-only vs configured provider).
* Composer: student, template, language, optional context → **Draft message**.
* Message table with status/consent/approver/provider id, body preview.
* Actions: **Show draft**, **Approve message**, **Reject**, **Cancel**,
  **Send via provider** (enabled only when a provider is configured; always
  confirms first).
* **Record consent** panel (phone, OPT_IN/OPT_OUT/UNKNOWN, note).

All labels use `i18n.t(...)` with Pashto and Dari translations.

## 8. Configuration (`AISettings`, `app/ai/model_config.py`)

`whatsapp_enabled`, `whatsapp_provider` (`draft_only` | `meta_cloud`),
`whatsapp_api_base` (https, or http only on loopback, no embedded credentials),
`whatsapp_api_version`, `whatsapp_phone_number_id`,
`whatsapp_access_token_env_var`, `whatsapp_sender_label`,
`whatsapp_default_language`. The token is stored via `save_whatsapp_token`
(`ai_secrets.json`), never in the main config, source code, or conversation
history.
