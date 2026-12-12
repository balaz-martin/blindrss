"""Bundled user help (data/help/<lang>.html) and the license text."""

from __future__ import annotations

import os
import sys

HELP_LANGUAGES = ("cs", "en")
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _bundle_dirs() -> list[str]:
    dirs = []
    if getattr(sys, "frozen", False):
        dirs.append(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)))
        dirs.append(os.path.dirname(sys.executable))
    dirs.append(_ROOT)
    return dirs


def help_path(language: str = "en") -> str:
    """Help page for ``language`` (falls back to English); '' when it is missing."""
    lang = (language or "en").split("_")[0].split("-")[0].lower()
    names = [lang] if lang in HELP_LANGUAGES else []
    names.append("en")
    for name in names:
        for base in _bundle_dirs():
            path = os.path.join(base, "data", "help", f"{name}.html")
            if os.path.isfile(path):
                return path
    return ""


def license_path() -> str:
    """GPL v3 text: LICENSE.txt next to the exe (installed app) or LICENSE in the source tree."""
    for base in _bundle_dirs():
        for name in ("LICENSE.txt", "LICENSE"):
            path = os.path.join(base, name)
            if os.path.isfile(path):
                return path
    return ""


def file_url(path: str) -> str:
    from pathlib import Path

    return Path(path).resolve().as_uri()
