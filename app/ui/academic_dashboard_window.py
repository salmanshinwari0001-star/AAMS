"""Academic Dashboard window summarizing live enrollment, attendance, exams, certificates and QR metrics."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app import course_service, i18n
from app.ui import theme

METRIC_SPECS = (
    ("active_students", "Active students"),
    ("active_teachers", "Active teachers"),
    ("active_programs", "Active programs"),
    ("active_courses", "Active courses"),
    ("active_offerings", "Active offerings"),
    ("active_enrollments", "Active enrollments"),
    ("completed_enrollments", "Completed enrollments"),
    ("today_student_attendance", "Today student attendance"),
    ("today_teacher_attendance", "Today teacher attendance"),
    ("total_exams", "Exams"),
    ("published_results", "Published results"),
    ("issued_certificates", "Issued certificates"),
    ("active_qr_cards", "Active QR cards"),
)


class AcademicDashboardWindow(QWidget):
    def __init__(self, parent=None, *, openers: dict[str, Callable[[], None]] | None = None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle(i18n.t("Academic dashboard"))
        self.resize(920, 560)
        self._openers = openers or {}
        self._cards: dict[str, tuple[QLabel, QLabel]] = {}
        self._build()
        theme.apply_window_theme(self)
        self.refresh()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.title_lbl = QLabel(i18n.t("Academic dashboard"))
        self.title_lbl.setStyleSheet("font-size:18px;font-weight:700;")
        self.refresh_btn = QPushButton(i18n.t("Refresh"))
        self.refresh_btn.clicked.connect(self.refresh)
        top.addWidget(self.title_lbl)
        top.addStretch()
        top.addWidget(self.refresh_btn)
        root.addLayout(top)

        grid = QGridLayout()
        grid.setSpacing(12)
        for idx, (key, label) in enumerate(METRIC_SPECS):
            frame = QFrame()
            frame.setObjectName("statCard")
            fl = QVBoxLayout(frame)
            val_lbl = QLabel("0")
            val_lbl.setStyleSheet("font-size:24px;font-weight:700;")
            txt_lbl = QLabel(i18n.t(label))
            fl.addWidget(val_lbl)
            fl.addWidget(txt_lbl)
            grid.addWidget(frame, idx // 4, idx % 4)
            self._cards[key] = (val_lbl, txt_lbl)
        root.addLayout(grid)

        self._quick_btns: list[tuple[str, QPushButton]] = []
        if self._openers:
            bar = QHBoxLayout()
            for label, fn in self._openers.items():
                btn = QPushButton(i18n.t(label))
                btn.clicked.connect(fn)
                bar.addWidget(btn)
                self._quick_btns.append((label, btn))
            bar.addStretch()
            root.addLayout(bar)
        root.addStretch()

    def refresh(self) -> None:
        data = course_service.academic_dashboard_summary()
        for key, (val_lbl, _txt_lbl) in self._cards.items():
            val_lbl.setText(str(data.get(key, 0)))

    def retranslate(self) -> None:
        self.setWindowTitle(i18n.t("Academic dashboard"))
        self.title_lbl.setText(i18n.t("Academic dashboard"))
        self.refresh_btn.setText(i18n.t("Refresh"))
        for key, label in METRIC_SPECS:
            self._cards[key][1].setText(i18n.t(label))
        for label, btn in self._quick_btns:
            btn.setText(i18n.t(label))
