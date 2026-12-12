"""Article pane: a real web page (Edge WebView2 = Chromium) with a plain-text fallback.

In the web view screen readers use their browse mode, so the article can be read and
navigated like any web page: headings (H, 1-6), links (K), lists (L), paragraphs, tables.

``ArticleView`` keeps the small ``wx.TextCtrl`` API the main window uses (SetValue,
GetValue, AppendText, Clear, Get/SetInsertionPoint), so the rest of the app keeps working
with plain text. Values that are ``article_html.RenderedText`` carry structured HTML in
``.html``; other text is turned into paragraphs and links.

WebView2 keeps keystrokes inside the page, so application shortcuts (menu accelerators,
Alt / F10 for the menu bar) are forwarded from the page by a small user script.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
from typing import Callable, Iterable, Optional

import wx

from core import article_html
from core.i18n import _

log = logging.getLogger(__name__)

try:
    import wx.html2 as html2
except Exception:  # pragma: no cover - wx built without webview
    html2 = None

_SCRIPT_HANDLER = "blindrss"

# Forwards application shortcuts from the page to the window. The list of shortcuts comes
# from <meta name="blindrss-keys"> of each article page (built from the menu accelerators).
_KEY_SCRIPT = r"""
(function () {
    if (window.__blindrssKeys) { return; }
    window.__blindrssKeys = true;
    var NAMES = {8: 'backspace', 9: 'tab', 13: 'enter', 27: 'escape', 32: 'space', 33: 'pageup',
                 34: 'pagedown', 35: 'end', 36: 'home', 37: 'left', 38: 'up', 39: 'right',
                 40: 'down', 45: 'insert', 46: 'delete'};
    function keyName(e) {
        var c = e.keyCode;
        if (c >= 65 && c <= 90) { return String.fromCharCode(c + 32); }
        if (c >= 48 && c <= 57) { return String.fromCharCode(c); }
        if (c >= 112 && c <= 123) { return 'f' + (c - 111); }
        return NAMES[c] || '';
    }
    function shortcuts() {
        var m = document.querySelector('meta[name="blindrss-keys"]');
        return ' ' + (m ? m.getAttribute('content') : '') + ' ';
    }
    function send(msg) {
        try { window.blindrss.postMessage(msg); } catch (err) {}
    }
    var altAlone = false;
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Alt') { altAlone = !e.ctrlKey && !e.shiftKey && !e.metaKey; return; }
        altAlone = false;
        var k = keyName(e);
        if (!k) { return; }
        var combo = (e.ctrlKey ? 'ctrl+' : '') + (e.altKey ? 'alt+' : '') + (e.shiftKey ? 'shift+' : '') + k;
        var msg = null;
        if (shortcuts().indexOf(' ' + combo + ' ') >= 0) { msg = 'key:' + combo; }
        else if (e.altKey && !e.ctrlKey && !e.shiftKey && /^[a-z0-9]$/.test(k)) { msg = 'menu:' + k; }
        else if (combo === 'f10') { msg = 'menu:'; }
        if (msg !== null) {
            e.preventDefault();
            e.stopPropagation();
            send(msg);
        }
    }, true);
    document.addEventListener('keyup', function (e) {
        if (e.key === 'Alt' && altAlone) {
            altAlone = false;
            e.preventDefault();
            send('menu:');
        }
    }, true);
    window.addEventListener('blur', function () { altAlone = false; });
})();
"""

# Text of the block that holds the caret/selection (to start reading aloud from there).
_CARET_BLOCK_SCRIPT = r"""
(function () {
    var s = window.getSelection();
    if (!s || !s.rangeCount || !s.anchorNode) { return ''; }
    var n = s.anchorNode;
    var el = n.nodeType === 1 ? n : n.parentElement;
    var b = el && el.closest('p,li,h1,h2,h3,h4,h5,h6,blockquote,pre,td,th,dd,dt,figcaption');
    return b ? (b.textContent || '').slice(0, 300) : '';
})()
"""

_KEY_NAMES = {
    wx.WXK_BACK: "backspace", wx.WXK_TAB: "tab", wx.WXK_RETURN: "enter", wx.WXK_ESCAPE: "escape",
    wx.WXK_SPACE: "space", wx.WXK_PAGEUP: "pageup", wx.WXK_PAGEDOWN: "pagedown", wx.WXK_END: "end",
    wx.WXK_HOME: "home", wx.WXK_LEFT: "left", wx.WXK_UP: "up", wx.WXK_RIGHT: "right",
    wx.WXK_DOWN: "down", wx.WXK_INSERT: "insert", wx.WXK_DELETE: "delete",
}
for _i in range(1, 13):
    _KEY_NAMES[getattr(wx, f"WXK_F{_i}")] = f"f{_i}"
del _i

WM_SYSCOMMAND = 0x0112
SC_KEYMENU = 0xF100


def combo_from_accel(flags: int, keycode: int) -> str:
    """"ctrl+shift+f" style name of a wx accelerator, matching the page script ('' if unsupported)."""
    try:
        keycode = int(keycode)
    except (TypeError, ValueError):
        return ""
    if ord("A") <= keycode <= ord("Z") or ord("a") <= keycode <= ord("z") or ord("0") <= keycode <= ord("9"):
        name = chr(keycode).lower()
    else:
        name = _KEY_NAMES.get(keycode, "")
    if not name:
        return ""
    mods = ""
    if flags & wx.ACCEL_CTRL:
        mods += "ctrl+"
    if flags & wx.ACCEL_ALT:
        mods += "alt+"
    if flags & wx.ACCEL_SHIFT:
        mods += "shift+"
    return mods + name


def menu_shortcuts(menubar) -> dict:
    """{combo: menu item} for all menu items with an accelerator (submenus included)."""
    found: dict = {}

    def walk(menu):
        try:
            items = menu.GetMenuItems()
        except Exception:
            return
        for item in items:
            sub = item.GetSubMenu()
            if sub is not None:
                walk(sub)
                continue
            try:
                accel = item.GetAccel()
            except Exception:
                accel = None
            if accel is None:
                continue
            combo = combo_from_accel(accel.GetFlags(), accel.GetKeyCode())
            if combo and combo not in found:
                found[combo] = item

    if menubar is None:
        return found
    for i in range(menubar.GetMenuCount()):
        walk(menubar.GetMenu(i))
    return found


def web_backend_available() -> bool:
    if html2 is None:
        return False
    try:
        return bool(html2.WebView.IsBackendAvailable(html2.WebViewBackendEdge))
    except Exception:
        return False


def _normalize_ws(text: str) -> str:
    return " ".join(str(text or "").split())


def offset_of_block(text: str, block: str) -> Optional[int]:
    """Offset in ``text`` where the line holding ``block`` (text of a page block) starts."""
    block = _normalize_ws(block)
    if not block or not text:
        return None
    probe = block[:60]
    pos = text.find(probe)
    if pos < 0:
        # Whitespace may differ between the page and the text; compare line by line.
        start = 0
        for line in text.split("\n"):
            if probe and _normalize_ws(line).startswith(probe[:40]):
                return start
            start += len(line) + 1
        return None
    return text.rfind("\n", 0, pos) + 1


class ArticleView(wx.Panel):
    """Article content pane with a TextCtrl-like API."""

    def __init__(
        self,
        parent,
        *,
        use_web: bool = True,
        user_data_dir: str = "",
        extra_shortcuts: Iterable[str] = (),
        on_shortcut: Optional[Callable[[str], bool]] = None,
    ):
        super().__init__(parent, style=wx.TAB_TRAVERSAL | wx.BORDER_NONE)
        self._text = ""
        self._body = ""
        self._title = ""
        self._loading = False
        self._extra_shortcuts = [s for s in extra_shortcuts if s]
        self._on_shortcut = on_shortcut
        self._shortcut_items: Optional[dict] = None
        self._focus_handlers: list = []
        self.web = None
        self.text_ctrl = None

        sizer = wx.BoxSizer(wx.VERTICAL)
        if use_web and web_backend_available():
            self.web = self._create_web(user_data_dir)
        if self.web is not None:
            sizer.Add(self.web, 1, wx.EXPAND)
            self._inner = self.web
        else:
            self.text_ctrl = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2)
            sizer.Add(self.text_ctrl, 1, wx.EXPAND)
            self._inner = self.text_ctrl
        self.SetSizer(sizer)
        self._inner.Bind(wx.EVT_SET_FOCUS, self._on_inner_focus)
        if self.web is not None:
            self._render()

    # ------------------------------------------------------------------ setup
    def _create_web(self, user_data_dir: str):
        if user_data_dir and not os.environ.get("WEBVIEW2_USER_DATA_FOLDER"):
            # Must be set before the first WebView of this process is created.
            try:
                os.makedirs(user_data_dir, exist_ok=True)
                os.environ["WEBVIEW2_USER_DATA_FOLDER"] = user_data_dir
            except OSError:
                log.debug("Could not prepare the WebView2 data folder", exc_info=True)
        try:
            web = html2.WebView.New(self, backend=html2.WebViewBackendEdge)
        except Exception:
            log.warning("Web article view is not available; using plain text", exc_info=True)
            return None
        for name, value in (("EnableBrowserAcceleratorKeys", False), ("EnableAccessToDevTools", False)):
            try:
                getattr(web, name)(value)
            except Exception:
                pass
        try:
            if web.AddScriptMessageHandler(_SCRIPT_HANDLER):
                web.Bind(html2.EVT_WEBVIEW_SCRIPT_MESSAGE_RECEIVED, self._on_script_message)
                web.AddUserScript(_KEY_SCRIPT)
        except Exception:
            log.debug("Could not install the article view shortcut script", exc_info=True)
        web.Bind(html2.EVT_WEBVIEW_NAVIGATING, self._on_navigating)
        web.Bind(html2.EVT_WEBVIEW_NEWWINDOW, self._on_new_window)
        web.Bind(html2.EVT_WEBVIEW_LOADED, self._on_loaded)
        web.Bind(html2.EVT_WEBVIEW_ERROR, self._on_loaded)
        return web

    @property
    def is_web(self) -> bool:
        return self.web is not None

    # ------------------------------------------------------------------ wx.TextCtrl-like API
    def SetName(self, name):  # noqa: N802 (wx naming)
        super().SetName(name)
        try:
            self._inner.SetName(name)
        except Exception:
            pass

    def SetValue(self, value):  # noqa: N802
        """Show ``value``; a ``RenderedText`` shows its HTML, other text becomes paragraphs."""
        self.SetContent(value, article_html.html_of(value) or None)

    def SetContent(self, text, body_html: Optional[str] = None, *, title: Optional[str] = None):  # noqa: N802
        self._text = str(text or "")
        if self.text_ctrl is not None:
            self.text_ctrl.SetValue(self._text)
            return
        if body_html is None:
            multi = "\n" in self._text.strip()
            body_html = article_html.text_to_html(self._text, first_line_heading=multi)
        self._body = body_html
        if title is None:
            title = article_html.first_heading_text(body_html) or self._first_line(self._text)
        self._title = title
        self._render()

    def GetValue(self) -> str:  # noqa: N802
        if self.text_ctrl is not None:
            return self.text_ctrl.GetValue()
        return self._text

    def Clear(self):  # noqa: N802
        self.SetContent("", "")

    def AppendText(self, text):  # noqa: N802
        self.AppendContent(text, article_html.html_of(text) or None)

    def AppendContent(self, text, body_html: Optional[str] = None):  # noqa: N802
        text = str(text or "")
        if self.text_ctrl is not None:
            self.text_ctrl.AppendText(text)
            return
        self._text += text
        if body_html is None:
            body_html = article_html.text_to_html(text)
        self._body = (self._body + "\n" + body_html) if self._body else body_html
        if self._loading:
            # The page is not there yet: render it again with the new part.
            self._render()
            return
        # Insert into the live page so a screen reader keeps its reading position.
        script = "document.body.insertAdjacentHTML('beforeend', %s);" % json.dumps(body_html)
        try:
            if hasattr(self.web, "RunScriptAsync"):
                self.web.RunScriptAsync(script)
            else:
                self.web.RunScript(script)
        except Exception:
            self._render()

    def SetInsertionPoint(self, pos):  # noqa: N802
        if self.text_ctrl is not None:
            self.text_ctrl.SetInsertionPoint(pos)
        # A new web page always starts at the top.

    def GetInsertionPoint(self) -> int:  # noqa: N802
        if self.text_ctrl is not None:
            return self.text_ctrl.GetInsertionPoint()
        try:
            ok, block = self.web.RunScript(_CARET_BLOCK_SCRIPT)
        except Exception:
            return 0
        if not ok:
            return 0
        pos = offset_of_block(self._text, str(block or ""))
        return pos or 0

    def SetFocus(self):  # noqa: N802
        try:
            self._inner.SetFocus()
        except Exception:
            super().SetFocus()

    # ------------------------------------------------------------------ focus
    def BindFocus(self, handler):  # noqa: N802
        """Call ``handler(event)`` when the content (page or text) gets the keyboard focus."""
        self._focus_handlers.append(handler)

    def _on_inner_focus(self, event):
        handled = False
        for handler in list(self._focus_handlers):
            try:
                handler(event)
                handled = True
            except Exception:
                log.exception("Article view focus handler failed")
        if not handled:
            event.Skip()

    def OwnsWindow(self, win) -> bool:  # noqa: N802
        """True if ``win`` is this view or a window inside it."""
        while win is not None:
            if win is self:
                return True
            try:
                win = win.GetParent()
            except Exception:
                return False
        return False

    # ------------------------------------------------------------------ rendering
    @staticmethod
    def _first_line(text: str) -> str:
        for line in str(text or "").split("\n"):
            line = line.strip()
            if line:
                return line[:150]
        return ""

    def _shortcuts(self) -> dict:
        if self._shortcut_items is None:
            frame = wx.GetTopLevelParent(self)
            menubar = frame.GetMenuBar() if frame is not None and hasattr(frame, "GetMenuBar") else None
            if menubar is None:
                return {}
            self._shortcut_items = menu_shortcuts(menubar)
        return self._shortcut_items

    def refresh_shortcuts(self):
        """Read the menu accelerators again (after the menu bar changed)."""
        self._shortcut_items = None

    def _render(self):
        if self.web is None:
            return
        keys = list(self._shortcuts().keys()) + self._extra_shortcuts
        doc = article_html.build_document(self._body, title=self._title or _("Article Content"), keys=keys)
        self._loading = True
        try:
            self.web.SetPage(doc, "")
        except Exception:
            log.exception("Could not show the article page")

    def _on_loaded(self, event):
        self._loading = False
        event.Skip()

    # ------------------------------------------------------------------ links
    @staticmethod
    def _is_internal(url: str) -> bool:
        return not url or url.startswith(("data:", "about:"))

    def _open_external(self, url: str):
        scheme = url.split(":", 1)[0].lower() if ":" in url else ""
        if scheme not in ("http", "https", "mailto", "ftp", "tel"):
            return
        try:
            wx.LaunchDefaultBrowser(url)
        except Exception:
            log.exception("Could not open link")

    def _on_navigating(self, event):
        url = event.GetURL() or ""
        if self._is_internal(url):
            event.Skip()
            return
        # Links open in the default browser; the pane always shows the article.
        event.Veto()
        wx.CallAfter(self._open_external, url)

    def _on_new_window(self, event):
        url = event.GetURL() or ""
        if not self._is_internal(url):
            wx.CallAfter(self._open_external, url)

    # ------------------------------------------------------------------ shortcuts
    def _on_script_message(self, event):
        msg = event.GetString() or ""
        if msg.startswith("key:"):
            wx.CallAfter(self._run_shortcut, msg[4:])
        elif msg.startswith("menu:"):
            wx.CallAfter(self._open_menu, msg[5:])

    def _run_shortcut(self, combo: str):
        item = self._shortcuts().get(combo)
        frame = wx.GetTopLevelParent(self)
        if item is not None and frame is not None:
            try:
                if not item.IsEnabled():
                    return
                evt = wx.CommandEvent(wx.wxEVT_MENU, item.GetId())
                evt.SetEventObject(frame)
                if item.IsCheckable():
                    item.Check(not item.IsChecked())
                    evt.SetInt(1 if item.IsChecked() else 0)
                frame.GetEventHandler().ProcessEvent(evt)
            except Exception:
                log.exception("Could not run shortcut %s", combo)
            return
        if self._on_shortcut is not None:
            try:
                self._on_shortcut(combo)
            except Exception:
                log.exception("Could not run shortcut %s", combo)

    def _open_menu(self, letter: str):
        """Open the menu bar (Alt / F10) or the menu with mnemonic ``letter`` (Alt+letter)."""
        frame = wx.GetTopLevelParent(self)
        if frame is None:
            return
        try:
            ctypes.windll.user32.PostMessageW(frame.GetHandle(), WM_SYSCOMMAND, SC_KEYMENU,
                                              ord(letter) if letter else 0)
        except Exception:
            log.debug("Could not open the menu bar", exc_info=True)
