"""HTML for the article view.

The article pane shows articles as a real web page (Edge WebView2 / Chromium), so screen
readers offer their browse mode: headings (H), links (K), lists (L), paragraphs and so on.

This module is GUI-free:
- ``sanitize_html`` turns untrusted feed/page HTML into a small, safe subset of HTML.
- ``text_to_html`` turns the plain article text into paragraphs, lists and links.
- ``filter_html_to_text`` keeps only the blocks of extracted HTML that survived the
  plain-text boilerplate cleanup, so the web view and the text show the same article.
- ``build_document`` wraps a body fragment into a complete page.
- ``RenderedText`` is the plain article text carrying its HTML along (``.html``).
"""

from __future__ import annotations

import html as _html
import re
from typing import Iterable, Optional
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Comment, NavigableString, Tag


class RenderedText(str):
    """Plain article text that also carries an HTML body fragment in ``.html``.

    It is a ``str``, so all text code (caches, speech, translation) keeps working; any
    string operation returns a plain ``str`` without the HTML, which is what we want when
    the text was changed (e.g. translated).
    """

    html: str = ""

    def __new__(cls, text: str, html: str = ""):
        obj = super().__new__(cls, text or "")
        obj.html = html or ""
        return obj

    def __reduce__(self):
        return (RenderedText, (str(self), self.html))


def html_of(value) -> str:
    """The HTML carried by a ``RenderedText`` (empty for a plain string)."""
    return str(getattr(value, "html", "") or "")


# --------------------------------------------------------------------------- sanitizing

_ALLOWED_TAGS = {
    "a", "abbr", "b", "blockquote", "br", "caption", "cite", "code", "dd", "del", "dfn",
    "div", "dl", "dt", "em", "figcaption", "figure", "h1", "h2", "h3", "h4", "h5", "h6",
    "hr", "i", "ins", "kbd", "li", "mark", "ol", "p", "pre", "q", "s", "samp", "small",
    "span", "strong", "sub", "sup", "table", "tbody", "td", "tfoot", "th", "thead", "time",
    "tr", "u", "ul", "section", "article",
}

# Removed together with everything inside them.
_DROP_TAGS = {
    "script", "style", "noscript", "iframe", "frame", "frameset", "object", "embed", "applet",
    "svg", "math", "canvas", "form", "input", "button", "select", "option", "textarea",
    "template", "head", "title", "meta", "link", "base", "video", "audio", "source", "track",
    "map", "area", "dialog", "nav", "aside", "footer",
}

_ALLOWED_ATTRS = {
    "a": {"href", "title"},
    "abbr": {"title"},
    "td": {"colspan", "rowspan"},
    "th": {"colspan", "rowspan", "scope"},
    "ol": {"start", "reversed"},
    "time": {"datetime"},
}
# Allowed on every element: helps screen readers switch the speech language.
_GLOBAL_ATTRS = {"lang", "dir"}

_SAFE_SCHEMES = {"http", "https", "mailto", "ftp", "tel"}


def _safe_href(href: str, base_url: str) -> str:
    href = (href or "").strip()
    if not href:
        return ""
    if href.startswith("#"):
        return href
    try:
        absolute = urljoin(base_url, href) if base_url else href
        scheme = (urlsplit(absolute).scheme or "").lower()
    except ValueError:
        return ""
    if scheme not in _SAFE_SCHEMES:
        return ""
    return absolute


def _image_text(img: Tag) -> str:
    alt = " ".join(str(img.get("alt") or img.get("title") or "").split())
    # File names are noise, not a description.
    if not alt or re.search(r"\.(jpe?g|png|gif|webp|svg|bmp)$", alt, re.I):
        return ""
    return alt


def sanitize_html(fragment: str, base_url: str = "") -> str:
    """Return a safe HTML fragment: allowlisted tags/attributes, absolute safe links only.

    Scripts, styles, frames, forms and media are removed; images are dropped, except that a
    link containing only an image keeps the image's alt text as its name.
    """
    fragment = str(fragment or "").strip()
    if not fragment:
        return ""
    try:
        soup = BeautifulSoup(fragment, "html.parser")
    except Exception:
        return _html.escape(fragment)

    for node in soup.find_all(string=lambda s: isinstance(s, Comment)):
        node.extract()

    for tag in soup.find_all(list(_DROP_TAGS)):
        tag.decompose()

    for img in soup.find_all("img"):
        link = img.find_parent("a")
        alt = _image_text(img)
        if link is not None and alt and not link.get_text(strip=True):
            img.replace_with(NavigableString(alt))
        else:
            img.decompose()
    for tag in soup.find_all("picture"):
        tag.unwrap()

    for tag in soup.find_all(True):
        name = (tag.name or "").lower()
        if name not in _ALLOWED_TAGS:
            tag.unwrap()
            continue
        allowed = _ALLOWED_ATTRS.get(name, set()) | _GLOBAL_ATTRS
        for attr in list(tag.attrs):
            if attr.lower() not in allowed:
                del tag.attrs[attr]
        if name == "a":
            href = _safe_href(str(tag.get("href") or ""), base_url)
            if not tag.get_text(strip=True):
                tag.decompose()
            elif href:
                tag["href"] = href
            else:
                # A "link" without a usable target is just text.
                tag.unwrap()

    # Empty wrappers left over from removed media/ads only add noise.
    for tag in soup.find_all(["p", "div", "span", "figure", "li", "section", "article"]):
        if not tag.get_text(strip=True) and not tag.find(["br", "hr"]):
            tag.decompose()

    return str(soup).strip()


# --------------------------------------------------------------------------- text -> html

_URL_RE = re.compile(r"(https?://[^\s<>\"']+)", re.I)
_TRAILING_PUNCT = ".,;:!?)]}»”’"
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*•–])\s+(.*)$")


def _linkify(line: str) -> str:
    out: list[str] = []
    pos = 0
    for m in _URL_RE.finditer(line):
        url = m.group(1)
        trail = ""
        while url and url[-1] in _TRAILING_PUNCT:
            # Keep a closing parenthesis that belongs to the URL itself.
            if url[-1] == ")" and url.count("(") >= url.count(")"):
                break
            trail = url[-1] + trail
            url = url[:-1]
        out.append(_html.escape(line[pos:m.start()]))
        if url:
            esc = _html.escape(url, quote=True)
            out.append(f'<a href="{esc}">{esc}</a>')
        out.append(_html.escape(trail))
        pos = m.end()
    out.append(_html.escape(line[pos:]))
    return "".join(out)


def text_to_html(text: str, *, first_line_heading: bool = False) -> str:
    """Plain text to HTML: one paragraph per line, "- item" runs become lists, URLs links.

    With ``first_line_heading`` the first non-empty line becomes the page heading (h1).
    """
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    parts: list[str] = []
    items: list[str] = []
    heading_done = not first_line_heading

    def flush_list():
        if items:
            parts.append("<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>")
            items.clear()

    for raw in lines:
        line = raw.strip()
        if not line or set(line) <= {"-", "=", "_", "*"} and len(line) >= 3:
            flush_list()
            continue
        if not heading_done:
            heading_done = True
            parts.append(f"<h1>{_linkify(line)}</h1>")
            continue
        m = _LIST_ITEM_RE.match(raw)
        if m and m.group(1).strip():
            items.append(_linkify(m.group(1).strip()))
            continue
        flush_list()
        parts.append(f"<p>{_linkify(line)}</p>")
    flush_list()
    return "\n".join(parts)


def article_header_html(title: str, rows: Iterable[str] = (), link_label: str = "", url: str = "") -> str:
    """Heading with the article title, then one paragraph per metadata row.

    ``link_label`` is a translated "Link: {url}" pattern; the URL becomes a real link.
    """
    parts = [f"<h1>{_html.escape(title or '')}</h1>"] if (title or "").strip() else []
    for row in rows:
        row = (row or "").strip()
        if row:
            parts.append(f"<p>{_html.escape(row)}</p>")
    href = _safe_href(url, "")
    if href and link_label and "{url}" in link_label:
        before, _, after = link_label.partition("{url}")
        esc = _html.escape(href, quote=True)
        parts.append(f'<p>{_html.escape(before)}<a href="{esc}">{_html.escape(href)}</a>{_html.escape(after)}</p>')
    return "\n".join(parts)


def chapter_item_html(start: str, title: str, href: str = "") -> str:
    """One list item of the podcast chapter list; the chapter link becomes a real link."""
    text = _html.escape(f"{start}  {title}".strip())
    url = _safe_href(href, "")
    if url:
        esc = _html.escape(url, quote=True)
        return f'<li>{text} (<a href="{esc}">{_html.escape(url)}</a>)</li>'
    return f"<li>{text}</li>"


# --------------------------------------------------------------------------- extracted html

_LEAF_BLOCKS = ("p", "li", "blockquote", "pre", "dd", "dt", "figcaption", "td", "th",
                "h1", "h2", "h3", "h4", "h5", "h6")
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


def _norm(text: str) -> str:
    return " ".join(str(text or "").split()).lower()


def _match_key(text: str) -> str:
    """Comparison key ignoring all whitespace: inline tags, <br> and line breaks differ
    between the extracted HTML and the plain text ("link</a>." vs "link .")."""
    return re.sub(r"\s+", "", str(text or "")).lower()


def _is_leaf(tag: Tag) -> bool:
    # A leaf block has no other leaf block inside (e.g. <li><p>..</p></li> -> the <p>).
    return tag.find(list(_LEAF_BLOCKS)) is None


def filter_html_to_text(body_html: str, text: str, *, min_coverage: float = 0.6) -> Optional[str]:
    """Keep the blocks of ``body_html`` whose text is part of the cleaned ``text``.

    Extraction cleans the plain text (site boilerplate, cookie notices, duplicates). The HTML
    is filtered the same way so both views show the same article: a paragraph stays only if
    it occurs in the text; a heading stays if it occurs in the text or the block after it
    stays. Returns None when the kept HTML covers too little of the text (the caller then
    builds HTML from the text instead).
    """
    body_html = str(body_html or "").strip()
    norm_text = _match_key(text)
    if not body_html or not norm_text:
        return None
    try:
        soup = BeautifulSoup(body_html, "html.parser")
    except Exception:
        return None

    blocks = [t for t in soup.find_all(list(_LEAF_BLOCKS)) if _is_leaf(t)]
    keep: list[bool] = []
    seen: set[str] = set()
    for tag in blocks:
        key = _match_key(tag.get_text(""))
        if not key:
            keep.append(False)
            continue
        dup = key in seen and len(key) >= 20
        seen.add(key)
        keep.append(not dup and key in norm_text)

    # Headings, short lines ("Editors:") and code blocks are often missing from the plain
    # text (it drops short lines), so they follow their neighbours instead.
    def contextual(i: int) -> bool:
        tag = blocks[i]
        name = tag.name or ""
        return name in _HEADINGS or name == "pre" or len(_match_key(tag.get_text(""))) < 25

    matched = list(keep)
    for i, tag in enumerate(blocks):
        if keep[i] or not contextual(i) or not _match_key(tag.get_text("")):
            continue
        if (tag.name or "") in _HEADINGS and len(_norm(tag.get_text(" "))) > 200:
            continue
        nxt = next((j for j in range(i + 1, len(blocks)) if not contextual(j)), None)
        prv = next((j for j in range(i - 1, -1, -1) if not contextual(j)), None)
        if (tag.name or "") in _HEADINGS:
            keep[i] = nxt is not None and matched[nxt]
        else:
            keep[i] = (nxt is not None and matched[nxt]) or (prv is not None and matched[prv])

    for tag, k in zip(blocks, keep):
        if not k:
            tag.decompose()

    for tag in soup.find_all(["table", "ul", "ol", "dl", "tr", "thead", "tbody", "tfoot",
                              "div", "section", "article", "figure"]):
        if tag.parent is not None and not tag.get_text(strip=True):
            tag.decompose()

    # Text in containers (e.g. a list item holding a nested list) is never removed, so the
    # coverage is measured on what is left of the page.
    if len(_match_key(soup.get_text(""))) < min_coverage * len(norm_text):
        return None
    out = str(soup).strip()
    return out or None


def first_heading_text(body_html: str) -> str:
    """Text of the first h1 of ``body_html`` (the page title), or ''."""
    m = re.search(r"<h1\b[^>]*>(.*?)</h1>", str(body_html or ""), re.I | re.S)
    if not m:
        return ""
    text = re.sub(r"<[^>]+>", "", m.group(1))
    return " ".join(_html.unescape(text).split())[:150]


def strip_leading_title(body_html: str, title: str) -> str:
    """Drop a first heading that repeats the article title (it is already the page h1)."""
    if not body_html or not (title or "").strip():
        return body_html
    try:
        soup = BeautifulSoup(body_html, "html.parser")
    except Exception:
        return body_html
    first = soup.find(True)
    if first is not None and (first.name or "") in _HEADINGS and _norm(first.get_text(" ")) == _norm(title):
        first.decompose()
        return str(soup).strip()
    return body_html


# --------------------------------------------------------------------------- document

_CSS = """
:root { color-scheme: light dark; }
body { font-family: "Segoe UI", system-ui, sans-serif; font-size: 1rem; line-height: 1.55;
       margin: 0.8em 1.2em 2em; max-width: 50em; overflow-wrap: anywhere; }
h1 { font-size: 1.5em; margin: 0.2em 0 0.5em; }
h2 { font-size: 1.3em; } h3 { font-size: 1.15em; }
blockquote { margin-left: 1em; padding-left: 0.8em; border-left: 3px solid GrayText; }
pre { white-space: pre-wrap; }
table { border-collapse: collapse; } td, th { border: 1px solid GrayText; padding: 0.2em 0.4em; }
"""

# No scripts or remote loads in article pages; the key forwarding script is injected by the
# host as a user script, which the page CSP does not block.
_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'"


def build_document(body_html: str, *, title: str = "", keys: Iterable[str] = (), lang: str = "") -> str:
    """A complete HTML page around ``body_html`` (already safe HTML)."""
    key_list = " ".join(k for k in keys if k)
    lang_attr = f' lang="{_html.escape(lang, quote=True)}"' if lang else ""
    return (
        "<!DOCTYPE html>\n"
        f"<html{lang_attr}><head><meta charset=\"utf-8\">"
        f"<meta http-equiv=\"Content-Security-Policy\" content=\"{_CSP}\">"
        f"<meta name=\"blindrss-keys\" content=\"{_html.escape(key_list, quote=True)}\">"
        f"<title>{_html.escape(title or '')}</title>"
        f"<style>{_CSS}</style></head>\n"
        f"<body>\n{body_html or ''}\n</body></html>"
    )
