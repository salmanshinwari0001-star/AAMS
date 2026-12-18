"""Complete 3-pane native PySide6 Adeeb AI Assistant window for AAMS."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import i18n, student_service, teacher_service
from app import theme as app_theme
from app.ai import approval_service, web_search_service
from app.ai import conversation_service as conv
from app.ai.assistant import AIAssistantService
from app.ai.model_config import load_ai_settings
from app.ui.ai.ai_settings_widget import AISettingsWidget
from app.ui.ai.approval_dialog import ApprovalDialog
from app.ui.ai.chat_history_widget import ChatHistoryWidget
from app.ui.ai.chat_widget import ChatWidget
from app.ui.ai.database_manager_widget import DatabaseManagerWidget
from app.ui.ai.report_export_widget import ReportExportWidget
from app.ui.ai.results_widget import ResultsWidget
from app.ui.ai.voice_widget import VoiceWidget
from app.ui.ai.whatsapp_widget import WhatsAppWidget
from app.ui.ai.workers import TaskWorker

SIDEBAR_KEYS: tuple[tuple[str, str], ...] = (
    ("New chat", "new_chat"),
    ("Chat history", "show_history"),
    ("AI Assistant", "show_chat"),
    ("Voice Assistant", "show_voice"),
    ("Online search", "show_search"),
    ("AAMS Data Assistant", "show_data"),
    ("Database Manager", "show_database"),
    ("Model settings", "show_settings"),
    ("AI Tools", "show_tools"),
    ("WhatsApp messages", "show_whatsapp"),
    ("Published results", "show_results"),
    ("Export report", "show_export"),
    ("Usage and activity", "show_usage"),
)

MODULES = (
    "General", "Students", "Guardians", "Teachers", "Courses",
    "Fees", "Finance", "Payroll", "Attendance", "Database",
)


class AIMainWindow(QMainWindow):
    """Unified native desktop AI workspace embedded inside AAMS."""

    TOOL_HEADERS = ("Tool", "Module", "Permission", "Enabled")
    USAGE_HEADERS = ("Time", "Event", "Module", "Tool", "Status", "Detail")

    def __init__(self, parent=None, *, assistant: AIAssistantService | None = None):
        super().__init__(parent)
        self.assistant = assistant or AIAssistantService()
        self._conversation_id: int | None = None
        self._active_worker: TaskWorker | None = None
        self._net_worker: TaskWorker | None = None
        self._is_online = False
        self._last_prompt = ""
        self._last_attachments: list[str] = []
        self._last_web = False

        self.resize(1340, 820)
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)

        # ---- Top bar ----
        topbar = QHBoxLayout()
        self.title_label = QLabel()
        self.online_badge = QLabel()
        self.model_badge = QLabel()
        self.language_btn = QPushButton()
        self.language_btn.clicked.connect(self.cycle_language)
        self.theme_btn = QPushButton()
        self.theme_btn.clicked.connect(self.toggle_theme)
        self.settings_btn = QPushButton()
        self.settings_btn.clicked.connect(self.show_settings)
        self.ai_language_label = QLabel()
        self.ai_language_combo = QComboBox()
        for label, code in (("Follow UI language", ""), ("English", "en"), ("پښتو", "ps"), ("دري", "fa")):
            self.ai_language_combo.addItem(label, code)
        self.ai_language_combo.currentIndexChanged.connect(self._on_ai_language_changed)
        self.provider_badge = QLabel()
        topbar.addWidget(self.title_label)
        topbar.addStretch(1)
        topbar.addWidget(self.online_badge)
        topbar.addWidget(self.provider_badge)
        topbar.addWidget(self.model_badge)
        topbar.addWidget(self.ai_language_label)
        topbar.addWidget(self.ai_language_combo)
        topbar.addWidget(self.language_btn)
        topbar.addWidget(self.theme_btn)
        topbar.addWidget(self.settings_btn)
        outer.addLayout(topbar)

        # ---- 3-pane splitter ----
        splitter = QSplitter(Qt.Horizontal)
        outer.addWidget(splitter, 1)

        # Left sidebar
        sidebar_widget = QWidget()
        sidebar_widget.setMinimumWidth(185)
        sidebar_widget.setMaximumWidth(235)
        sidebar_layout = QVBoxLayout(sidebar_widget)
        self.sidebar_buttons: dict[str, QPushButton] = {}
        for key, handler_name in SIDEBAR_KEYS:
            btn = QPushButton()
            btn.clicked.connect(getattr(self, handler_name))
            sidebar_layout.addWidget(btn)
            self.sidebar_buttons[key] = btn
        sidebar_layout.addStretch(1)
        splitter.addWidget(sidebar_widget)

        # Center stack
        self.stack = QStackedWidget()
        self.chat_widget = ChatWidget(self)
        self.chat_widget.send_requested.connect(self._on_send_message)
        self.chat_widget.stop_requested.connect(self._on_stop_generation)
        self.chat_widget.regenerate_requested.connect(self._on_regenerate)
        self.chat_widget.voice_requested.connect(self.show_voice)
        self.chat_widget.conversation_cleared.connect(self.history_refresh)

        self.history_widget = ChatHistoryWidget(self)
        self.history_widget.conversation_selected.connect(self._open_conversation)
        self.history_widget.new_chat_requested.connect(self.new_chat)

        self.voice_widget = VoiceWidget(self)
        self.voice_widget.recording_status_changed.connect(self.chat_widget.set_recording_status)
        self.voice_widget.transcript_to_chat.connect(self._send_transcript_text)

        self.db_widget = DatabaseManagerWidget(self)

        self.settings_widget = AISettingsWidget(self)
        self.settings_widget.settings_saved.connect(self._refresh_badges)

        self.tools_page = self._build_tools_page()
        self.usage_page = self._build_usage_page()
        self.whatsapp_widget = WhatsAppWidget(self)
        self.results_widget = ResultsWidget(self)
        self.export_widget = ReportExportWidget(self)

        self.stack.addWidget(self.chat_widget)       # 0
        self.stack.addWidget(self.history_widget)    # 1
        self.stack.addWidget(self.voice_widget)      # 2
        self.stack.addWidget(self.db_widget)         # 3
        self.stack.addWidget(self.settings_widget)   # 4
        self.stack.addWidget(self.tools_page)        # 5
        self.stack.addWidget(self.usage_page)        # 6
        self.stack.addWidget(self.whatsapp_widget)   # 7
        self.stack.addWidget(self.results_widget)    # 8
        self.stack.addWidget(self.export_widget)     # 9
        splitter.addWidget(self.stack)

        # Right context panel
        self.context_panel = self._build_context_panel()
        self.context_panel.setMinimumWidth(240)
        self.context_panel.setMaximumWidth(310)
        splitter.addWidget(self.context_panel)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)

        self.retranslate()
        self.new_chat()
        self._refresh_badges()
        self._refresh_context_data()
        import os
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            self._check_online_async()

    def closeEvent(self, event) -> None:
        for worker in (
            self._active_worker,
            self._net_worker,
            getattr(self.voice_widget, "_worker", None),
            getattr(self.db_widget, "_worker", None),
            getattr(self.settings_widget, "_worker", None),
        ):
            if worker is not None and worker.isRunning():
                worker.cancel()
                worker.wait(2000)
        super().closeEvent(event)

    def _build_tools_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.tools_note = QLabel()
        self.tools_note.setWordWrap(True)
        layout.addWidget(self.tools_note)
        self.tools_table = QTableWidget(0, len(self.TOOL_HEADERS))
        self.tools_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tools_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.tools_table, 1)
        return page

    def _build_usage_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.usage_summary_label = QLabel()
        self.usage_summary_label.setWordWrap(True)
        self.usage_refresh_btn = QPushButton()
        self.usage_refresh_btn.clicked.connect(self._refresh_usage)
        top = QHBoxLayout()
        top.addWidget(self.usage_summary_label, 1)
        top.addWidget(self.usage_refresh_btn)
        layout.addLayout(top)
        self.usage_table = QTableWidget(0, len(self.USAGE_HEADERS))
        self.usage_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.usage_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.usage_table, 1)
        return page

    def _build_context_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)

        self.ctx_group = QGroupBox()
        form = QFormLayout(self.ctx_group)
        self.module_combo = QComboBox()
        for mod in MODULES:
            self.module_combo.addItem(mod, mod)
        self.student_combo = QComboBox()
        self.teacher_combo = QComboBox()
        self.tools_count_label = QLabel()
        self.task_status_label = QLabel()
        self.task_status_label.setWordWrap(True)
        self.ctx_labels = {}
        for key, widget in (
            ("Module", self.module_combo),
            ("Student", self.student_combo),
            ("Teacher", self.teacher_combo),
            ("Available tools", self.tools_count_label),
            ("Current task", self.task_status_label),
        ):
            lbl = QLabel()
            self.ctx_labels[key] = lbl
            form.addRow(lbl, widget)
        layout.addWidget(self.ctx_group)

        self.approvals_group = QGroupBox()
        ap_layout = QVBoxLayout(self.approvals_group)
        self.approvals_list = QListWidget()
        self.review_approval_btn = QPushButton()
        self.review_approval_btn.clicked.connect(self.review_selected_approval)
        ap_layout.addWidget(self.approvals_list, 1)
        ap_layout.addWidget(self.review_approval_btn)
        layout.addWidget(self.approvals_group, 1)
        return panel

    def retranslate(self) -> None:
        self.setWindowTitle(i18n.t("Adeeb AI Assistant"))
        self.title_label.setText(i18n.t("Adeeb AI Assistant"))
        self.language_btn.setText(f"{i18n.t('Language')}: {i18n.language_name()}")
        self.theme_btn.setText(f"{i18n.t('Theme')}: {i18n.t(app_theme.theme_name())}")
        self.settings_btn.setText(i18n.t("Settings"))
        for key, btn in self.sidebar_buttons.items():
            btn.setText(i18n.t(key))
        self.tools_note.setText(
            i18n.t("Read-only tools run immediately. Write tools always require human approval.")
        )
        self.tools_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.TOOL_HEADERS])
        self.usage_refresh_btn.setText(i18n.t("Refresh"))
        self.usage_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.USAGE_HEADERS])
        self.ai_language_label.setText(i18n.t("AI language"))
        self.ai_language_combo.setItemText(0, i18n.t("Follow UI language"))
        self.ctx_group.setTitle(i18n.t("Context"))
        for key, lbl in self.ctx_labels.items():
            lbl.setText(i18n.t(key))
        self.approvals_group.setTitle(i18n.t("Pending approvals"))
        self.review_approval_btn.setText(i18n.t("Review selected approval"))
        self._refresh_badges()
        self.chat_widget.retranslate()
        self.history_widget.retranslate()
        self.voice_widget.retranslate()
        self.db_widget.retranslate()
        self.settings_widget.retranslate()
        self.whatsapp_widget.retranslate()
        self.results_widget.retranslate()
        self.export_widget.retranslate()
        self._refresh_tools()
        self._refresh_usage()
        self._refresh_approvals()

    def _refresh_badges(self) -> None:
        cfg = load_ai_settings()
        model_text = f"{i18n.t('Model')}: {cfg.provider} / {cfg.model_id or '—'}"
        self.model_badge.setText(model_text)
        self.chat_widget.set_model_label(model_text)
        status_text = i18n.t("Online") if self._is_online else i18n.t("Offline")
        self.online_badge.setText(status_text)
        try:
            status = self.assistant.provider_status()
            cfg_ok = bool(status.get("configured"))
            external = bool(status.get("external"))
            approval_needed = bool(status.get("privacy_approval_required"))
            if not cfg_ok:
                badge = i18n.t("Offline")
                tip = status.get("reason") or ""
            elif external and approval_needed:
                badge = "External (not approved)"
                tip = i18n.t("Allow data sharing with external AI provider") + " — AI Settings"
            elif external:
                badge = "External (approved)"
                tip = status.get("reason") or ""
            else:
                badge = "Local (Ollama)"
                tip = status.get("reason") or ""
            self.provider_badge.setText(badge)
            self.provider_badge.setToolTip(tip)
        except Exception:  # noqa: BLE001 -- provider badge must never break the window
            self.provider_badge.setText("")

    def _on_ai_language_changed(self, _index: int) -> None:
        """Remember the selected AI response language (separate from the UI language)."""
        self._ai_language = self.ai_language_combo.currentData() or None

    def _selected_ai_language(self) -> str | None:
        return self.ai_language_combo.currentData() or None

    def _check_online_async(self) -> None:
        if self._net_worker and self._net_worker.isRunning():
            return
        self._net_worker = TaskWorker(web_search_service.check_internet_status, 2.0, parent=self)
        self._net_worker.succeeded.connect(self._on_online_checked)
        self._net_worker.failed.connect(lambda _e: self._on_online_checked(False))
        self._net_worker.start()

    def _on_online_checked(self, online: bool) -> None:
        self._is_online = bool(online)
        self._refresh_badges()

    def _refresh_context_data(self) -> None:
        from contextlib import suppress

        from sqlalchemy.exc import SQLAlchemyError

        self.student_combo.clear()
        self.student_combo.addItem(i18n.t("None"), None)
        with suppress(SQLAlchemyError, OSError):
            for s in student_service.search_students("", include_inactive=False)[:100]:
                self.student_combo.addItem(f"{s.student_code} — {s.first_name}", s.student_id)
        self.teacher_combo.clear()
        self.teacher_combo.addItem(i18n.t("None"), None)
        with suppress(SQLAlchemyError, OSError):
            for t in teacher_service.list_teachers(include_inactive=False)[:100]:
                name = f"{t.first_name} {t.last_name or ''}".strip()
                self.teacher_combo.addItem(f"{t.teacher_code} — {name}", t.teacher_id)
        tools = self.assistant.registry.list_tools()
        enabled_count = sum(1 for t in tools if t["enabled"])
        self.tools_count_label.setText(f"{enabled_count} / {len(tools)}")
        self._refresh_approvals()

    def _current_entity_context(self) -> str:
        parts: list[str] = []
        sid = self.student_combo.currentData()
        if sid is not None:
            parts.append(f"Selected student ID: {sid} ({self.student_combo.currentText()})")
        tid = self.teacher_combo.currentData()
        if tid is not None:
            parts.append(f"Selected teacher ID: {tid} ({self.teacher_combo.currentText()})")
        return "\n".join(parts)

    def _refresh_tools(self) -> None:
        tools = self.assistant.registry.list_tools()
        self.tools_table.setRowCount(len(tools))
        for idx, t in enumerate(tools):
            self.tools_table.setItem(idx, 0, QTableWidgetItem(t["name"]))
            self.tools_table.setItem(idx, 1, QTableWidgetItem(t["module"]))
            self.tools_table.setItem(idx, 2, QTableWidgetItem(t["permission"]))
            self.tools_table.setItem(idx, 3, QTableWidgetItem(i18n.t("Yes") if t["enabled"] else i18n.t("No")))

    def _refresh_usage(self) -> None:
        summary = conv.usage_summary()
        self.usage_summary_label.setText(
            f"{i18n.t('Conversations')}: {summary['conversations']} | "
            f"{i18n.t('Messages')}: {summary['messages']} | "
            f"{i18n.t('Tool calls')}: {summary['tool_events']} | "
            f"{i18n.t('Blocked')}: {summary['blocked_events']} | "
            f"{i18n.t('Pending approvals')}: {summary['pending_approvals']}"
        )
        logs = conv.list_activity_logs(limit=100)
        self.usage_table.setRowCount(len(logs))
        for idx, row in enumerate(logs):
            vals = [
                str(row.get("created_at", "")),
                str(row.get("event_type", "")),
                str(row.get("module") or ""),
                str(row.get("tool_name") or ""),
                str(row.get("status", "")),
                str(row.get("detail") or ""),
            ]
            for col, val in enumerate(vals):
                self.usage_table.setItem(idx, col, QTableWidgetItem(val))

    def _refresh_approvals(self) -> None:
        self.approvals_list.clear()
        pending = approval_service.list_approvals(status="PENDING")
        for item in pending:
            entry = QListWidgetItem(f"#{item['approval_id']} [{item['permission']}] {item['tool_name']}")
            entry.setData(Qt.UserRole, item["approval_id"])
            self.approvals_list.addItem(entry)

    def review_selected_approval(self) -> None:
        current = self.approvals_list.currentItem()
        if current is None:
            QMessageBox.information(self, i18n.t("Pending approvals"), i18n.t("Select a pending approval first."))
            return
        approval_id = int(current.data(Qt.UserRole))
        record = approval_service.get_approval(approval_id)
        if record is None:
            return
        dialog = ApprovalDialog(record, self)
        if not dialog.exec():
            return
        payload = dialog.result_payload()
        try:
            if payload["decision"] == "approve":
                self.assistant.execute_approved_action(
                    approval_id,
                    note=payload["note"],
                    admin_username=payload["admin_username"],
                    admin_password=payload["admin_password"],
                )
                QMessageBox.information(self, i18n.t("Pending approvals"), i18n.t("Approved action executed."))
            elif payload["decision"] == "reject":
                self.assistant.reject_pending_action(approval_id, note=payload["note"])
                QMessageBox.information(self, i18n.t("Pending approvals"), i18n.t("Action rejected."))
        except (approval_service.ApprovalError, ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
        self._refresh_approvals()
        self._refresh_usage()

    # ---- Navigation slots ----
    def new_chat(self) -> None:
        mod = self.module_combo.currentData() or "General"
        self._conversation_id = conv.create_conversation(
            title=i18n.t("New chat"), module_context=mod, language=i18n.get_language()
        )
        self.chat_widget.set_conversation(self._conversation_id)
        self.stack.setCurrentIndex(0)
        self.history_refresh()

    def history_refresh(self) -> None:
        self.history_widget.refresh()

    def _open_conversation(self, conversation_id: int) -> None:
        self._conversation_id = conversation_id
        self.chat_widget.set_conversation(conversation_id)
        self.stack.setCurrentIndex(0)

    def show_history(self) -> None:
        self.history_widget.refresh()
        self.stack.setCurrentIndex(1)

    def show_chat(self) -> None:
        self.stack.setCurrentIndex(0)

    def show_voice(self) -> None:
        self.voice_widget.refresh()
        self.stack.setCurrentIndex(2)

    def show_search(self) -> None:
        self.chat_widget.set_web_search_checked(True)
        self.stack.setCurrentIndex(0)

    def show_data(self) -> None:
        self.module_combo.setCurrentIndex(max(0, self.module_combo.findData("Students")))
        self.chat_widget.set_web_search_checked(False)
        self.stack.setCurrentIndex(0)

    def show_whatsapp(self) -> None:
        self.whatsapp_widget.refresh()
        self.stack.setCurrentIndex(7)

    def show_results(self) -> None:
        self.results_widget.refresh()
        self.stack.setCurrentIndex(8)

    def show_export(self) -> None:
        self.export_widget.refresh()
        self.stack.setCurrentIndex(9)

    def show_database(self) -> None:
        self.db_widget.refresh_sync()
        self.stack.setCurrentIndex(3)

    def show_settings(self) -> None:
        self.settings_widget.load_from_disk()
        self.stack.setCurrentIndex(4)

    def show_tools(self) -> None:
        self._refresh_tools()
        self.stack.setCurrentIndex(5)

    def show_usage(self) -> None:
        self._refresh_usage()
        self.stack.setCurrentIndex(6)

    # ---- Chat orchestration ----
    def _send_transcript_text(self, text: str) -> None:
        self.stack.setCurrentIndex(0)
        self._on_send_message(text, [], False)

    def _on_send_message(self, text: str, attachments: list[str], use_web: bool) -> None:
        if self._conversation_id is None:
            self.new_chat()
        if self._active_worker and self._active_worker.isRunning():
            return
        self._last_prompt = text
        self._last_attachments = list(attachments)
        self._last_web = use_web
        mod = self.module_combo.currentData() or "General"
        entity = self._current_entity_context()
        self.chat_widget.set_busy(True, i18n.t("Processing request…"))
        self.task_status_label.setText(i18n.t("Processing request…"))

        self._active_worker = TaskWorker(
            self.assistant.send_message,
            self._conversation_id,
            text,
            module_context=mod,
            entity_context=entity,
            attachment_paths=attachments,
            use_web_search=use_web,
            language=self._selected_ai_language(),
            pass_progress=True,
            pass_cancel=True,
            parent=self,
        )
        self._active_worker.progress.connect(self.chat_widget.append_streaming_notice)
        self._active_worker.succeeded.connect(self._on_message_done)
        self._active_worker.failed.connect(self._on_message_failed)
        self._active_worker.start()

    def _on_message_done(self, _result: dict[str, Any]) -> None:
        self.chat_widget.set_busy(False, "")
        self.task_status_label.setText(i18n.t("Ready"))
        if self._conversation_id is not None:
            self.chat_widget.set_conversation(self._conversation_id)
        self._refresh_approvals()
        self._refresh_usage()
        self.history_refresh()

    def _on_message_failed(self, err: str) -> None:
        self.chat_widget.set_busy(False, err)
        self.task_status_label.setText(err)
        if self._conversation_id is not None:
            self.chat_widget.set_conversation(self._conversation_id)

    def _on_stop_generation(self) -> None:
        if self._active_worker and self._active_worker.isRunning():
            self._active_worker.cancel()
            self.chat_widget.set_busy(False, i18n.t("Cancelled."))
            self.task_status_label.setText(i18n.t("Cancelled."))

    def _on_regenerate(self) -> None:
        if self._last_prompt:
            self._on_send_message(self._last_prompt, self._last_attachments, self._last_web)

    # ---- Language & theme ----
    def cycle_language(self) -> None:
        next_lang = i18n.next_language()
        parent = self.parent()
        if parent is not None and hasattr(parent, "switch_language"):
            parent.switch_language(next_lang)
        else:
            from PySide6.QtWidgets import QApplication
            i18n.set_language(next_lang)
            i18n.save_language(next_lang)
            i18n.apply_language(QApplication.instance())
            self.retranslate()

    def toggle_theme(self) -> None:
        parent = self.parent()
        if parent is not None and hasattr(parent, "toggle_theme"):
            parent.toggle_theme()
            self.retranslate()
        else:
            from PySide6.QtWidgets import QApplication
            chosen = app_theme.next_theme()
            app_theme.apply_theme(QApplication.instance(), chosen)
            app_theme.save_theme(chosen)
            self.retranslate()
