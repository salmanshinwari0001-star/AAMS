"""Certificate issuance, revocation, reprint history and print-ready PDF export."""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app import certificate_service, i18n
from app.database import SessionLocal
from app.models import Enrollment, Student
from app.ui import theme

HEADERS = ("ID", "Certificate No", "Student code", "Student", "Program", "Completed", "Result", "Issued", "Status")


class CertificateWindow(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle(i18n.t("Certificate management"))
        self.resize(1080, 620)
        self._build()
        theme.apply_window_theme(self)
        self._load_enrollments()
        self.refresh()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.enrollment_combo = QComboBox()
        self.comp_date_edit = QLineEdit(date.today().isoformat())
        self.result_edit = QLineEdit()
        self.result_edit.setPlaceholderText(i18n.t("Final result (e.g. Passed — Grade A)"))
        self.issue_btn = QPushButton(i18n.t("Issue certificate"))
        self.issue_btn.clicked.connect(self._issue)
        for w in (self.enrollment_combo, self.comp_date_edit, self.result_edit, self.issue_btn):
            bar.addWidget(w)
        root.addLayout(bar)

        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels([i18n.t(h) for h in HEADERS])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        root.addWidget(self.table, 1)

        self.empty_lbl = QLabel(i18n.t("No certificates issued yet."))
        self.empty_lbl.setAlignment(Qt.AlignCenter)
        root.addWidget(self.empty_lbl)

        actions = QHBoxLayout()
        self.pdf_btn = QPushButton(i18n.t("Export PDF"))
        self.pdf_btn.clicked.connect(self._export_pdf)
        self.reprint_btn = QPushButton(i18n.t("Reprint PDF"))
        self.reprint_btn.clicked.connect(self._reprint)
        self.revoke_btn = QPushButton(i18n.t("Revoke certificate"))
        self.revoke_btn.clicked.connect(self._revoke)
        self.refresh_btn = QPushButton(i18n.t("Refresh"))
        self.refresh_btn.clicked.connect(self.refresh)
        for b in (self.pdf_btn, self.reprint_btn, self.revoke_btn, self.refresh_btn):
            actions.addWidget(b)
        actions.addStretch()
        root.addLayout(actions)

    def _load_enrollments(self) -> None:
        self.enrollment_combo.clear()
        with SessionLocal() as db:
            rows = db.execute(
                select(Enrollment, Student).join(Student, Student.student_id == Enrollment.student_id)
                .order_by(Enrollment.enrollment_id.desc())
            ).all()
            for enr, st in rows:
                self.enrollment_combo.addItem(f"#{enr.enrollment_id} {st.student_code} — {st.first_name} ({enr.enrollment_status})", enr.enrollment_id)

    def _selected_id(self) -> int | None:
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, i18n.t("Certificate management"), i18n.t("Select a certificate first."))
            return None
        return int(self.table.item(row, 0).text())

    def refresh(self) -> None:
        rows = certificate_service.list_certificates()
        self.table.setRowCount(len(rows))
        self.empty_lbl.setVisible(not rows)
        for r, item in enumerate(rows):
            c = item["certificate"]
            vals = (c.certificate_id, c.certificate_no, item["student_code"], item["student_name"], item["program_name"], c.completion_date, c.final_result_text, c.issue_date, c.status)
            for col, val in enumerate(vals):
                self.table.setItem(r, col, QTableWidgetItem(str(val)))
        self.table.resizeColumnsToContents()

    def _issue(self) -> None:
        eid = self.enrollment_combo.currentData()
        if not eid:
            return
        try:
            _cid, cno = certificate_service.issue_certificate(eid, self.comp_date_edit.text().strip(), self.result_edit.text().strip())
            QMessageBox.information(self, i18n.t("Certificate management"), f"{i18n.t('Issued certificate')}: {cno}")
        except (certificate_service.CertificateError, SQLAlchemyError, ValueError, OSError) as exc:
            QMessageBox.warning(self, i18n.t("Certificate management"), str(exc))
            return
        self.result_edit.clear()
        self.refresh()

    def _export_pdf(self, *, log_reprint: bool = False) -> None:
        cid = self._selected_id()
        if cid is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, i18n.t("Export PDF"), f"certificate-{cid}.pdf", "PDF (*.pdf)")
        if not path:
            return
        try:
            certificate_service.export_certificate_pdf(cid, path, log_reprint=log_reprint)
            QMessageBox.information(self, i18n.t("Certificate management"), f"{i18n.t('Saved')}: {path}")
        except (certificate_service.CertificateError, SQLAlchemyError, ValueError, OSError) as exc:
            QMessageBox.warning(self, i18n.t("Certificate management"), str(exc))

    def _reprint(self) -> None:
        self._export_pdf(log_reprint=True)

    def _revoke(self) -> None:
        cid = self._selected_id()
        if cid is None:
            return
        reason, ok = QInputDialog.getText(self, i18n.t("Revoke certificate"), i18n.t("Reason (required):"))
        if not ok:
            return
        try:
            certificate_service.revoke_certificate(cid, reason)
        except (certificate_service.CertificateError, SQLAlchemyError, ValueError, OSError) as exc:
            QMessageBox.warning(self, i18n.t("Certificate management"), str(exc))
            return
        self.refresh()

    def retranslate(self) -> None:
        self.setWindowTitle(i18n.t("Certificate management"))
        self.issue_btn.setText(i18n.t("Issue certificate"))
        self.pdf_btn.setText(i18n.t("Export PDF"))
        self.reprint_btn.setText(i18n.t("Reprint PDF"))
        self.revoke_btn.setText(i18n.t("Revoke certificate"))
        self.refresh_btn.setText(i18n.t("Refresh"))
        self.table.setHorizontalHeaderLabels([i18n.t(h) for h in HEADERS])
