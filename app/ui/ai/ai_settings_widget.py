"""Complete AI Settings widget storing config and optional API keys outside Git."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app import i18n
from app.ai import model_config as mc
from app.ui.ai.workers import TaskWorker


class AISettingsWidget(QWidget):
    """Configure model provider, endpoints, API key, web search, STT/TTS and defaults."""

    settings_saved = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker: TaskWorker | None = None
        root = QVBoxLayout(self)
        form = QFormLayout()

        self.provider_combo = QComboBox()
        for val in ("ollama", "openai_compatible", "huggingface", "none"):
            self.provider_combo.addItem(val, val)
        self.model_id_in = QLineEdit()
        self.ollama_host_in = QLineEdit()
        self.remote_base_in = QLineEdit()
        self.api_key_in = QLineEdit()
        self.api_key_in.setEchoMode(QLineEdit.Password)
        self.api_key_status = QLabel()

        self.temp_spin = QDoubleSpinBox()
        self.temp_spin.setRange(0.0, 2.0)
        self.temp_spin.setSingleStep(0.1)
        self.max_tokens_spin = QSpinBox()
        self.max_tokens_spin.setRange(64, 16384)
        self.max_steps_spin = QSpinBox()
        self.max_steps_spin.setRange(1, 20)
        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(5, 300)

        self.web_enabled_check = QCheckBox()
        self.web_provider_combo = QComboBox()
        self.web_provider_combo.addItem("duckduckgo", "duckduckgo")
        self.web_provider_combo.addItem("custom_json", "custom_json")
        self.web_endpoint_in = QLineEdit()

        self.stt_dir_in = QLineEdit()
        stt_row = QHBoxLayout()
        stt_row.addWidget(self.stt_dir_in, 1)
        self.browse_stt_btn = QPushButton()
        self.browse_stt_btn.clicked.connect(self.browse_stt_folder)
        stt_row.addWidget(self.browse_stt_btn)

        self.stt_lang_combo = QComboBox()
        for code, name in (("ps", "پښتو"), ("fa", "دري"), ("en", "English")):
            self.stt_lang_combo.addItem(name, code)
        self.tts_engine_combo = QComboBox()
        for val in ("auto", "pyttsx3", "windows_sapi", "disabled"):
            self.tts_engine_combo.addItem(val, val)
        self.tts_rate_spin = QSpinBox()
        self.tts_rate_spin.setRange(80, 300)
        self.write_prop_check = QCheckBox()

        # --- Phase 5: privacy approval, WhatsApp integration, retention ---
        self.privacy_check = QCheckBox()
        self.whatsapp_provider_combo = QComboBox()
        for val in ("draft_only", "meta_cloud"):
            self.whatsapp_provider_combo.addItem(val, val)
        self.whatsapp_phone_id_in = QLineEdit()
        self.whatsapp_token_in = QLineEdit()
        self.whatsapp_token_in.setEchoMode(QLineEdit.Password)
        self.whatsapp_token_status = QLabel()
        self.whatsapp_sender_in = QLineEdit()
        self.whatsapp_enabled_check = QCheckBox()
        self.conv_retention_spin = QSpinBox()
        self.conv_retention_spin.setRange(1, 3650)
        self.audit_retention_spin = QSpinBox()
        self.audit_retention_spin.setRange(30, 3650)
        self.purge_btn = QPushButton()
        self.purge_btn.clicked.connect(self.purge_history)

        self.labels: dict[str, QLabel] = {}
        rows = [
            ("Model provider", self.provider_combo),
            ("Model ID", self.model_id_in),
            ("Ollama host (loopback)", self.ollama_host_in),
            ("Remote API endpoint", self.remote_base_in),
            ("API key (stored outside Git)", self.api_key_in),
            ("Saved key status", self.api_key_status),
            ("Temperature", self.temp_spin),
            ("Max tokens", self.max_tokens_spin),
            ("Max agent steps", self.max_steps_spin),
            ("Timeout (seconds)", self.timeout_spin),
            ("Web search provider", self.web_provider_combo),
            ("Custom search endpoint", self.web_endpoint_in),
            ("Whisper model folder", stt_row),
            ("Speech language", self.stt_lang_combo),
            ("TTS engine", self.tts_engine_combo),
            ("TTS rate", self.tts_rate_spin),
            ("WhatsApp Business provider", self.whatsapp_provider_combo),
            ("WhatsApp phone number ID", self.whatsapp_phone_id_in),
            ("WhatsApp access token", self.whatsapp_token_in),
            ("WhatsApp token status", self.whatsapp_token_status),
            ("WhatsApp sender label", self.whatsapp_sender_in),
            ("Conversation retention (days)", self.conv_retention_spin),
            ("Audit retention (days)", self.audit_retention_spin),
        ]
        for key, widget in rows:
            lbl = QLabel()
            self.labels[key] = lbl
            if isinstance(widget, QHBoxLayout):
                form.addRow(lbl, widget)
            else:
                form.addRow(lbl, widget)
        form.addRow("", self.web_enabled_check)
        form.addRow("", self.write_prop_check)
        form.addRow("", self.privacy_check)
        form.addRow("", self.whatsapp_enabled_check)
        root.addLayout(form)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        btns = QHBoxLayout()
        self.save_btn = QPushButton()
        self.save_btn.clicked.connect(self.save_settings)
        self.test_btn = QPushButton()
        self.test_btn.clicked.connect(self.test_connection)
        self.reset_btn = QPushButton()
        self.reset_btn.clicked.connect(self.reset_defaults)
        for btn in (self.save_btn, self.test_btn, self.reset_btn, self.purge_btn):
            btns.addWidget(btn)
        btns.addStretch(1)
        root.addLayout(btns)
        root.addStretch(1)

        self.retranslate()
        self.load_from_disk()

    def retranslate(self) -> None:
        for key, lbl in self.labels.items():
            lbl.setText(i18n.t(key))
        self.web_enabled_check.setText(i18n.t("Enable online web search"))
        self.write_prop_check.setText(i18n.t("Allow AI write proposals (always require approval)"))
        self.privacy_check.setText(i18n.t("Allow data sharing with external AI provider"))
        self.whatsapp_enabled_check.setText(i18n.t("Enable WhatsApp provider"))
        self.purge_btn.setText(i18n.t("Purge expired history"))
        self.browse_stt_btn.setText(i18n.t("Browse…"))
        self.save_btn.setText(i18n.t("Save settings"))
        self.test_btn.setText(i18n.t("Test connection"))
        self.reset_btn.setText(i18n.t("Reset defaults"))

    def load_from_disk(self) -> None:
        cfg = mc.load_ai_settings()
        self.provider_combo.setCurrentIndex(max(0, self.provider_combo.findData(cfg.provider)))
        self.model_id_in.setText(cfg.model_id)
        self.ollama_host_in.setText(cfg.ollama_host)
        self.remote_base_in.setText(cfg.remote_api_base)
        self.temp_spin.setValue(cfg.temperature)
        self.max_tokens_spin.setValue(cfg.max_tokens)
        self.max_steps_spin.setValue(cfg.max_steps)
        self.timeout_spin.setValue(cfg.timeout_seconds)
        self.web_enabled_check.setChecked(cfg.web_search_enabled)
        self.web_provider_combo.setCurrentIndex(max(0, self.web_provider_combo.findData(cfg.web_search_provider)))
        self.web_endpoint_in.setText(cfg.web_search_endpoint)
        self.stt_dir_in.setText(cfg.stt_model_dir)
        self.stt_lang_combo.setCurrentIndex(max(0, self.stt_lang_combo.findData(cfg.stt_language)))
        self.tts_engine_combo.setCurrentIndex(max(0, self.tts_engine_combo.findData(cfg.tts_engine)))
        self.tts_rate_spin.setValue(cfg.tts_rate)
        self.write_prop_check.setChecked(cfg.allow_write_proposals)
        key = mc.get_api_key(cfg)
        self.api_key_status.setText(mc.mask_secret(key) or i18n.t("Not configured"))
        self.api_key_in.clear()
        self.privacy_check.setChecked(bool(cfg.external_provider_approved))
        self.whatsapp_provider_combo.setCurrentIndex(
            max(0, self.whatsapp_provider_combo.findData(cfg.whatsapp_provider))
        )
        self.whatsapp_phone_id_in.setText(cfg.whatsapp_phone_number_id)
        self.whatsapp_sender_in.setText(cfg.whatsapp_sender_label)
        self.whatsapp_enabled_check.setChecked(bool(cfg.whatsapp_enabled))
        wa_token = mc.get_whatsapp_token(cfg)
        self.whatsapp_token_status.setText(mc.mask_secret(wa_token) or i18n.t("Not configured"))
        self.whatsapp_token_in.clear()
        self.conv_retention_spin.setValue(int(cfg.ai_conversation_retention_days))
        self.audit_retention_spin.setValue(int(cfg.ai_audit_retention_days))

    def browse_stt_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, i18n.t("Choose local Whisper model folder"))
        if folder:
            self.stt_dir_in.setText(folder)

    def _collect(self) -> mc.AISettings:
        return mc.AISettings(
            provider=self.provider_combo.currentData(),
            model_id=self.model_id_in.text().strip(),
            ollama_host=self.ollama_host_in.text().strip(),
            remote_api_base=self.remote_base_in.text().strip(),
            temperature=self.temp_spin.value(),
            max_tokens=self.max_tokens_spin.value(),
            max_steps=self.max_steps_spin.value(),
            timeout_seconds=self.timeout_spin.value(),
            web_search_enabled=self.web_enabled_check.isChecked(),
            web_search_provider=self.web_provider_combo.currentData(),
            web_search_endpoint=self.web_endpoint_in.text().strip(),
            stt_model_dir=self.stt_dir_in.text().strip(),
            stt_language=self.stt_lang_combo.currentData(),
            tts_engine=self.tts_engine_combo.currentData(),
            tts_rate=self.tts_rate_spin.value(),
            ui_language=i18n.get_language(),
            allow_write_proposals=self.write_prop_check.isChecked(),
            external_provider_approved=self.privacy_check.isChecked(),
            whatsapp_provider=self.whatsapp_provider_combo.currentData(),
            whatsapp_phone_number_id=self.whatsapp_phone_id_in.text().strip(),
            whatsapp_sender_label=self.whatsapp_sender_in.text().strip(),
            whatsapp_enabled=self.whatsapp_enabled_check.isChecked(),
            ai_conversation_retention_days=self.conv_retention_spin.value(),
            ai_audit_retention_days=self.audit_retention_spin.value(),
        )

    def save_settings(self) -> None:
        try:
            cfg = self._collect()
            mc.save_ai_settings(cfg)
            entered_key = self.api_key_in.text().strip()
            if entered_key:
                mc.save_api_key(cfg.provider, entered_key)
            entered_wa_token = self.whatsapp_token_in.text().strip()
            if entered_wa_token:
                mc.save_whatsapp_token(cfg.whatsapp_provider, entered_wa_token)
            self.load_from_disk()
            self.status_label.setText(i18n.t("AI settings saved."))
            self.settings_saved.emit()
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def test_connection(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        try:
            cfg = self._collect()
        except ValueError as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
            return
        self.status_label.setText(i18n.t("Checking model availability…"))
        self._worker = TaskWorker(mc.check_model_availability, cfg, parent=self)
        self._worker.succeeded.connect(lambda res: self.status_label.setText(res["message"]))
        self._worker.failed.connect(lambda err: self.status_label.setText(err))
        self._worker.start()

    def purge_history(self) -> None:
        """Delete expired AI conversation/tool-activity rows (approval/audit rows are kept)."""
        if QMessageBox.question(
            self, i18n.t("Purge expired history"),
            i18n.t("Delete AI conversation history and tool activity older than the retention "
                   "window? Approval and audit records are never deleted."),
        ) != QMessageBox.Yes:
            return
        try:
            from app.ai import conversation_service as conv

            result = conv.purge_expired_history(
                conversation_days=self.conv_retention_spin.value(),
                activity_days=self.audit_retention_spin.value(),
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))
            return
        self.status_label.setText(
            i18n.t("Purged expired AI history.")
            + f" conversations={result.get('conversations', 0)} messages={result.get('messages', 0)} "
              f"activity={result.get('tool_activity', 0)}"
        )

    def reset_defaults(self) -> None:
        if QMessageBox.question(
            self, i18n.t("Reset defaults"),
            i18n.t("Reset AI settings to default values?"),
        ) == QMessageBox.Yes:
            mc.reset_ai_settings()
            self.load_from_disk()
            self.status_label.setText(i18n.t("Defaults restored."))
            self.settings_saved.emit()
