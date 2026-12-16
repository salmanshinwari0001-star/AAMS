"""Human approval dialog showing structured preview before any write executes."""
from __future__ import annotations

import json
from typing import Any

from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from app import i18n


class ApprovalDialog(QDialog):
    """Review a pending AI write action and approve or reject it explicitly."""

    def __init__(self, approval: dict[str, Any], parent=None):
        super().__init__(parent)
        self.approval = approval
        self.decision: str | None = None
        self.setMinimumWidth(560)
        self.setWindowTitle(i18n.t("Review AI action approval"))

        root = QVBoxLayout(self)
        form = QFormLayout()
        form.addRow(i18n.t("Approval ID"), QLabel(str(approval.get("approval_id", ""))))
        form.addRow(i18n.t("Tool"), QLabel(str(approval.get("tool_name", ""))))
        form.addRow(i18n.t("Module"), QLabel(str(approval.get("module", ""))))
        perm = approval.get("permission", "write")
        perm_label = i18n.t("Administrator authorization required") if perm == "admin_write" else i18n.t("Human approval required")
        form.addRow(i18n.t("Permission"), QLabel(perm_label))
        root.addLayout(form)

        preview_label = QLabel(i18n.t("Structured preview"))
        root.addWidget(preview_label)
        self.preview_box = QPlainTextEdit()
        self.preview_box.setReadOnly(True)
        args_pretty = json.dumps(approval.get("args", {}), ensure_ascii=False, indent=2)
        self.preview_box.setPlainText(f"{approval.get('preview_text', '')}\n\n{args_pretty}")
        self.preview_box.setMinimumHeight(180)
        root.addWidget(self.preview_box)

        self.note_input = QLineEdit()
        self.note_input.setPlaceholderText(i18n.t("Optional approval or rejection note"))
        note_form = QFormLayout()
        note_form.addRow(i18n.t("Note"), self.note_input)

        self.admin_user_input: QLineEdit | None = None
        self.admin_pass_input: QLineEdit | None = None
        if perm == "admin_write":
            self.admin_user_input = QLineEdit()
            self.admin_pass_input = QLineEdit()
            self.admin_pass_input.setEchoMode(QLineEdit.Password)
            note_form.addRow(i18n.t("Administrator username"), self.admin_user_input)
            note_form.addRow(i18n.t("Administrator password"), self.admin_pass_input)
        root.addLayout(note_form)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.reject_button = QPushButton(i18n.t("Reject"))
        self.reject_button.clicked.connect(self._reject)
        self.approve_button = QPushButton(i18n.t("Approve and execute"))
        self.approve_button.clicked.connect(self._approve)
        self.cancel_button = QPushButton(i18n.t("Cancel"))
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.reject_button)
        buttons.addWidget(self.approve_button)
        buttons.addWidget(self.cancel_button)
        root.addLayout(buttons)

    def _approve(self) -> None:
        self.decision = "approve"
        self.accept()

    def _reject(self) -> None:
        self.decision = "reject"
        self.accept()

    def result_payload(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "note": self.note_input.text().strip(),
            "admin_username": self.admin_user_input.text().strip() if self.admin_user_input else None,
            "admin_password": self.admin_pass_input.text() if self.admin_pass_input else None,
        }
