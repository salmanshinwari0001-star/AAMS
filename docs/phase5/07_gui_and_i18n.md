# Phase 5 — Desktop GUI Integration and i18n

Adeeb Management System (AAMS) · Phase 5

All AI UI is native PySide6 inside the existing desktop application; there is no
web frontend. The assistant workspace is `app/ui/ai/ai_main_window.py`, opened
from the main window (`open_ai_assistant`), and retranslated on language switch
via `MainWindow.retranslate` → `ai_main_window.retranslate`.

## 1. AI Assistant window structure

Top bar: title, online badge, **provider badge**, model badge, **AI language**
selector, UI language button, theme button, settings button.

Left sidebar (13 buttons):

1. New chat
2. Chat history
3. AI Assistant
4. Voice Assistant
5. Online search
6. AAMS Data Assistant
7. Database Manager
8. Model settings
9. AI Tools
10. **WhatsApp messages** (new)
11. **Published results** (new)
12. **Export report** (new)
13. Usage and activity

Center stack (10 pages): chat, history, voice, database, settings, tools, usage,
**WhatsApp**, **results**, **export**.

Right context panel: context selector + pending approvals list + review button.

## 2. New Phase 5 widgets

### `whatsapp_widget.py` — `WhatsAppWidget`
Provider status banner; draft composer (student, template, language, context);
message table (10 columns); draft preview; actions Show draft / Approve /
Reject / Cancel / Send via provider (enabled only when a provider is configured);
consent recorder.

### `results_widget.py` — `ResultsWidget`
Student selector; published-results table (8 columns); DRAFT result-entry form
(enrollment id, exam title/date, subject, total/obtained marks, grade) with
**Prepare result draft** (draft only).

### `report_export_widget.py` — `ReportExportWidget`
Report + format selector, optional period/teacher ids; **Draft export** request;
requests table (7 columns); **Approve and execute** / **Reject**.

### `ai_settings_widget.py` (extended)
Adds external-provider privacy checkbox, WhatsApp provider combo / phone number
id / token (masked) / token status / sender label / enabled checkbox,
conversation + audit retention spinners, and **Purge expired history**.

### `ai_main_window.py` (extended)
Provider badge logic (`_refresh_badges`), AI language combo
(`_on_ai_language_changed`, `_selected_ai_language`), new slots
`show_whatsapp`, `show_results`, `show_export`, and retranslation of the new
widgets.

## 3. i18n

* `app/i18n.py` flat `TRANSLATIONS` dict (English key → `ps` + `fa`). All new
  UI literals were added with Pashto and Dari translations; the catalog test
  `test_catalog_covers_pashto_and_dari_for_every_key` and
  `test_translation_call_sites_use_known_keys` pass.
* `test_gui.py::test_ai_assistant_window_navigation_and_retranslation` was
  updated to the new contract: 13 sidebar buttons, 10 stack pages, all slots
  navigable, new widgets render (10/8/7 columns), AI language combo has 4 items,
  provider badge text is non-empty.
* AI response language can be chosen independently of the UI language via the
  top-bar **AI language** selector (passed to `AIAssistantService.send_message`).

## 4. GUI contract preserved

* Titles: "Adeeb AI Assistant" / "د ادیب ځیرک مرستیال" / "دستیار هوشمند ادیب".
* Existing slots still present: `show_history`, `show_voice`, `show_database`,
  `show_settings`, `show_tools`, `show_usage`, `show_chat`, plus new ones.
* `tools_table.rowCount() >= 20` still holds (42 tools registered: 27 read, 9 write, 6 admin_write).

## 5. Draft-only safety in the GUI

* The **Send via provider** button is disabled unless `provider_status.can_send`
  is True, and always asks for confirmation.
* Every “not sent” path displays the explicit *“The message was NOT sent.”*
  message — the UI never fabricates a success message.
* Report export writes files only after an explicit **Approve and execute**
  confirmation; new exports and result entries are drafts until approved.
