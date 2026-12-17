"""Opaque QR Student Card issuance, preview, export and duplicate-safe attendance scanner."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app import i18n, qr_service, qr_utils
from app.database import SessionLocal
from app.models import Student
from app.ui import theme


class QrCardWindow(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle(i18n.t("QR student card"))
        self.resize(720, 560)
        self._build()
        theme.apply_window_theme(self)
        self._load_students()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.student_combo = QComboBox()
        self.issue_btn = QPushButton(i18n.t("Show / issue QR card"))
        self.issue_btn.clicked.connect(self._show_card)
        self.rotate_btn = QPushButton(i18n.t("Rotate token"))
        self.rotate_btn.clicked.connect(lambda: self._show_card(rotate=True))
        self.revoke_btn = QPushButton(i18n.t("Revoke card"))
        self.revoke_btn.clicked.connect(self._revoke)
        for w in (self.student_combo, self.issue_btn, self.rotate_btn, self.revoke_btn):
            top.addWidget(w)
        root.addLayout(top)

        self.qr_lbl = QLabel(i18n.t("Select a student to display their opaque QR card."))
        self.qr_lbl.setAlignment(Qt.AlignCenter)
        root.addWidget(self.qr_lbl, 1)

        self.token_lbl = QLabel("")
        self.token_lbl.setAlignment(Qt.AlignCenter)
        root.addWidget(self.token_lbl)

        export_bar = QHBoxLayout()
        self.png_btn = QPushButton(i18n.t("Export PNG"))
        self.png_btn.clicked.connect(self._export_png)
        self.pdf_btn = QPushButton(i18n.t("Export PDF"))
        self.pdf_btn.clicked.connect(self._export_pdf)
        export_bar.addWidget(self.png_btn)
        export_bar.addWidget(self.pdf_btn)
        export_bar.addStretch()
        root.addLayout(export_bar)

        scan_bar = QHBoxLayout()
        self.scan_edit = QLineEdit()
        self.scan_edit.setPlaceholderText(i18n.t("Scan or paste QR token (e.g. AAMS-XXXX-...)"))
        self.scan_edit.returnPressed.connect(self._scan)
        self.scan_btn = QPushButton(i18n.t("Scan attendance"))
        self.scan_btn.clicked.connect(self._scan)
        scan_bar.addWidget(self.scan_edit, 1)
        scan_bar.addWidget(self.scan_btn)
        root.addLayout(scan_bar)

    def _load_students(self) -> None:
        self.student_combo.clear()
        with SessionLocal() as db:
            for st in db.scalars(select(Student).where(Student.status == "Active").order_by(Student.student_code)):
                self.student_combo.addItem(f"{st.student_code} — {st.first_name} {st.last_name or ''}".strip(), st.student_id)

    def _show_card(self, *, rotate: bool = False) -> None:
        sid = self.student_combo.currentData()
        if not sid:
            return
        try:
            tok = qr_service.issue_or_get_qr_token(sid, rotate=rotate)
            png_bytes = qr_utils.render_qr_png_bytes(tok.token_value, scale=7, border=3)
            pix = QPixmap()
            pix.loadFromData(png_bytes, "PNG")
            self.qr_lbl.setPixmap(pix)
            self.token_lbl.setText(f"{tok.token_value}  ({i18n.t('No personal data encoded')})")
        except (qr_service.QrError, SQLAlchemyError, ValueError, OSError) as exc:
            QMessageBox.warning(self, i18n.t("QR student card"), str(exc))

    def _revoke(self) -> None:
        sid = self.student_combo.currentData()
        if not sid:
            return
        reason, ok = QInputDialog.getText(self, i18n.t("Revoke card"), i18n.t("Reason (required):"))
        if not ok:
            return
        try:
            qr_service.revoke_qr_token(sid, reason)
            self.qr_lbl.setPixmap(QPixmap())
            self.qr_lbl.setText(i18n.t("QR card revoked."))
            self.token_lbl.clear()
        except (qr_service.QrError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("QR student card"), str(exc))

    def _export_png(self) -> None:
        sid = self.student_combo.currentData()
        if not sid:
            return
        path, _ = QFileDialog.getSaveFileName(self, i18n.t("Export PNG"), f"student-qr-{sid}.png", "PNG (*.png)")
        if path:
            qr_service.export_student_card_png(sid, path)
            QMessageBox.information(self, i18n.t("QR student card"), f"{i18n.t('Saved')}: {path}")

    def _export_pdf(self) -> None:
        sid = self.student_combo.currentData()
        if not sid:
            return
        path, _ = QFileDialog.getSaveFileName(self, i18n.t("Export PDF"), f"student-qr-{sid}.pdf", "PDF (*.pdf)")
        if path:
            qr_service.export_student_card_pdf(sid, path)
            QMessageBox.information(self, i18n.t("QR student card"), f"{i18n.t('Saved')}: {path}")

    def _scan(self) -> None:
        token = self.scan_edit.text().strip()
        try:
            res = qr_service.scan_qr_for_attendance(token)
        except (qr_service.QrError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self, i18n.t("QR student card"), str(exc))
            return
        self.scan_edit.clear()
        if res["duplicate"]:
            QMessageBox.information(
                self, i18n.t("QR student card"),
                f"{res['student_name']} ({res['student_code']}): {i18n.t('Already recorded today')} ({res['status']}).",
            )
        else:
            QMessageBox.information(
                self, i18n.t("QR student card"),
                f"{res['student_name']} ({res['student_code']}): {i18n.t('Attendance recorded')} ({res['status']}).",
            )

    def retranslate(self) -> None:
        self.setWindowTitle(i18n.t("QR student card"))
        self.issue_btn.setText(i18n.t("Show / issue QR card"))
        self.rotate_btn.setText(i18n.t("Rotate token"))
        self.revoke_btn.setText(i18n.t("Revoke card"))
        self.png_btn.setText(i18n.t("Export PNG"))
        self.pdf_btn.setText(i18n.t("Export PDF"))
        self.scan_btn.setText(i18n.t("Scan attendance"))
