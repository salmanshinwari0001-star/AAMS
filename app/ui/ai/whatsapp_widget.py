"""Native PySide6 WhatsApp draft/approval screen for AAMS (Phase 5, Task 7).

Draft-first: this screen creates DRAFT messages, requires explicit approval,
and only attempts provider delivery when an authorized WhatsApp Business
provider is configured. It never sends through a personal WhatsApp account and
never claims a message was sent when the provider is unavailable.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import i18n, student_service
from app.ai import whatsapp_service
from app.ai.model_config import load_ai_settings

TEMPLATE_ITEMS = (
    ("Fee reminder", "FEE_REMINDER"),
    ("Course announcement", "COURSE_ANNOUNCEMENT"),
    ("Exam result notice", "EXAM_RESULT"),
    ("Certificate ready", "CERTIFICATE_READY"),
    ("General message", "GENERAL"),
)

LANGUAGE_ITEMS = (
    ("پښتو", "ps"),
    ("دري", "fa"),
    ("English", "en"),
)

CONSENT_ITEMS = (
    ("Opt in", "OPT_IN"),
    ("Opt out", "OPT_OUT"),
    ("Unknown", "UNKNOWN"),
)


class WhatsAppWidget(QWidget):
    """Compose DRAFT guardian messages, approve them, and track delivery status."""

    HEADERS = (
        "ID", "Student", "Recipient", "Phone", "Template", "Language",
        "Status", "Consent", "Approved by", "Provider ID",
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self._messages: list[dict[str, Any]] = []
        self._students: list[Any] = []
        root = QVBoxLayout(self)

        # Provider status
        prov_row = QHBoxLayout()
        self.provider_label = QLabel()
        self.provider_label.setWordWrap(True)
        self.refresh_btn = QPushButton()
        self.refresh_btn.clicked.connect(self.refresh)
        prov_row.addWidget(self.provider_label, 1)
        prov_row.addWidget(self.refresh_btn)
        root.addLayout(prov_row)

        # Draft composer
        self.compose_group = QGroupBox()
        form = QFormLayout(self.compose_group)
        self.student_combo = QComboBox()
        self.template_combo = QComboBox()
        for label, value in TEMPLATE_ITEMS:
            self.template_combo.addItem(label, value)
        self.lang_combo = QComboBox()
        for label, value in LANGUAGE_ITEMS:
            self.lang_combo.addItem(label, value)
        self.context_input = QLineEdit()
        self.draft_btn = QPushButton()
        self.draft_btn.clicked.connect(self.create_draft)
        self.compose_labels: dict[str, QLabel] = {}
        for key, widget in (
            ("Student", self.student_combo),
            ("Template", self.template_combo),
            ("Language", self.lang_combo),
            ("Additional context (optional)", self.context_input),
        ):
            lbl = QLabel()
            self.compose_labels[key] = lbl
            form.addRow(lbl, widget)
        form.addRow("", self.draft_btn)
        root.addWidget(self.compose_group)

        # Message list
        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self.show_selected_body)
        root.addWidget(self.table, 1)

        # Preview / body
        self.body_box = QPlainTextEdit()
        self.body_box.setReadOnly(True)
        self.body_box.setMaximumHeight(90)
        root.addWidget(self.body_box)

        # Actions
        actions = QHBoxLayout()
        self.show_btn = QPushButton()
        self.show_btn.clicked.connect(self.show_selected_body)
        self.approve_btn = QPushButton()
        self.approve_btn.clicked.connect(self.approve_selected)
        self.reject_btn = QPushButton()
        self.reject_btn.clicked.connect(self.reject_selected)
        self.cancel_btn = QPushButton()
        self.cancel_btn.clicked.connect(self.cancel_selected)
        self.send_btn = QPushButton()
        self.send_btn.clicked.connect(self.send_selected)
        for btn in (self.show_btn, self.approve_btn, self.reject_btn, self.cancel_btn, self.send_btn):
            actions.addWidget(btn)
        actions.addStretch(1)
        root.addLayout(actions)

        # Consent
        self.consent_group = QGroupBox()
        cons_form = QFormLayout(self.consent_group)
        self.consent_phone = QLineEdit()
        self.consent_status = QComboBox()
        for label, value in CONSENT_ITEMS:
            self.consent_status.addItem(label, value)
        self.consent_note = QLineEdit()
        self.consent_btn = QPushButton()
        self.consent_btn.clicked.connect(self.record_consent)
        self.consent_labels: dict[str, QLabel] = {}
        for key, widget in (
            ("Phone", self.consent_phone),
            ("Consent", self.consent_status),
            ("Notes", self.consent_note),
        ):
            lbl = QLabel()
            self.consent_labels[key] = lbl
            cons_form.addRow(lbl, widget)
        cons_form.addRow("", self.consent_btn)
        root.addWidget(self.consent_group)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        self.retranslate()
        self.refresh()

    def retranslate(self) -> None:
        self.compose_group.setTitle(i18n.t("New draft"))
        for key, lbl in self.compose_labels.items():
            lbl.setText(i18n.t(key))
        self.consent_group.setTitle(i18n.t("Consent"))
        for key, lbl in self.consent_labels.items():
            lbl.setText(i18n.t(key))
        self.consent_btn.setText(i18n.t("Record consent"))
        self.draft_btn.setText(i18n.t("Draft message"))
        self.refresh_btn.setText(i18n.t("Refresh"))
        self.show_btn.setText(i18n.t("Show draft"))
        self.approve_btn.setText(i18n.t("Approve message"))
        self.reject_btn.setText(i18n.t("Reject"))
        self.cancel_btn.setText(i18n.t("Cancel"))
        self.send_btn.setText(i18n.t("Send via provider"))
        self.table.setHorizontalHeaderLabels([i18n.t(h) for h in self.HEADERS])
        self.context_input.setPlaceholderText(i18n.t("Additional context (optional)"))
        self.consent_phone.setPlaceholderText("+93701234567")
        self._refresh_provider_label()

    # ------------------------------------------------------------------ data
    def _refresh_provider_label(self) -> None:
        status = whatsapp_service.provider_status(load_ai_settings())
        if status["can_send"]:
            self.provider_label.setText(
                f"{i18n.t('Provider status')}: {status['provider']} — {status['reason']}"
            )
            self.send_btn.setEnabled(True)
        else:
            self.provider_label.setText(
                f"{i18n.t('Draft-only mode')}: {status['reason']} "
                f"{i18n.t('No authorized WhatsApp provider is configured. Drafts are stored and never sent.')}"
            )
            self.send_btn.setEnabled(False)

    def _load_students(self) -> None:
        current = self.student_combo.currentData()
        self.student_combo.clear()
        try:
            self._students = student_service.search_students("", include_inactive=False)[:200]
        except Exception:  # noqa: BLE001 -- keep the widget usable if the DB is unavailable
            self._students = []
        for s in self._students:
            name = f"{s.first_name} {s.last_name or ''}".strip()
            self.student_combo.addItem(f"{s.student_code} — {name}", s.student_id)
        if current is not None:
            idx = self.student_combo.findData(current)
            if idx >= 0:
                self.student_combo.setCurrentIndex(idx)

    def refresh(self) -> None:
        self._load_students()
        self._refresh_provider_label()
        try:
            self._messages = whatsapp_service.list_messages(limit=200)
        except Exception as exc:  # noqa: BLE001 -- schema/DB error must not crash the window
            self._messages = []
            self.table.setRowCount(0)
            self.status_label.setText(str(exc))
            return
        self.table.setRowCount(len(self._messages))
        for idx, m in enumerate(self._messages):
            vals = [
                str(m["message_id"]), str(m.get("student_id") or ""), str(m.get("recipient_name") or ""),
                str(m.get("recipient_phone") or ""), str(m.get("template_kind") or ""),
                str(m.get("language") or ""), str(m.get("status") or ""),
                "OPT_IN" if m.get("consent_snapshot") else "UNKNOWN",
                str(m.get("approved_by") or ""), str(m.get("provider_message_id") or ""),
            ]
            for col, val in enumerate(vals):
                item = QTableWidgetItem(val)
                if col == 0:
                    item.setData(Qt.UserRole, m["message_id"])
                self.table.setItem(idx, col, item)
        if not self._messages:
            self.status_label.setText(i18n.t("No messages yet."))

    def _selected_id(self) -> int | None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._messages):
            return None
        return int(self._messages[row]["message_id"])

    # ------------------------------------------------------------------ actions
    def create_draft(self) -> None:
        student_id = self.student_combo.currentData()
        if student_id is None:
            QMessageBox.warning(self, i18n.t("WhatsApp"), i18n.t("Select a student first."))
            return
        template_kind = self.template_combo.currentData()
        language = self.lang_combo.currentData()
        context = self.context_input.text().strip() or None
        custom_body = context if template_kind == "GENERAL" else None
        try:
            res = whatsapp_service.create_draft(
                student_id=int(student_id),
                template_kind=template_kind,
                language=language,
                custom_body=custom_body,
                context=context if template_kind != "GENERAL" else None,
                created_by="desktop_operator",
            )
        except (whatsapp_service.WhatsAppError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("WhatsApp"), str(exc))
            return
        if res.get("duplicate"):
            self.status_label.setText(str(res.get("note") or i18n.t("Duplicate message prevented.")))
        else:
            self.status_label.setText(i18n.t("Draft saved (not sent)."))
        self.context_input.clear()
        self.refresh()

    def show_selected_body(self) -> None:
        mid = self._selected_id()
        if mid is None:
            return
        msg = whatsapp_service.get_message(mid)
        if msg is None:
            return
        self.body_box.setPlainText(
            f"#{msg['message_id']} [{msg['template_kind']}] {msg['language']} — {msg['status']}\n"
            f"{msg['recipient_name']} <{msg['recipient_phone']}>\n\n{msg['body']}"
        )

    def approve_selected(self) -> None:
        mid = self._selected_id()
        if mid is None:
            QMessageBox.information(self, i18n.t("WhatsApp"), i18n.t("Select a message first."))
            return
        if QMessageBox.question(
            self, i18n.t("Approve message"),
            i18n.t("Approve this message draft? Approval does not send it; you must then use 'Send via provider'."),
        ) != QMessageBox.Yes:
            return
        try:
            whatsapp_service.approve_message(mid, decided_by="desktop_operator")
        except (whatsapp_service.WhatsAppError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Approval failed"), str(exc))
            return
        self.status_label.setText(
            i18n.t("Message approved. Nothing is sent until you use 'Send via provider'.")
        )
        self.refresh()

    def reject_selected(self) -> None:
        mid = self._selected_id()
        if mid is None:
            return
        try:
            whatsapp_service.reject_message(mid, decided_by="desktop_operator")
        except (whatsapp_service.WhatsAppError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("WhatsApp"), str(exc))
            return
        self.refresh()

    def cancel_selected(self) -> None:
        mid = self._selected_id()
        if mid is None:
            return
        try:
            whatsapp_service.cancel_message(mid, decided_by="desktop_operator")
        except (whatsapp_service.WhatsAppError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("WhatsApp"), str(exc))
            return
        self.refresh()

    def send_selected(self) -> None:
        mid = self._selected_id()
        if mid is None:
            return
        if QMessageBox.question(
            self, i18n.t("Send via provider"),
            i18n.t("Attempt to send this approved message through the configured WhatsApp Business provider?"),
        ) != QMessageBox.Yes:
            return
        try:
            res = whatsapp_service.send_message(mid, decided_by="desktop_operator")
        except (whatsapp_service.WhatsAppError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("WhatsApp"), str(exc))
            return
        if res.get("sent"):
            self.status_label.setText(i18n.t("Message approved and submitted to the provider."))
        else:
            self.status_label.setText(
                f"{i18n.t('The message was NOT sent.')} {res.get('reason') or ''}"
            )
        self.refresh()

    def record_consent(self) -> None:
        phone = self.consent_phone.text().strip()
        status = self.consent_status.currentData()
        note = self.consent_note.text().strip() or None
        try:
            whatsapp_service.record_consent(None, phone, status, source="desktop_operator",
                                            notes=note, actor="desktop_operator")
        except (whatsapp_service.WhatsAppError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("Consent"), str(exc))
            return
        self.consent_phone.clear()
        self.consent_note.clear()
        self.status_label.setText(i18n.t("Consent recorded."))
        self.refresh()
