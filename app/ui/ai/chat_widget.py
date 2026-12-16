"""Native PySide6 AI chat widget with safe Markdown rendering, sources, and attachments."""
from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from app import i18n
from app.ai import conversation_service as conv
from app.ai.ai_security import sanitize_markdown_for_display


class ChatWidget(QWidget):
    """Main conversation area with input bar, attachments, voice shortcut and actions."""

    send_requested = Signal(str, list, bool)
    stop_requested = Signal()
    regenerate_requested = Signal()
    voice_requested = Signal()
    conversation_cleared = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._conversation_id: int | None = None
        self._attachments: list[str] = []
        self._last_assistant_text: str = ""
        self._is_busy = False

        root = QVBoxLayout(self)

        # Toolbar row above transcript
        bar = QHBoxLayout()
        self.model_indicator = QLabel()
        self.recording_indicator = QLabel()
        self.web_search_check = QCheckBox()
        self.copy_btn = QPushButton()
        self.copy_btn.clicked.connect(self.copy_last_response)
        self.regen_btn = QPushButton()
        self.regen_btn.clicked.connect(self.regenerate_requested.emit)
        self.clear_btn = QPushButton()
        self.clear_btn.clicked.connect(self.clear_conversation)
        bar.addWidget(self.model_indicator)
        bar.addStretch(1)
        bar.addWidget(self.recording_indicator)
        bar.addWidget(self.web_search_check)
        bar.addWidget(self.copy_btn)
        bar.addWidget(self.regen_btn)
        bar.addWidget(self.clear_btn)
        root.addLayout(bar)

        # Safe HTML/Markdown conversation display
        self.transcript = QTextBrowser()
        self.transcript.setOpenExternalLinks(True)
        root.addWidget(self.transcript, 1)

        # Attachment strip
        self.attachment_label = QLabel()
        self.attachment_label.setWordWrap(True)
        root.addWidget(self.attachment_label)

        # Progress / status line
        self.status_label = QLabel()
        root.addWidget(self.status_label)

        # Input area
        input_row = QHBoxLayout()
        self.input_box = QPlainTextEdit()
        self.input_box.setMaximumHeight(95)
        input_row.addWidget(self.input_box, 1)

        btns = QVBoxLayout()
        row1 = QHBoxLayout()
        self.attach_btn = QPushButton()
        self.attach_btn.clicked.connect(self.add_attachment)
        self.mic_btn = QPushButton()
        self.mic_btn.clicked.connect(self.voice_requested.emit)
        row1.addWidget(self.attach_btn)
        row1.addWidget(self.mic_btn)
        row2 = QHBoxLayout()
        self.stop_btn = QPushButton()
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_requested.emit)
        self.send_btn = QPushButton()
        self.send_btn.clicked.connect(self.submit_message)
        row2.addWidget(self.stop_btn)
        row2.addWidget(self.send_btn)
        btns.addLayout(row1)
        btns.addLayout(row2)
        input_row.addLayout(btns)
        root.addLayout(input_row)

        self.retranslate()

    def retranslate(self) -> None:
        self.web_search_check.setText(i18n.t("Include web search"))
        self.copy_btn.setText(i18n.t("Copy response"))
        self.regen_btn.setText(i18n.t("Regenerate"))
        self.clear_btn.setText(i18n.t("Clear chat"))
        self.attach_btn.setText(i18n.t("Attach file"))
        self.mic_btn.setText(i18n.t("Microphone"))
        self.stop_btn.setText(i18n.t("Stop"))
        self.send_btn.setText(i18n.t("Send"))
        self.input_box.setPlaceholderText(i18n.t("Ask the Adeeb AI Assistant…"))
        self._update_attachment_label()

    def set_model_label(self, text: str) -> None:
        self.model_indicator.setText(text)

    def set_recording_status(self, text: str) -> None:
        self.recording_indicator.setText(text)

    def set_busy(self, busy: bool, status: str = "") -> None:
        self._is_busy = busy
        self.send_btn.setEnabled(not busy)
        self.regen_btn.setEnabled(not busy)
        self.stop_btn.setEnabled(busy)
        self.status_label.setText(status)

    def set_conversation(self, conversation_id: int) -> None:
        self._conversation_id = conversation_id
        self.render_messages(conv.get_messages(conversation_id))

    def render_messages(self, messages: list[dict[str, Any]]) -> None:
        parts: list[str] = []
        self._last_assistant_text = ""
        for msg in messages:
            role = msg.get("role", "assistant")
            content = str(msg.get("content", ""))
            sources = msg.get("sources") or []
            if role == "user":
                title = html.escape(i18n.t("You"))
                bg = "rgba(47,93,138,0.16)"
            elif role == "error":
                title = html.escape(i18n.t("Error"))
                bg = "rgba(196,69,54,0.18)"
            else:
                title = html.escape(i18n.t("AI Assistant"))
                bg = "rgba(128,128,128,0.11)"
                self._last_assistant_text = content
            body_html = sanitize_markdown_for_display(content)
            source_html = ""
            if sources:
                links = []
                for src in sources:
                    url = html.escape(str(src.get("url", "")), quote=True)
                    label = html.escape(str(src.get("title") or url))
                    if url.startswith(("http://", "https://")):
                        links.append(f'<li><a href="{url}">{label}</a></li>')
                if links:
                    source_html = (
                        f'<div style="margin-top:6px;font-size:12px;">'
                        f'<strong>{html.escape(i18n.t("Sources"))}:</strong><ul>{"".join(links)}</ul></div>'
                    )
            ts = html.escape(str(msg.get("created_at", "")))
            parts.append(
                f'<div style="background:{bg};border-radius:6px;padding:8px 10px;margin:8px 0;">'
                f'<div style="font-size:12px;margin-bottom:4px;"><strong>{title}</strong> '
                f'<span style="opacity:0.65;">{ts}</span></div>'
                f'<div>{body_html}</div>{source_html}</div>'
            )
        if not parts:
            parts.append(f'<p style="opacity:0.7;">{html.escape(i18n.t("Start a new conversation below."))}</p>')
        self.transcript.setHtml("".join(parts))
        bar = self.transcript.verticalScrollBar()
        bar.setValue(bar.maximum())

    def append_streaming_notice(self, text: str) -> None:
        self.status_label.setText(text)

    def add_attachment(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            i18n.t("Attach file"),
            "",
            "Text files (*.txt *.md *.csv *.json *.log)",
        )
        for p in paths:
            if p not in self._attachments:
                self._attachments.append(p)
        self._update_attachment_label()

    def _update_attachment_label(self) -> None:
        if not self._attachments:
            self.attachment_label.setText("")
            return
        names = ", ".join(Path(p).name for p in self._attachments)
        self.attachment_label.setText(f"{i18n.t('Attachments')}: {names}")

    def submit_message(self) -> None:
        text = self.input_box.toPlainText().strip()
        if not text or self._is_busy:
            return
        attachments = list(self._attachments)
        self._attachments.clear()
        self._update_attachment_label()
        self.input_box.clear()
        self.send_requested.emit(text, attachments, self.web_search_check.isChecked())

    def set_web_search_checked(self, checked: bool) -> None:
        self.web_search_check.setChecked(checked)

    def copy_last_response(self) -> None:
        if self._last_assistant_text:
            QApplication.clipboard().setText(self._last_assistant_text)
            self.status_label.setText(i18n.t("Response copied."))

    def clear_conversation(self) -> None:
        if self._conversation_id is None:
            return
        if QMessageBox.question(
            self, i18n.t("Clear chat"),
            i18n.t("Clear all messages in this conversation?"),
        ) == QMessageBox.Yes:
            conv.clear_conversation(self._conversation_id)
            self.render_messages([])
            self.conversation_cleared.emit()
