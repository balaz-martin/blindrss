import os
import re

from core import help_docs


def test_help_pages_exist_for_both_languages():
    cs = help_docs.help_path("cs")
    en = help_docs.help_path("en")
    assert cs.endswith(os.path.join("help", "cs.html")) and os.path.isfile(cs)
    assert en.endswith(os.path.join("help", "en.html")) and os.path.isfile(en)
    assert help_docs.help_path("de") == en


def test_help_pages_have_valid_internal_links_and_shortcuts():
    for lang in help_docs.HELP_LANGUAGES:
        with open(help_docs.help_path(lang), encoding="utf-8") as fh:
            html = fh.read()
        ids = set(re.findall(r'id="([^"]+)"', html))
        targets = set(re.findall(r'href="#([^"]+)"', html))
        assert targets and targets <= ids, (lang, targets - ids)
        for key in ("F1", "Ctrl+N", "Ctrl+R", "F5", "Ctrl+P", "Ctrl+D"):
            assert f"<kbd>{key}</kbd>" in html, (lang, key)


def test_license_is_gpl_v3():
    path = help_docs.license_path()
    assert path
    with open(path, encoding="utf-8") as fh:
        head = fh.read(400)
    assert "GNU GENERAL PUBLIC LICENSE" in head and "Version 3, 29 June 2007" in head


def test_file_url_is_a_file_uri():
    assert help_docs.file_url(help_docs.help_path("en")).startswith("file:///")
