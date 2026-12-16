"""Native PySide6 Voice Assistant widget reusing ``app.voice_service`` and Pydantic."""
from __future__ import annotations

from datetime import date
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import course_service, i18n
from app.ai import conversation_service as conv
from app.ai import voice_input
from app.ai.model_config import load_ai_settings
from app.ai.voice_output import LocalSpeechOutput
from app.ui.ai.workers import TaskWorker


class VoiceWidget(QWidget):
    """Record/import audio, transcribe locally, review student draft, TTS playback and history."""

    recording_status_changed = Signal(str)
    transcript_to_chat = Signal(str)

    HISTORY_HEADERS = ("ID", "Mode", "Language", "Status", "Preview", "Time")
    DUP_HEADERS = ("Code", "First name", "Father name", "Phone", "Status")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tts = LocalSpeechOutput()
        self._worker: TaskWorker | None = None
        self._active_session_id: int | None = None
        self._active_extraction_id: int | None = None
        self._programs: list[Any] = []

        root = QVBoxLayout(self)

        # Controls group
        self.capture_group = QGroupBox()
        cap_layout = QVBoxLayout(self.capture_group)
        row = QHBoxLayout()
        self.lang_label = QLabel()
        self.lang_combo = QComboBox()
        for code, label in (("ps", "پښتو"), ("fa", "دري"), ("en", "English")):
            self.lang_combo.addItem(label, code)
        self.dur_label = QLabel()
        self.duration_spin = QSpinBox()
        self.duration_spin.setRange(1, 180)
        self.duration_spin.setValue(15)
        self.record_btn = QPushButton()
        self.record_btn.clicked.connect(self.start_recording)
        self.import_btn = QPushButton()
        self.import_btn.clicked.connect(self.import_audio)
        self.transcribe_btn = QPushButton()
        self.transcribe_btn.clicked.connect(self.transcribe_active)
        self.extract_btn = QPushButton()
        self.extract_btn.clicked.connect(self.extract_active_draft)
        self.send_chat_btn = QPushButton()
        self.send_chat_btn.clicked.connect(self.send_transcript_to_chat)
        row.addWidget(self.lang_label)
        row.addWidget(self.lang_combo)
        row.addWidget(self.dur_label)
        row.addWidget(self.duration_spin)
        row.addWidget(self.record_btn)
        row.addWidget(self.import_btn)
        row.addWidget(self.transcribe_btn)
        row.addWidget(self.extract_btn)
        row.addWidget(self.send_chat_btn)
        cap_layout.addLayout(row)

        self.status_label = QLabel()
        cap_layout.addWidget(self.status_label)
        self.transcript_box = QPlainTextEdit()
        self.transcript_box.setMaximumHeight(90)
        cap_layout.addWidget(self.transcript_box)
        root.addWidget(self.capture_group)

        # Structured student draft review form (never auto-saves!)
        self.review_group = QGroupBox()
        rev_layout = QVBoxLayout(self.review_group)
        form = QFormLayout()
        self.first_name_in = QLineEdit()
        self.last_name_in = QLineEdit()
        self.father_name_in = QLineEdit()
        self.phone_in = QLineEdit()
        self.admission_in = QLineEdit(date.today().isoformat())
        self.guardian_name_in = QLineEdit()
        self.guardian_phone_in = QLineEdit()
        self.program_combo = QComboBox()
        self.dup_confirm_check = QCheckBox()
        self.field_labels = {}
        for key, widget in (
            ("First name", self.first_name_in),
            ("Last name", self.last_name_in),
            ("Father name", self.father_name_in),
            ("Phone", self.phone_in),
            ("Admission date", self.admission_in),
            ("Guardian name", self.guardian_name_in),
            ("Guardian phone", self.guardian_phone_in),
            ("Program", self.program_combo),
        ):
            lbl = QLabel()
            self.field_labels[key] = lbl
            form.addRow(lbl, widget)
        rev_layout.addLayout(form)
        rev_layout.addWidget(self.dup_confirm_check)

        self.dup_table = QTableWidget(0, len(self.DUP_HEADERS))
        self.dup_table.setMaximumHeight(95)
        self.dup_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.dup_table.horizontalHeader().setStretchLastSection(True)
        rev_layout.addWidget(self.dup_table)

        act = QHBoxLayout()
        self.validate_btn = QPushButton()
        self.validate_btn.clicked.connect(self.validate_draft)
        self.approve_btn = QPushButton()
        self.approve_btn.clicked.connect(self.approve_draft)
        self.reject_btn = QPushButton()
        self.reject_btn.clicked.connect(self.reject_draft)
        act.addWidget(self.validate_btn)
        act.addWidget(self.approve_btn)
        act.addWidget(self.reject_btn)
        act.addStretch(1)
        rev_layout.addLayout(act)
        root.addWidget(self.review_group)

        # Text-to-speech controls
        self.tts_group = QGroupBox()
        tts_layout = QHBoxLayout(self.tts_group)
        self.tts_input = QLineEdit()
        self.speak_btn = QPushButton()
        self.speak_btn.clicked.connect(self.speak_text)
        self.stop_tts_btn = QPushButton()
        self.stop_tts_btn.clicked.connect(self._tts.stop)
        tts_layout.addWidget(self.tts_input, 1)
        tts_layout.addWidget(self.speak_btn)
        tts_layout.addWidget(self.stop_tts_btn)
        root.addWidget(self.tts_group)

        # Voice history
        self.history_table = QTableWidget(0, len(self.HISTORY_HEADERS))
        self.history_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.history_table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.history_table, 1)

        self.retranslate()
        self.refresh()

    def retranslate(self) -> None:
        self.capture_group.setTitle(i18n.t("Voice recording and transcription"))
        self.lang_label.setText(i18n.t("Language"))
        self.dur_label.setText(i18n.t("Seconds"))
        self.record_btn.setText(i18n.t("Record"))
        self.import_btn.setText(i18n.t("Import audio"))
        self.transcribe_btn.setText(i18n.t("Transcribe"))
        self.extract_btn.setText(i18n.t("Extract student draft"))
        self.send_chat_btn.setText(i18n.t("Send transcript to chat"))
        self.transcript_box.setPlaceholderText(i18n.t("Transcript appears here (always treated as untrusted data)."))
        self.review_group.setTitle(i18n.t("Draft preview (never auto-saved)"))
        for key, lbl in self.field_labels.items():
            lbl.setText(i18n.t(key))
        self.dup_confirm_check.setText(i18n.t("I reviewed possible duplicate records and confirm saving"))
        self.validate_btn.setText(i18n.t("Validate preview"))
        self.approve_btn.setText(i18n.t("Confirm & save student"))
        self.reject_btn.setText(i18n.t("Reject draft"))
        self.tts_group.setTitle(i18n.t("Text-to-speech output"))
        self.tts_input.setPlaceholderText(i18n.t("Enter text to read aloud locally…"))
        self.speak_btn.setText(i18n.t("Speak"))
        self.stop_tts_btn.setText(i18n.t("Stop"))
        self.dup_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.DUP_HEADERS])
        self.history_table.setHorizontalHeaderLabels([i18n.t(h) for h in self.HISTORY_HEADERS])

    def refresh(self) -> None:
        self._load_programs()
        rows = conv.list_voice_history()
        self.history_table.setRowCount(len(rows))
        for idx, row in enumerate(rows):
            vals = [
                str(row.get("history_id", "")),
                str(row.get("mode", "")),
                str(row.get("language", "")),
                str(row.get("status", "")),
                str(row.get("preview_text", "") or ""),
                str(row.get("created_at", "")),
            ]
            for col, val in enumerate(vals):
                self.history_table.setItem(idx, col, QTableWidgetItem(val))

    def _load_programs(self) -> None:
        current = self.program_combo.currentData()
        self.program_combo.clear()
        from sqlalchemy.exc import SQLAlchemyError

        try:
            self._programs = course_service.list_programs(include_inactive=False)
        except (SQLAlchemyError, OSError):
            self._programs = []
        for prog in self._programs:
            self.program_combo.addItem(prog.program_name, prog.program_id)
        if current is not None:
            idx = self.program_combo.findData(current)
            if idx >= 0:
                self.program_combo.setCurrentIndex(idx)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        for btn in (self.record_btn, self.import_btn, self.transcribe_btn, self.extract_btn):
            btn.setEnabled(not busy)
        self.status_label.setText(text)
        self.recording_status_changed.emit(text)

    def _run_bg(self, fn, *args, on_ok, label: str) -> None:
        if self._worker and self._worker.isRunning():
            return
        self._set_busy(True, label)
        self._worker = TaskWorker(fn, *args, parent=self)
        self._worker.succeeded.connect(lambda res: (self._set_busy(False, ""), on_ok(res), self.refresh()))
        self._worker.failed.connect(lambda err: (self._set_busy(False, err), QMessageBox.warning(self, i18n.t("Voice Assistant"), err), self.refresh()))
        self._worker.start()

    def start_recording(self) -> None:
        lang = self.lang_combo.currentData()
        dur = self.duration_spin.value()

        def _done(session_id: int):
            self._active_session_id = session_id
            self.status_label.setText(i18n.t("Recorded voice session #{id}.").format(id=session_id))

        self._run_bg(
            voice_input.record_audio, dur, lang,
            on_ok=_done, label=i18n.t("Recording…"),
        )

    def import_audio(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, i18n.t("Import audio"), "",
            "Audio (*.wav *.mp3 *.m4a *.ogg *.flac *.webm)",
        )
        if not path:
            return
        lang = self.lang_combo.currentData()
        try:
            session_id = voice_input.import_audio_file(path, language=lang)
            self._active_session_id = session_id
            self.status_label.setText(i18n.t("Imported voice session #{id}.").format(id=session_id))
            self.refresh()
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, i18n.t("Voice Assistant"), str(exc))

    def transcribe_active(self) -> None:
        if self._active_session_id is None:
            QMessageBox.information(self, i18n.t("Voice Assistant"), i18n.t("Record or import audio first."))
            return
        cfg = load_ai_settings()
        lang = self.lang_combo.currentData()

        def _done(result: dict[str, Any]):
            self.transcript_box.setPlainText(result["transcript"])
            if result.get("injection_warnings"):
                self.status_label.setText(
                    i18n.t("Security warning: transcript flagged for review.")
                )

        self._run_bg(
            voice_input.transcribe_audio_session, self._active_session_id, cfg.stt_model_dir, lang,
            on_ok=_done, label=i18n.t("Transcribing locally…"),
        )

    def extract_active_draft(self) -> None:
        if self._active_session_id is None:
            QMessageBox.information(self, i18n.t("Voice Assistant"), i18n.t("Transcribe an audio session first."))
            return
        cfg = load_ai_settings()

        def _done(summary: dict[str, Any]):
            self._active_extraction_id = summary["extraction_id"]
            draft = summary["draft"]
            self.first_name_in.setText(draft.get("first_name") or "")
            self.last_name_in.setText(draft.get("last_name") or "")
            self.father_name_in.setText(draft.get("father_name") or "")
            self.phone_in.setText(draft.get("phone") or "")
            self.admission_in.setText(draft.get("admission_date") or date.today().isoformat())
            self.guardian_name_in.setText(draft.get("guardian_name") or "")
            self.guardian_phone_in.setText(draft.get("guardian_phone") or "")
            self._show_duplicates(summary.get("duplicates", []))
            self._highlight_missing(summary.get("missing_fields", []))

        self._run_bg(
            voice_input.extract_and_validate_draft, self._active_session_id, cfg.model_id, cfg.ollama_host,
            on_ok=_done, label=i18n.t("Extracting structured draft…"),
        )

    def send_transcript_to_chat(self) -> None:
        text = self.transcript_box.toPlainText().strip()
        if not text:
            return
        safety = voice_input.assess_transcript_safety(text)
        if not safety["safe_for_data_entry"]:
            QMessageBox.warning(self, i18n.t("Security warning"), safety["blocked_reason"] or "")
            return
        self.transcript_to_chat.emit(text)

    def _collect_draft_values(self) -> dict[str, Any]:
        return {
            "first_name": self.first_name_in.text().strip() or None,
            "last_name": self.last_name_in.text().strip() or None,
            "father_name": self.father_name_in.text().strip() or None,
            "phone": self.phone_in.text().strip() or None,
            "admission_date": self.admission_in.text().strip() or None,
            "guardian_name": self.guardian_name_in.text().strip() or None,
            "guardian_phone": self.guardian_phone_in.text().strip() or None,
        }

    def _highlight_missing(self, missing: list[str]) -> None:
        mapping = {
            "first_name": self.first_name_in,
            "father_name": self.father_name_in,
            "admission_date": self.admission_in,
        }
        for key, widget in mapping.items():
            widget.setStyleSheet("border: 2px solid #d9534f;" if key in missing else "")

    def _show_duplicates(self, dups: list[dict[str, Any]]) -> None:
        self.dup_table.setRowCount(len(dups))
        for idx, d in enumerate(dups):
            vals = [d.get("student_code", ""), d.get("first_name", ""), d.get("father_name", ""), d.get("phone") or "", d.get("status", "")]
            for col, val in enumerate(vals):
                self.dup_table.setItem(idx, col, QTableWidgetItem(str(val)))

    def validate_draft(self) -> None:
        try:
            summary = voice_input.validate_manual_draft_payload(self._collect_draft_values())
            self._show_duplicates(summary["duplicates"])
            self._highlight_missing(summary["missing_fields"])
            if summary["ready_to_approve"]:
                self.status_label.setText(i18n.t("Draft looks valid. Ready for confirmation."))
            else:
                issues = ", ".join(summary["missing_fields"] + summary["validation_errors"])
                self.status_label.setText(issues)
        except ValueError as exc:
            QMessageBox.warning(self, i18n.t("Validation failed"), str(exc))

    def approve_draft(self) -> None:
        if self._active_extraction_id is None:
            QMessageBox.information(self, i18n.t("Voice Assistant"), i18n.t("Extract a pending draft first."))
            return
        program_id = self.program_combo.currentData()
        if program_id is None:
            QMessageBox.warning(self, i18n.t("Voice Assistant"), i18n.t("Select an active Program first."))
            return
        vals = self._collect_draft_values()
        student_vals = {
            k: vals[k]
            for k in ("first_name", "last_name", "father_name", "phone", "admission_date")
            if vals.get(k) is not None
        }
        try:
            _sid, code = voice_input.approve_reviewed_student(
                self._active_extraction_id,
                student_vals,
                int(program_id),
                vals.get("admission_date") or date.today().isoformat(),
                guardian_name=vals.get("guardian_name"),
                guardian_phone=vals.get("guardian_phone"),
                confirm_possible_duplicate=self.dup_confirm_check.isChecked(),
            )
            self._active_extraction_id = None
            QMessageBox.information(
                self, i18n.t("Voice Assistant"),
                i18n.t("Saved student {code} after human confirmation.").format(code=code),
            )
            self.refresh()
        except (ValueError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, i18n.t("Cannot complete action"), str(exc))

    def reject_draft(self) -> None:
        if self._active_extraction_id is None:
            return
        try:
            voice_input.reject_pending_extraction(self._active_extraction_id)
            self._active_extraction_id = None
            self.status_label.setText(i18n.t("Draft rejected."))
            self.refresh()
        except ValueError as exc:
            QMessageBox.warning(self, i18n.t("Voice Assistant"), str(exc))

    def speak_text(self) -> None:
        text = self.tts_input.text().strip() or self.transcript_box.toPlainText().strip()
        if not text:
            return
        cfg = load_ai_settings()
        self._run_bg(
            lambda: self._tts.speak(
                text, engine_choice=cfg.tts_engine, language=cfg.stt_language,
                voice=cfg.tts_voice, rate=cfg.tts_rate,
            ),
            on_ok=lambda _r: self.status_label.setText(i18n.t("Speech playback finished.")),
            label=i18n.t("Speaking…"),
        )
