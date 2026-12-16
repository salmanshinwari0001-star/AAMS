"""Light and dark application themes.

Themes are Qt style sheets applied to the whole application. The chosen theme
is saved in `app_settings` (key `ui.theme`) and restored on the next start.
"""
from __future__ import annotations

from contextlib import suppress

LIGHT_THEME = "light"
DARK_THEME = "dark"
THEME_NAMES = {LIGHT_THEME: "Light", DARK_THEME: "Dark"}
DEFAULT_THEME = LIGHT_THEME
THEME_SETTING_KEY = "ui.theme"

LIGHT_STYLESHEET = """
QWidget { background-color: #f5f7fa; color: #1c2430; font-size: 13px; }
QMainWindow, QDialog { background-color: #f5f7fa; }
QLineEdit, QComboBox, QDateEdit, QSpinBox, QPlainTextEdit, QTextEdit {
    background-color: #ffffff; color: #1c2430; border: 1px solid #c7d0da;
    border-radius: 4px; padding: 4px 6px;
}
QPushButton {
    background-color: #ffffff; color: #1c2430; border: 1px solid #c7d0da;
    border-radius: 4px; padding: 5px 10px;
}
QPushButton:hover { background-color: #e8eef5; }
QPushButton:pressed { background-color: #d8e2ec; }
QPushButton:disabled { color: #93a0ad; background-color: #eef1f4; }
QTableWidget, QTableView {
    background-color: #ffffff; alternate-background-color: #f3f6f9; color: #1c2430;
    gridline-color: #dde3ea; border: 1px solid #c7d0da;
}
QHeaderView::section {
    background-color: #e9eef4; color: #1c2430; padding: 4px 6px;
    border: 0px; border-right: 1px solid #d3dae2;
}
QTableWidget::item:selected, QTableView::item:selected { background-color: #cfe2f6; color: #12202f; }
QTabWidget::pane { border: 1px solid #c7d0da; border-radius: 4px; }
QTabBar::tab {
    background-color: #e3e9f0; color: #1c2430; padding: 6px 12px;
    border: 1px solid #c7d0da; border-bottom: 0px;
    border-top-left-radius: 4px; border-top-right-radius: 4px;
}
QTabBar::tab:selected { background-color: #ffffff; }
QLabel { background-color: transparent; }
QCheckBox { background-color: transparent; }
QMenu, QMenuBar { background-color: #ffffff; color: #1c2430; }
QMenu::item:selected { background-color: #cfe2f6; }
QToolTip { background-color: #1c2430; color: #ffffff; border: 1px solid #1c2430; }
"""

DARK_STYLESHEET = """
QWidget { background-color: #161d27; color: #e3e9f0; font-size: 13px; }
QMainWindow, QDialog { background-color: #161d27; }
QLineEdit, QComboBox, QDateEdit, QSpinBox, QPlainTextEdit, QTextEdit {
    background-color: #1f2835; color: #e3e9f0; border: 1px solid #3a4657;
    border-radius: 4px; padding: 4px 6px; selection-background-color: #2f5d8a;
}
QComboBox QAbstractItemView { background-color: #1f2835; color: #e3e9f0; selection-background-color: #2f5d8a; }
QPushButton {
    background-color: #243040; color: #e3e9f0; border: 1px solid #3a4657;
    border-radius: 4px; padding: 5px 10px;
}
QPushButton:hover { background-color: #2d3b4f; }
QPushButton:pressed { background-color: #1a2330; }
QPushButton:disabled { color: #6c7889; background-color: #1b232f; }
QTableWidget, QTableView {
    background-color: #1a222e; alternate-background-color: #202a38; color: #e3e9f0;
    gridline-color: #2f3a4a; border: 1px solid #3a4657;
}
QHeaderView::section {
    background-color: #243040; color: #e3e9f0; padding: 4px 6px;
    border: 0px; border-right: 1px solid #34404f;
}
QTableWidget::item:selected, QTableView::item:selected { background-color: #2f5d8a; color: #ffffff; }
QTabWidget::pane { border: 1px solid #3a4657; border-radius: 4px; }
QTabBar::tab {
    background-color: #1f2835; color: #e3e9f0; padding: 6px 12px;
    border: 1px solid #3a4657; border-bottom: 0px;
    border-top-left-radius: 4px; border-top-right-radius: 4px;
}
QTabBar::tab:selected { background-color: #2a3648; }
QLabel { background-color: transparent; }
QCheckBox { background-color: transparent; }
QMenu, QMenuBar { background-color: #1f2835; color: #e3e9f0; }
QMenu::item:selected { background-color: #2f5d8a; }
QToolTip { background-color: #e3e9f0; color: #161d27; border: 1px solid #e3e9f0; }
QMessageBox { background-color: #1f2835; }
"""

_active_theme = DEFAULT_THEME


def set_theme(theme: str) -> str:
    global _active_theme
    if theme not in THEME_NAMES:
        raise ValueError(f"Unknown theme: {theme}")
    _active_theme = theme
    return _active_theme


def get_theme() -> str:
    return _active_theme


def next_theme(theme: str | None = None) -> str:
    """Return the other theme (light <-> dark)."""
    return LIGHT_THEME if (theme or _active_theme) == DARK_THEME else DARK_THEME


def theme_name(theme: str | None = None) -> str:
    return THEME_NAMES.get(theme or _active_theme, THEME_NAMES[DEFAULT_THEME])


def stylesheet_for(theme: str | None = None) -> str:
    return DARK_STYLESHEET if (theme or _active_theme) == DARK_THEME else LIGHT_STYLESHEET


def apply_theme(app, theme: str | None = None) -> None:
    """Apply the chosen theme to a QApplication instance."""
    if theme:
        set_theme(theme)
    if app is not None:
        app.setStyleSheet(stylesheet_for(_active_theme))


def load_theme() -> str:
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError

    from app import database

    row = None
    with suppress(SQLAlchemyError, OSError, ImportError), database.SessionLocal() as db:
        row = db.execute(
            text("SELECT value FROM app_settings WHERE key = :key"), {"key": THEME_SETTING_KEY}
        ).first()
    if row and row[0] in THEME_NAMES:
        return row[0]
    return DEFAULT_THEME


def save_theme(theme: str) -> None:
    if theme not in THEME_NAMES:
        return
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError

    from app import database

    with suppress(SQLAlchemyError, OSError), database.SessionLocal.begin() as db:
        db.execute(
            text(
                "INSERT INTO app_settings (key, value) VALUES (:key, :value) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            ),
            {"key": THEME_SETTING_KEY, "value": theme},
        )
