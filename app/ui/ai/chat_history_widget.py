"""Searchable AI conversation history widget."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import i18n
from app.ai import conversation_service as conv


class ChatHistoryWidget(QWidget):
    """Browse, search, open, rename and delete saved conversations."""

    conversation_selected = Signal(int)
    new_chat_requested = Signal()

    HEADERS = ("Title", "Module", "Messages", "Updated")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[dict] = []
        root = QVBoxLayout(self)

        top = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.textChanged.connect(self.refresh)
        top.addWidget(self.search_input, 1)
        self.new_btn = QPushButton()
        self.new_btn.clicked.connect(self.new_chat_requested.emit)
        self.open_btn = QPushButton()
        self.open_btn.clicked.connect(self.open_selected)
        self.rename_btn = QPushButton()
        self.rename_btn.clicked.connect(self.rename_selected)
        self.delete_btn = QPushButton()
        self.delete_btn.clicked.connect(self.delete_selected)
        for btn in (self.new_btn, self.open_btn, self.rename_btn, self.delete_btn):
            top.addWidget(btn)
        root.addLayout(top)

        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.doubleClicked.connect(self.open_selected)
        root.addWidget(self.table, 1)

        self.retranslate()

    def retranslate(self) -> None:
        self.search_input.setPlaceholderText(i18n.t("Search chat history…"))
        self.new_btn.setText(i18n.t("New chat"))
        self.open_btn.setText(i18n.t("Open chat"))
        self.rename_btn.setText(i18n.t("Rename"))
        self.delete_btn.setText(i18n.t("Delete selected"))
        self.table.setHorizontalHeaderLabels([i18n.t(h) for h in self.HEADERS])
        self.refresh()

    def refresh(self) -> None:
        self._rows = conv.list_conversations(query=self.search_input.text())
        self.table.setRowCount(len(self._rows))
        for idx, row in enumerate(self._rows):
            title_item = QTableWidgetItem(row.get("title", ""))
            title_item.setData(Qt.UserRole, row["conversation_id"])
            self.table.setItem(idx, 0, title_item)
            self.table.setItem(idx, 1, QTableWidgetItem(row.get("module_context") or ""))
            self.table.setItem(idx, 2, QTableWidgetItem(str(row.get("message_count", 0))))
            self.table.setItem(idx, 3, QTableWidgetItem(str(row.get("updated_at", ""))))

    def _selected(self) -> dict | None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._rows):
            return None
        return self._rows[row]

    def open_selected(self) -> None:
        item = self._selected()
        if item:
            self.conversation_selected.emit(int(item["conversation_id"]))

    def rename_selected(self) -> None:
        item = self._selected()
        if not item:
            return
        title, ok = QInputDialog.getText(
            self, i18n.t("Rename"), i18n.t("Title"), text=item.get("title", "")
        )
        if ok and title.strip():
            conv.rename_conversation(int(item["conversation_id"]), title.strip())
            self.refresh()

    def delete_selected(self) -> None:
        item = self._selected()
        if not item:
            return
        if QMessageBox.question(
            self, i18n.t("Delete selected"),
            i18n.t("Delete this conversation permanently?"),
        ) == QMessageBox.Yes:
            conv.delete_conversation(int(item["conversation_id"]))
            self.refresh()
