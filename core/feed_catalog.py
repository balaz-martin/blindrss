"""Bundled catalog of Czech RSS feeds and podcasts (data/czech_feeds.json).

The catalog is generated and verified by tools/build_czech_catalog.py: every entry was
downloaded and parsed as a valid Czech feed when the catalog was built.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import unicodedata
from dataclasses import dataclass
from typing import Iterable, Optional
from xml.sax.saxutils import quoteattr

log = logging.getLogger(__name__)

CATALOG_NAME = "czech_feeds.json"


@dataclass(frozen=True)
class CatalogFeed:
    title: str
    url: str
    category: str
    site: str = ""
    description: str = ""
    podcast: bool = False
    updated: str = ""


def catalog_path() -> str:
    """Path of the bundled catalog (next to the code, or in the PyInstaller bundle)."""
    candidates = []
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        candidates.append(os.path.join(base, "data", CATALOG_NAME))
        candidates.append(os.path.join(os.path.dirname(sys.executable), "data", CATALOG_NAME))
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates.append(os.path.join(root, "data", CATALOG_NAME))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return candidates[-1]


_cache: Optional[list[CatalogFeed]] = None


def load_catalog(path: Optional[str] = None) -> list[CatalogFeed]:
    """All catalog feeds (cached). An unreadable catalog gives an empty list."""
    global _cache
    if _cache is not None and path is None:
        return _cache
    try:
        with open(path or catalog_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as e:
        log.warning("Could not read the feed catalog: %s", e)
        return []
    feeds = []
    for item in data.get("feeds") or []:
        url = str(item.get("url") or "").strip()
        title = str(item.get("title") or "").strip()
        if not url or not title:
            continue
        feeds.append(CatalogFeed(
            title=title,
            url=url,
            category=str(item.get("category") or "").strip() or "Ostatní",
            site=str(item.get("site") or ""),
            description=str(item.get("description") or ""),
            podcast=bool(item.get("podcast")),
            updated=str(item.get("updated") or ""),
        ))
    if path is None:
        _cache = feeds
    return feeds


def fold(text: str) -> str:
    """Lowercase without diacritics, so "zpravy" finds "Zprávy"."""
    text = unicodedata.normalize("NFKD", str(text or "").lower())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def categories(feeds: Iterable[CatalogFeed]) -> list[tuple[str, int]]:
    """(category, number of feeds), sorted by name (podcasts after the other categories)."""
    counts: dict[str, int] = {}
    for f in feeds:
        counts[f.category] = counts.get(f.category, 0) + 1
    return sorted(counts.items(), key=lambda kv: (kv[0].startswith("Podcasty"), fold(kv[0])))


def search(feeds: Iterable[CatalogFeed], query: str = "", category: str = "", kind: str = "all") -> list[CatalogFeed]:
    """Feeds matching every word of ``query`` (title, description, site, category).

    ``kind`` is "all", "articles" or "podcasts".
    """
    words = [w for w in fold(query).split() if w]
    out = []
    for f in feeds:
        if category and f.category != category:
            continue
        if kind == "podcasts" and not f.podcast:
            continue
        if kind == "articles" and f.podcast:
            continue
        if words:
            hay = fold(" ".join((f.title, f.description, f.site, f.category, f.url)))
            if not all(w in hay for w in words):
                continue
        out.append(f)
    return out


def normalize_url(url: str) -> str:
    url = str(url or "").strip().lower()
    for prefix in ("https://", "http://"):
        if url.startswith(prefix):
            url = url[len(prefix):]
    if url.startswith("www."):
        url = url[4:]
    return url.rstrip("/")


def build_opml(feeds: Iterable[CatalogFeed], *, use_categories: bool = True) -> str:
    """OPML document with ``feeds``, grouped in their catalog categories when asked."""
    groups: dict[str, list[CatalogFeed]] = {}
    for f in feeds:
        groups.setdefault(f.category if use_categories else "", []).append(f)

    def outline(f: CatalogFeed, indent: str) -> str:
        attrs = f'type="rss" text={quoteattr(f.title)} title={quoteattr(f.title)} xmlUrl={quoteattr(f.url)}'
        if f.site:
            attrs += f" htmlUrl={quoteattr(f.site)}"
        return f"{indent}<outline {attrs}/>"

    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<opml version="2.0">',
             "  <head><title>BlindRSS</title></head>", "  <body>"]
    for cat, items in groups.items():
        if cat:
            lines.append(f"    <outline text={quoteattr(cat)} title={quoteattr(cat)}>")
            lines.extend(outline(f, "      ") for f in items)
            lines.append("    </outline>")
        else:
            lines.extend(outline(f, "    ") for f in items)
    lines += ["  </body>", "</opml>", ""]
    return "\n".join(lines)


def write_temp_opml(feeds: Iterable[CatalogFeed], *, use_categories: bool = True) -> str:
    fd, path = tempfile.mkstemp(prefix="blindrss_catalog_", suffix=".opml")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(build_opml(feeds, use_categories=use_categories))
    return path
