from unittest import mock

import wx

from core import article_extractor
from core import article_html
from gui import article_view


# ----------------------------------------------------------------- sanitize_html

def test_sanitize_removes_scripts_styles_and_event_handlers():
    out = article_html.sanitize_html(
        '<p onclick="evil()" style="color:red">Hi<script>alert(1)</script></p>'
        '<style>p{}</style><iframe src="https://x"></iframe><form><input></form>'
    )
    assert "<p>Hi</p>" in out
    for bad in ("script", "alert", "onclick", "style", "iframe", "input", "form"):
        assert bad not in out


def test_sanitize_makes_links_absolute_and_drops_unsafe_schemes():
    out = article_html.sanitize_html(
        '<a href="/a/b">rel</a> <a href="javascript:alert(1)">js</a> <a href="#sec">anchor</a>'
        ' <a href="data:text/html,x">data</a>',
        base_url="https://example.com/news/1",
    )
    assert 'href="https://example.com/a/b"' in out
    assert "javascript" not in out
    assert 'href="#sec"' in out
    assert "data:text" not in out
    # The text of links without a safe target stays readable, as plain text.
    assert "js" in out and "data" in out
    assert out.count("<a ") == 2


def test_sanitize_keeps_structure_for_screen_readers():
    out = article_html.sanitize_html(
        '<div class="x"><h2 id="a">Section</h2><ul><li>One</li></ul>'
        '<table><tr><th scope="col">A</th></tr><tr><td>1</td></tr></table>'
        '<font color="red">plain</font></div>'
    )
    assert "<h2>Section</h2>" in out
    assert "<li>One</li>" in out
    assert '<th scope="col">A</th>' in out
    assert "<font" not in out and "plain" in out
    assert 'class=' not in out and 'id=' not in out


def test_sanitize_drops_images_but_names_image_links():
    out = article_html.sanitize_html(
        '<p><img src="https://t/pixel.gif" alt=""></p>'
        '<a href="https://e.com/x"><img src="a.png" alt="Show photo"></a>'
        '<a href="https://e.com/y"><img src="b.png" alt="b.png"></a>'
    )
    assert "<img" not in out
    assert ">Show photo</a>" in out
    assert "e.com/y" not in out  # a link without any name is removed


# ----------------------------------------------------------------- text_to_html

def test_text_to_html_paragraphs_lists_links_and_escaping():
    out = article_html.text_to_html(
        "Title line\nFirst <para> & more.\n- one\n- two\n\nSee https://example.com/x?a=1&b=2.\n" + "-" * 40,
        first_line_heading=True,
    )
    assert out.startswith("<h1>Title line</h1>")
    assert "<p>First &lt;para&gt; &amp; more.</p>" in out
    assert "<ul><li>one</li><li>two</li></ul>" in out
    assert '<a href="https://example.com/x?a=1&amp;b=2">' in out
    assert "</a>.</p>" in out  # trailing dot is not part of the link
    assert "-----" not in out


def test_article_header_html_links_url():
    out = article_html.article_header_html("T <1>", ["Author: A"], link_label="Link: {url}", url="https://e.com/a")
    assert "<h1>T &lt;1&gt;</h1>" in out
    assert "<p>Author: A</p>" in out
    assert '<p>Link: <a href="https://e.com/a">https://e.com/a</a></p>' in out


def test_chapter_item_html():
    assert article_html.chapter_item_html("01:00", "Intro") == "<li>01:00  Intro</li>"
    item = article_html.chapter_item_html("02:00", "Part", "javascript:x")
    assert "<a" not in item


# ----------------------------------------------------------------- filter_html_to_text

_BODY = (
    "<h2>Main section</h2>"
    "<p>This paragraph is real article content that survived cleanup.</p>"
    "<h2>Newsletter</h2>"
    "<p>Subscribe to our newsletter for more great stuff every day.</p>"
    "<ul><li>A list item that is part of the article text.</li></ul>"
)


def test_filter_keeps_only_blocks_in_cleaned_text():
    text = ("This paragraph is real article content that survived cleanup.\n"
            "- A list item that is part of the article text.")
    out = article_html.filter_html_to_text(_BODY, text)
    assert out is not None
    assert "<h2>Main section</h2>" in out  # heading of a kept paragraph
    assert "real article content" in out
    assert "<li>A list item" in out
    assert "Newsletter" not in out and "Subscribe" not in out


def test_filter_returns_none_when_html_does_not_cover_text():
    text = "Completely different text that the extracted HTML does not contain at all, " * 3
    assert article_html.filter_html_to_text(_BODY, text) is None


def test_first_heading_text():
    assert article_html.first_heading_text("<h1>A &amp; <b>B</b></h1><h1>C</h1>") == "A & B"
    assert article_html.first_heading_text("<p>x</p>") == ""


def test_strip_leading_title():
    assert article_html.strip_leading_title("<h1>My Title</h1><p>x</p>", "my  title") == "<p>x</p>"
    assert article_html.strip_leading_title("<p>x</p>", "My Title") == "<p>x</p>"


# ----------------------------------------------------------------- document / RenderedText

def test_build_document_has_csp_keys_and_escaped_title():
    doc = article_html.build_document("<p>x</p>", title="A <b>", keys=["f5", "ctrl+n"])
    assert doc.startswith("<!DOCTYPE html>")
    assert "Content-Security-Policy" in doc and "default-src 'none'" in doc
    assert '<meta name="blindrss-keys" content="f5 ctrl+n">' in doc
    assert "<title>A &lt;b&gt;</title>" in doc
    assert "<p>x</p>" in doc


def test_rendered_text_is_a_string_and_loses_html_when_changed():
    rt = article_html.RenderedText("hello", "<p>hello</p>")
    assert rt == "hello" and isinstance(rt, str)
    assert article_html.html_of(rt) == "<p>hello</p>"
    assert article_html.html_of(rt + "!") == ""
    assert article_html.html_of("plain") == ""


# ----------------------------------------------------------------- extractor

_FEED_HTML = (
    "<h2>Background</h2><p>The council approved the new budget after a long debate on Monday evening.</p>"
    '<p>Read the <a href="https://example.com/docs/budget.pdf">full budget document</a> for all the details and numbers.</p>'
    "<ul><li>Schools get more money than last year.</li><li>Roads are repaired in spring.</li></ul>"
)


def test_render_full_article_with_html_keeps_text_and_adds_structure():
    with mock.patch.object(article_extractor, "extract_full_article", return_value=None):
        plain = article_extractor.render_full_article(
            "", fallback_html=_FEED_HTML, fallback_title="Budget", fallback_author="Reporter")
        rich = article_extractor.render_full_article(
            "", fallback_html=_FEED_HTML, fallback_title="Budget", fallback_author="Reporter", with_html=True)
    assert isinstance(rich, article_html.RenderedText)
    assert str(rich) == plain
    html = rich.html
    assert "<h1>Budget</h1>" in html
    assert "Reporter" in html
    assert "<h2>Background</h2>" in html
    assert "<li>" in html
    assert '<a href="https://example.com/docs/budget.pdf">full budget document</a>' in html
    assert "<script" not in html


def test_render_full_article_without_html_returns_plain_str():
    out = article_extractor.render_full_article("", fallback_html=_FEED_HTML, fallback_title="Budget")
    assert type(out) is str


# ----------------------------------------------------------------- article view helpers

def test_combo_from_accel_matches_page_script_names():
    assert article_view.combo_from_accel(wx.ACCEL_CTRL, ord("N")) == "ctrl+n"
    assert article_view.combo_from_accel(wx.ACCEL_NORMAL, wx.WXK_F5) == "f5"
    assert article_view.combo_from_accel(wx.ACCEL_SHIFT, wx.WXK_F5) == "shift+f5"
    assert article_view.combo_from_accel(wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("F")) == "ctrl+shift+f"
    assert article_view.combo_from_accel(wx.ACCEL_CTRL | wx.ACCEL_ALT, ord("1")) == "ctrl+alt+1"
    assert article_view.combo_from_accel(wx.ACCEL_NORMAL, wx.WXK_DELETE) == "delete"
    assert article_view.combo_from_accel(wx.ACCEL_NORMAL, wx.WXK_NUMPAD5) == ""


class _Accel:
    def __init__(self, flags, code):
        self.flags, self.code = flags, code

    def GetFlags(self):
        return self.flags

    def GetKeyCode(self):
        return self.code


class _Item:
    def __init__(self, accel=None, sub=None):
        self.accel, self.sub = accel, sub

    def GetSubMenu(self):
        return self.sub

    def GetAccel(self):
        return self.accel


class _Menu:
    def __init__(self, *items):
        self.items = list(items)

    def GetMenuItems(self):
        return self.items


class _Bar:
    def __init__(self, *menus):
        self.menus = list(menus)

    def GetMenuCount(self):
        return len(self.menus)

    def GetMenu(self, i):
        return self.menus[i]


def test_menu_shortcuts_collects_accelerators_from_submenus():
    new_item = _Item(_Accel(wx.ACCEL_CTRL, ord("N")))
    read_item = _Item(_Accel(wx.ACCEL_NORMAL, wx.WXK_F5))
    bar = _Bar(_Menu(new_item, _Item(), _Item(sub=_Menu(read_item))))
    found = article_view.menu_shortcuts(bar)
    assert found == {"ctrl+n": new_item, "f5": read_item}
    assert article_view.menu_shortcuts(None) == {}


def test_offset_of_block_finds_line_start():
    text = "Title: T\nAuthor: A\n\nFirst para.\nSecond   para here.\n"
    assert article_view.offset_of_block(text, "Second para here.") == text.index("Second")
    assert article_view.offset_of_block(text, "First para.") == text.index("First")
    assert article_view.offset_of_block(text, "missing") is None
    assert article_view.offset_of_block(text, "") is None


def test_filter_ignores_whitespace_differences_around_inline_tags():
    body = '<p>See <a href="https://e.com">the docs</a>. Then<br>continue reading here.</p>'
    text = "See the docs. Then\ncontinue reading here."
    out = article_html.filter_html_to_text(body, text)
    assert out is not None and "the docs</a>." in out


class _Resp:
    def __init__(self, raw, content_type, encoding):
        self.content = raw
        self.headers = {"Content-Type": content_type}
        self.encoding = encoding
        self.apparent_encoding = "utf-8"

    @property
    def text(self):
        return self.content.decode(self.encoding, errors="replace")


def test_decode_html_response_does_not_turn_utf8_into_mojibake():
    page = "<html><head><title>What’s new</title></head><body>Žluťoučký kůň</body></html>"
    # No charset anywhere: requests would say ISO-8859-1.
    r = _Resp(page.encode("utf-8"), "text/html", "ISO-8859-1")
    assert "What’s new" in article_extractor._decode_html_response(r)
    # <meta charset> wins over the guess.
    r = _Resp(('<meta charset="windows-1250">' + page).encode("cp1250", errors="replace"), "text/html", "ISO-8859-1")
    assert "Žluťoučký kůň" in article_extractor._decode_html_response(r)
    # A charset sent by the server is used as is.
    r = _Resp(page.encode("utf-8"), "text/html; charset=utf-8", "utf-8")
    assert "Žluťoučký kůň" in article_extractor._decode_html_response(r)


def test_filter_keeps_short_lines_and_code_next_to_kept_paragraphs():
    body = ("<p>Editors:</p><p>This paragraph is real article content in the text.</p>"
            "<pre>x = 1\ny = 2</pre><p>Another long paragraph that is part of the text too.</p>"
            "<h2>Related</h2><p>Boilerplate teaser that was removed from the text.</p><pre>ad()</pre>")
    text = ("This paragraph is real article content in the text.\n"
            "Another long paragraph that is part of the text too.")
    out = article_html.filter_html_to_text(body, text)
    assert out is not None
    assert "Editors:" in out and "x = 1" in out
    assert "Related" not in out and "Boilerplate" not in out and "ad()" not in out
