import ast
import os
import string

import pytest

from core import i18n
from core.locales import cs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Every module that imports _() from core.i18n has its strings checked.
def _source_files():
    files = ["main.py"]
    for folder in ("gui", "core", "providers"):
        for name in sorted(os.listdir(os.path.join(ROOT, folder))):
            rel = f"{folder}/{name}"
            if not name.endswith(".py"):
                continue
            with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
                if "from core.i18n import _" in f.read():
                    files.append(rel)
    return files


SOURCE_FILES = _source_files()


def test_source_file_discovery_finds_ui_modules():
    for rel in ("gui/mainframe.py", "gui/dialogs.py", "gui/site_accounts_dialog.py", "gui/site_login.py"):
        assert rel in SOURCE_FILES

# Strings passed to _() through a variable (not visible to the AST scan).
DYNAMIC_MSGIDS = [
    # Retention values (stored in config in English, shown translated)
    "1 day", "3 days", "1 week", "2 weeks", "3 weeks", "1 month", "2 months",
    "6 months", "1 year", "2 years", "5 years", "Unlimited",
    # Feed search source labels
    "All sources", "Fediverse (all)", "Feedsearch (URL/domain)", "BlindRSS discovery (URL/domain)",
    # Full-text fallback notes
    "Full-text extraction failed. Showing feed content.",
    "No webpage URL for this item. Showing feed content.",
]


def _collect_msgids():
    ids = set(DYNAMIC_MSGIDS)
    for rel in SOURCE_FILES:
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if name not in ("_", "gettext"):
                continue
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                ids.add(arg.value)
    return ids


def _fields(text):
    return sorted({name for _lit, name, _spec, _conv in string.Formatter().parse(text) if name is not None})


@pytest.fixture
def restore_language():
    before = i18n.get_language()
    yield
    i18n.set_language(before)


def test_czech_catalog_covers_all_ui_strings():
    missing = sorted(m for m in _collect_msgids() if m not in cs.TRANSLATIONS)
    assert not missing, "Missing Czech translations:\n" + "\n".join(repr(m) for m in missing)


def test_czech_placeholders_match_source():
    bad = [
        (src, dst)
        for src, dst in cs.TRANSLATIONS.items()
        if _fields(src) != _fields(dst)
    ]
    assert not bad, bad


def test_czech_menu_shortcut_suffix_is_kept():
    for src, dst in cs.TRANSLATIONS.items():
        if "\t" in src:
            assert dst.split("\t", 1)[1] == src.split("\t", 1)[1], (src, dst)


def test_gettext_translates_and_falls_back(restore_language):
    assert i18n.set_language("cs") == "cs"
    assert i18n._("Settings") == "Nastavení"
    assert i18n._("Some string nobody translated") == "Some string nobody translated"
    assert i18n.set_language("en") == "en"
    assert i18n._("Settings") == "Settings"


def test_resolve_language_handles_auto_and_unknown(monkeypatch):
    monkeypatch.setattr(i18n, "detect_system_language", lambda: "cs")
    assert i18n.resolve_language("auto") == "cs"
    assert i18n.resolve_language("") == "cs"
    assert i18n.resolve_language("cs_CZ") == "cs"
    assert i18n.resolve_language("sk") == "cs"
    assert i18n.resolve_language("de") == "en"
    monkeypatch.setattr(i18n, "detect_system_language", lambda: "fr")
    assert i18n.resolve_language("auto") == "en"


def test_plural_forms(restore_language):
    i18n.set_language("en")
    assert i18n.plural(1, "feed", "feeds") == "feed"
    assert i18n.plural(3, "feed", "feeds") == "feeds"
    i18n.set_language("cs")
    assert i18n.plural(1, "1 day", "2 days", "5 years") == "1 den"
    assert i18n.plural(3, "1 day", "2 days", "5 years") == "2 dny"
    assert i18n.plural(7, "1 day", "2 days", "5 years") == "5 let"


def test_config_language_default_and_update_key_migration(tmp_path, monkeypatch):
    import json
    from core import config as config_mod

    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(json.dumps({"auto_check_updates": True}), encoding="utf-8")
    monkeypatch.setattr(config_mod, "CONFIG_FILE", str(cfg_file))
    mgr = config_mod.ConfigManager()
    assert mgr.get("language") == "auto"
    assert "auto_check_updates" not in mgr.config
    saved = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert "auto_check_updates" not in saved
