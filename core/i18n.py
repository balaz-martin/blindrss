"""Simple multi-language support for BlindRSS.

Usage::

    from core.i18n import _
    wx.MessageBox(_("Could not update feed."), _("Error"))
    label = _("Refreshing {name}...").format(name=feed.title)

Source strings are English and double as lookup keys. Each language is a plain
dict in ``core/locales/<code>.py`` (``TRANSLATIONS = {"English": "Translated"}``).
Missing entries fall back to English, so a partially translated language still works.

The language comes from the ``language`` key in config.json ("auto", "en", "cs").
"auto" follows the Windows UI language. Changing it requires a restart, because
many labels are created once when windows are built.

Adding a language:
1. Copy ``core/locales/cs.py`` to ``core/locales/<code>.py`` and translate the values.
2. Add the code and its native name to ``LANGUAGES`` below and import it in ``_load_catalog``.
"""

from __future__ import annotations

import json
import locale
import logging
import os
import sys
import threading

log = logging.getLogger(__name__)

DEFAULT_LANGUAGE = "en"

# code -> native display name (shown in Settings untranslated, so people can always find their language)
LANGUAGES: dict[str, str] = {
    "en": "English",
    "cs": "Čeština",
}

# Languages that have no catalog of their own but whose speakers read another one well.
_FALLBACK_LANGUAGES = {
    "sk": "cs",
}

_lock = threading.Lock()
_language: str | None = None
_catalog: dict[str, str] = {}


def _load_catalog(code: str) -> dict[str, str]:
    # Explicit imports so PyInstaller bundles the catalogs.
    if code == "cs":
        from core.locales import cs

        return dict(cs.TRANSLATIONS)
    return {}


def _normalize_code(value: str | None) -> str:
    code = str(value or "").strip().lower().replace("-", "_")
    if not code:
        return ""
    code = code.split("_", 1)[0].split(".", 1)[0]
    return code


def detect_system_language() -> str:
    """Return the two-letter code of the OS UI language (best effort)."""
    candidates: list[str] = []
    if sys.platform.startswith("win"):
        try:
            import ctypes

            langid = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            name = locale.windows_locale.get(langid, "")
            if name:
                candidates.append(name)
        except Exception:
            pass
    for env in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        val = os.environ.get(env)
        if val:
            candidates.append(val.split(":", 1)[0])
    try:
        loc = locale.getlocale()[0]
        if loc:
            candidates.append(loc)
    except Exception:
        pass

    for cand in candidates:
        code = _normalize_code(cand)
        # Windows may report names like "Czech_Czechia".
        if code == "czech":
            code = "cs"
        if code:
            return code
    return DEFAULT_LANGUAGE


def resolve_language(setting: str | None) -> str:
    """Map a config value ("auto", "cs", "en", ...) to a supported language code."""
    code = _normalize_code(setting)
    if not code or code == "auto":
        code = detect_system_language()
    code = _FALLBACK_LANGUAGES.get(code, code)
    if code not in LANGUAGES:
        code = DEFAULT_LANGUAGE
    return code


def _read_config_language() -> str:
    try:
        from core.config import CONFIG_FILE

        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return str(data.get("language", "auto") or "auto")
    except Exception:
        log.debug("Could not read language from config", exc_info=True)
    return "auto"


def set_language(setting: str | None) -> str:
    """Activate a language for this process and return the resolved code."""
    global _language, _catalog
    code = resolve_language(setting)
    catalog: dict[str, str] = {}
    if code != DEFAULT_LANGUAGE:
        try:
            catalog = _load_catalog(code)
        except Exception:
            log.exception("Failed to load translations for '%s'", code)
            catalog = {}
    with _lock:
        _language = code
        _catalog = catalog
    return code


def _ensure_loaded() -> None:
    if _language is None:
        set_language(os.environ.get("BLINDRSS_LANG") or _read_config_language())


def get_language() -> str:
    _ensure_loaded()
    return _language or DEFAULT_LANGUAGE


def gettext(text: str) -> str:
    """Translate an English source string; unknown strings are returned unchanged."""
    if not text:
        return text
    _ensure_loaded()
    return _catalog.get(text, text)


_ = gettext


def plural(n: int, one: str, few: str, many: str | None = None) -> str:
    """Pick a plural form and translate it.

    English uses ``one`` for 1 and ``few`` otherwise. Czech uses the translation of
    ``one`` for 1, of ``few`` for 2-4 and of ``many`` (defaults to ``few``) for the rest.
    Pass the English text of each form; Czech forms are looked up in the catalog.
    """
    try:
        n = abs(int(n))
    except Exception:
        n = 0
    if get_language() == "cs":
        if n == 1:
            return gettext(one)
        if 2 <= n <= 4:
            return gettext(few)
        return gettext(many or few)
    return one if n == 1 else few


def install_wx_translations() -> None:
    """Translate wxWidgets' own strings (stock buttons, standard dialogs).

    Uses wx.Translations only, without wx.Locale, so the C runtime locale (and
    with it date parsing and number formatting) stays untouched.
    """
    code = get_language()
    if code == DEFAULT_LANGUAGE:
        return
    try:
        import wx

        lang_info = wx.Locale.FindLanguageInfo(code)
        if lang_info is None:
            return
        locale_dir = os.path.join(os.path.dirname(wx.__file__), "locale")
        if os.path.isdir(locale_dir):
            wx.FileTranslationsLoader.AddCatalogLookupPathPrefix(locale_dir)
        translations = wx.Translations()
        translations.SetLanguage(lang_info.Language)
        translations.AddStdCatalog()
        wx.Translations.Set(translations)
    except Exception:
        log.debug("Could not install wxWidgets translations", exc_info=True)
