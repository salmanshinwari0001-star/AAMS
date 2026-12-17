"""Tests for the three-language catalog (Pashto/Dari/English) and light/dark themes."""
import ast
import pathlib

import pytest
from sqlalchemy import create_engine, text

from app import i18n
from app import theme as app_theme
from app.database import Base
from app.migration_service import CURRENT_SCHEMA_VERSION, upgrade_database


def test_catalog_covers_pashto_and_dari_for_every_key():
    missing = []
    for key, values in i18n.TRANSLATIONS.items():
        for language in ("ps", "fa"):
            if not values.get(language):
                missing.append((language, key))
    assert missing == [], f"missing translations: {missing[:20]}"
    assert i18n.LANGUAGE_NAMES == {"ps": "پښتو", "fa": "دري", "en": "English"}


def test_fallback_and_language_switching():
    assert i18n.set_language("ps") == "ps"
    assert i18n.t("Add student") == "زده‌کوونکی اضافه کړه"
    assert i18n.is_rtl() is True
    assert i18n.set_language("fa") == "fa"
    assert i18n.t("Add student") == "افزودن شاگرد"
    assert i18n.is_rtl() is True
    assert i18n.set_language("en") == "en"
    assert i18n.t("Add student") == "Add student"
    assert i18n.is_rtl() is False
    # Unknown language falls back to English; unknown keys pass through unchanged.
    assert i18n.set_language("xx") == "en"
    assert i18n.t("Some untranslated key") == "Some untranslated key"


def test_language_cycle_and_names():
    i18n.set_language("en")
    assert i18n.next_language() == "ps"
    assert i18n.next_language("ps") == "fa"
    assert i18n.next_language("fa") == "en"
    i18n.set_language("fa")
    assert i18n.language_name() == "دري"
    assert i18n.language_name("ps") == "پښتو"


def test_placeholders_survive_translation():
    for language in ("ps", "fa"):
        i18n.set_language(language)
        assert "ADE-1" in i18n.t("Mark {code} inactive?").format(code="ADE-1")
        assert "5" in i18n.t("Password (minimum {count} characters)").format(count=5)
        assert "7" in i18n.t("Enrollment {id} saved. It is now available for teacher assignment; "
                            "no teacher was assigned automatically.").format(id=7)
    i18n.set_language("en")


def test_theme_switch_and_stylesheets():
    assert app_theme.set_theme("light") == "light"
    light = app_theme.stylesheet_for()
    assert "#f5f7fa" in light and "QPushButton" in light
    assert app_theme.next_theme() == "dark"
    assert app_theme.set_theme("dark") == "dark"
    dark = app_theme.stylesheet_for()
    assert "#161d27" in dark and "QPushButton" in dark
    assert app_theme.next_theme("dark") == "light"
    assert app_theme.theme_name("dark") == "Dark"
    with pytest.raises(ValueError):
        app_theme.set_theme("neon")
    app_theme.set_theme("light")


def test_settings_persist_language_and_theme_roundtrip(monkeypatch):
    """The chosen language and theme are saved in app_settings and reloaded."""
    from app import database

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    from sqlalchemy.orm import sessionmaker

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", factory)

    assert i18n.load_language() == "en"
    assert app_theme.load_theme() == "light"
    i18n.save_language("ps")
    app_theme.save_theme("dark")
    assert i18n.load_language() == "ps"
    assert app_theme.load_theme() == "dark"
    with engine.connect() as connection:
        rows = dict(connection.execute(text("SELECT key, value FROM app_settings")).all())
    assert rows == {"ui.language": "ps", "ui.theme": "dark"}
    # Saving again updates (does not duplicate) the setting.
    i18n.save_language("fa")
    app_theme.save_theme("light")
    with engine.connect() as connection:
        count = connection.execute(text("SELECT COUNT(*) FROM app_settings")).scalar_one()
    assert count == 2
    assert i18n.load_language() == "fa"
    assert app_theme.load_theme() == "light"
    # Invalid values are ignored on save and on load.
    i18n.save_language("xx")
    app_theme.save_theme("neon")
    assert i18n.load_language() == "fa"
    assert app_theme.load_theme() == "light"


def test_migration_8_creates_app_settings_and_preserves_data(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    assert upgrade_database(engine, target_version=7) == 7
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO students(student_code, first_name, father_name, admission_date, status, created_at, updated_at) "
            "VALUES ('ADE-2026-0001','Keep','Me','2026-01-01','Active','x','x')"
        ))
    assert upgrade_database(engine) == CURRENT_SCHEMA_VERSION == 14
    with engine.connect() as connection:
        tables = {row[0] for row in connection.execute(
            text("SELECT name FROM sqlite_master WHERE type='table'")
        )}
        assert "app_settings" in tables
        assert connection.execute(text("SELECT first_name FROM students")).scalar_one() == "Keep"
        columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(app_settings)")}
        assert columns == {"key", "value"}


def test_translation_call_sites_use_known_keys():
    """Every literal i18n.t("...") key used by the UI exists in the catalog."""
    ui_dir = pathlib.Path(__file__).resolve().parents[1] / "app" / "ui"
    unknown = set()
    for path in ui_dir.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "t" and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "i18n" and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                key = node.args[0].value
                if key not in i18n.TRANSLATIONS and key not in i18n.LANGUAGE_NAMES.values():
                    unknown.add(key)
    assert unknown == set(), f"UI uses keys missing from catalog: {sorted(unknown)}"


def test_dynamic_ui_label_tables_use_known_keys():
    """Keys passed to i18n.t() through label/action tables are also translated.

    The literal-call check above cannot see values that are looked up through a
    variable (e.g. MainWindow.ACTION_KEYS, STATUS_LABELS maps), so every static
    string table consumed by the UI is verified here.
    """
    ui_dir = pathlib.Path(__file__).resolve().parents[1] / "app" / "ui"
    unknown = set()

    def check(value, where):
        if isinstance(value, str) and value not in i18n.TRANSLATIONS \
                and value not in i18n.LANGUAGE_NAMES.values():
            unknown.add((where, value))

    for path in ui_dir.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for stmt in node.body:
                    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) \
                            and stmt.target.id == "ACTION_KEYS":
                        for key, _handler in ast.literal_eval(stmt.value):
                            check(key, node.name)
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) \
                    and node.targets[0].id.endswith("_LABELS"):
                table = ast.literal_eval(node.value)
                for value in (table.values() if isinstance(table, dict) else table):
                    check(value, f"{path.name}:{node.targets[0].id}")
    assert unknown == set(), f"dynamic UI labels missing from catalog: {sorted(unknown)}"
