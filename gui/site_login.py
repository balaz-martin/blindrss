"""Login window for site accounts (Tools > Site Logins).

The window runs in its own process (``BlindRSS.exe --site-login ...``) with an
embedded Microsoft Edge WebView2 browser. The user logs in on the real web page;
on "Save login" the window reads every cookie of the account's domains through
the browser's DevTools protocol (this includes HttpOnly and session cookies that
are never written to disk) and hands them back to the main process through an
encrypted temp file.

A separate process keeps the DevTools port open only while the login window is
open and lets WebView2 shut down cleanly when it closes.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import subprocess
import sys
import time
import uuid

import wx
import wx.html2 as html2

from core import site_accounts
from core.i18n import _

log = logging.getLogger(__name__)

LOGIN_ARG = "--site-login"

_SCRIPT_HANDLER = "blindrss"
_SHORTCUT_SCRIPT = """
document.addEventListener('keydown', function (e) {
    if (!e.ctrlKey || e.altKey || e.shiftKey || !window.blindrss) { return; }
    var k = (e.key || '').toLowerCase();
    if (k === 's' || k === 'l') {
        e.preventDefault();
        e.stopPropagation();
        window.blindrss.postMessage(k === 's' ? 'save' : 'address');
    }
}, true);
"""

EXIT_SAVED = 0
EXIT_CANCELLED = 3
EXIT_NO_WEBVIEW = 4
EXIT_CONSENT_FAILED = 5

AUTO_CONSENT_TIMEOUT_S = 45

_CONSENT_SCRIPT = r"""
(function () {
    if (window.__blindrssConsent) { return '0'; }
    var clicked = 0;
    try {
        if (window.Didomi && typeof Didomi.setUserAgreeToAll === 'function') {
            Didomi.setUserAgreeToAll();
            clicked++;
        }
    } catch (e) {}
    var words = ['souhlasím', 'souhlasím a pokračovat', 'přijmout vše', 'přijmout všechny', 'přijmout a zavřít',
                 'povolit vše', 'povolit všechny', 'accept all', 'accept all cookies', 'i agree', 'agree',
                 'agree and close', 'allow all', 'accept and continue', 'zustimmen', 'alle akzeptieren',
                 'súhlasím', 'prijať všetko', 'akceptuję', 'zaakceptuj wszystko'];
    function textOf(el) {
        return ((el.innerText || el.value || el.getAttribute('aria-label') || '') + '').trim().toLowerCase();
    }
    function visit(root, depth) {
        if (!root || depth > 6) { return false; }
        var els = root.querySelectorAll('button, a, [role=button], input[type=button], input[type=submit]');
        for (var i = 0; i < els.length; i++) {
            var t = textOf(els[i]);
            if (t && t.length < 40 && words.indexOf(t) >= 0 && els[i].getClientRects().length) {
                els[i].click();
                clicked++;
                return true;
            }
        }
        var all = root.querySelectorAll('*');
        for (var j = 0; j < all.length; j++) {
            if (all[j].shadowRoot && visit(all[j].shadowRoot, depth + 1)) { return true; }
        }
        var frames = root.querySelectorAll('iframe');
        for (var k = 0; k < frames.length; k++) {
            try { if (visit(frames[k].contentDocument, depth + 1)) { return true; } } catch (e) {}
        }
        return false;
    }
    try { if (!clicked) { visit(document, 0); } } catch (e) {}
    if (clicked) { window.__blindrssConsent = true; }
    return String(clicked);
})()
"""


class LoginResult:
    def __init__(self, status: str, cookies: list | None = None, error: str = ""):
        self.status = status  # "saved", "cancelled", "no_webview", "consent_failed", "error"
        self.cookies = cookies or []
        self.error = error


# --------------------------------------------------------------------------- parent side

def webview_available() -> bool:
    try:
        return bool(html2.WebView.IsBackendAvailable(html2.WebViewBackendEdge))
    except Exception:
        return False


def _self_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable]
    main_py = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py")
    return [sys.executable, main_py]


def run_login_process(account: site_accounts.SiteAccount, url: str | None = None,
                      auto_consent: bool = False) -> LoginResult:
    """Open the login window for ``account`` and wait until it closes (call from a worker thread).

    With ``auto_consent`` the window accepts the site's cookie consent by itself, saves the
    cookies and closes.
    """
    os.makedirs(site_accounts.ACCOUNTS_DIR, exist_ok=True)
    out_path = os.path.join(site_accounts.ACCOUNTS_DIR, f"login-{uuid.uuid4().hex}.tmp")
    cmd = _self_command() + [
        LOGIN_ARG,
        "--url", url or account.effective_login_url(),
        "--domains", ",".join(account.domains),
        "--name", account.name,
        "--out", out_path,
    ]
    if auto_consent:
        cmd.append("--auto-consent")
    try:
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL)
        code = proc.returncode
        if code == EXIT_CANCELLED:
            return LoginResult("cancelled")
        if code == EXIT_NO_WEBVIEW:
            return LoginResult("no_webview")
        if code == EXIT_CONSENT_FAILED:
            return LoginResult("consent_failed")
        if not os.path.exists(out_path):
            return LoginResult("error", error=f"exit code {code}")
        data = site_accounts.read_protected_json(out_path)
        return LoginResult("saved", cookies=list((data or {}).get("cookies") or []))
    except Exception as e:
        log.exception("Login window failed")
        return LoginResult("error", error=str(e))
    finally:
        try:
            os.remove(out_path)
        except OSError:
            pass


# --------------------------------------------------------------------------- child side

def _devtools_port(profile_dir: str, timeout_s: float = 15.0) -> int | None:
    path = os.path.join(profile_dir, "EBWebView", "DevToolsActivePort")
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with open(path, "r", encoding="ascii") as f:
                first = f.readline().strip()
            if first.isdigit():
                return int(first)
        except OSError:
            pass
        time.sleep(0.1)
    return None


async def _cdp_get_cookies(port: int) -> list[dict]:
    import aiohttp

    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(f"http://127.0.0.1:{port}/json/version") as r:
            ws_url = (await r.json(content_type=None))["webSocketDebuggerUrl"]
        async with session.ws_connect(ws_url, max_msg_size=0) as ws:
            await ws.send_json({"id": 1, "method": "Storage.getCookies"})
            while True:
                msg = await ws.receive_json()
                if msg.get("id") == 1:
                    if "error" in msg:
                        raise RuntimeError(str(msg["error"]))
                    return list((msg.get("result") or {}).get("cookies") or [])


def read_browser_cookies(profile_dir: str, domains: list[str]) -> list[dict]:
    port = _devtools_port(profile_dir, timeout_s=5.0)
    if not port:
        raise RuntimeError("DevTools port not available")
    raw = asyncio.run(_cdp_get_cookies(port))
    cookies = [c for c in (site_accounts.cookie_from_cdp(d) for d in raw) if c]
    return site_accounts.filter_cookies(cookies, domains)


def main(argv: list[str]) -> int:
    """Entry point of the login window process."""
    parser = argparse.ArgumentParser(prog="BlindRSS " + LOGIN_ARG)
    parser.add_argument(LOGIN_ARG, action="store_true")
    parser.add_argument("--url", required=True)
    parser.add_argument("--domains", required=True)
    parser.add_argument("--name", default="")
    parser.add_argument("--out", required=True)
    parser.add_argument("--auto-consent", action="store_true")
    args, _unknown = parser.parse_known_args(argv)

    domains = site_accounts.parse_domains(args.domains)
    profile_dir = site_accounts.BROWSER_PROFILE_DIR
    os.makedirs(profile_dir, exist_ok=True)
    try:
        os.remove(os.path.join(profile_dir, "EBWebView", "DevToolsActivePort"))
    except OSError:
        pass
    # Must be set before the first WebView is created in this process.
    os.environ["WEBVIEW2_USER_DATA_FOLDER"] = profile_dir
    os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = "--remote-debugging-port=0"

    from core import i18n

    app = wx.App(False)
    i18n.install_wx_translations()

    if not webview_available():
        wx.MessageBox(
            _("The login window needs the Microsoft Edge WebView2 Runtime. Install it from Microsoft, "
              "or import cookies from a browser or a file instead."),
            _("Site Logins"),
            wx.ICON_ERROR,
        )
        return EXIT_NO_WEBVIEW

    result = {"saved": False, "consent_failed": False}
    frame = LoginFrame(args.name or (domains[0] if domains else ""), args.url, domains, profile_dir, args.out, result,
                       auto_consent=args.auto_consent)
    frame.Show()
    app.MainLoop()
    if result["saved"]:
        return EXIT_SAVED
    return EXIT_CONSENT_FAILED if result["consent_failed"] else EXIT_CANCELLED


class LoginFrame(wx.Frame):
    def __init__(self, name, url, domains, profile_dir, out_path, result: dict, auto_consent: bool = False):
        title = _("Cookie consent: {name}") if auto_consent else _("Log in: {name}")
        super().__init__(None, title=title.format(name=name), size=(1100, 800))
        self.auto_consent = auto_consent
        self._auto_started = 0.0
        self._last_click = 0.0
        self._clicks = 0
        self._target_url = url
        self._reloads = 0
        self.domains = domains
        self.profile_dir = profile_dir
        self.out_path = out_path
        self.result = result
        self.saved = False
        self._first_load = True

        panel = wx.Panel(self)
        root = wx.BoxSizer(wx.VERTICAL)

        if auto_consent:
            info_text = _("Accepting the cookie consent of {domains} automatically. The window closes by itself; "
                          "if it does not, accept the consent on the page and press Save login (Ctrl+S).")
        else:
            info_text = _("Log in on the page below. When you are logged in, press Save login (Ctrl+S). "
                          "The login is used for: {domains}")
        info = wx.StaticText(panel, label=info_text.format(domains=", ".join(domains)))
        root.Add(info, 0, wx.ALL | wx.EXPAND, 6)

        bar = wx.BoxSizer(wx.HORIZONTAL)
        self.back_btn = wx.Button(panel, label=_("&Back"))
        bar.Add(self.back_btn, 0, wx.RIGHT, 4)
        bar.Add(wx.StaticText(panel, label=_("A&ddress:")), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        self.address = wx.TextCtrl(panel, value=url, style=wx.TE_PROCESS_ENTER)
        self.address.SetName(_("Address"))
        bar.Add(self.address, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        self.go_btn = wx.Button(panel, label=_("&Go"))
        bar.Add(self.go_btn, 0)
        root.Add(bar, 0, wx.LEFT | wx.RIGHT | wx.EXPAND, 6)

        self.web = html2.WebView.New(panel, url="about:blank", backend=html2.WebViewBackendEdge)
        self.web.SetName(_("Web page"))
        root.Add(self.web, 1, wx.ALL | wx.EXPAND, 6)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.status = wx.StaticText(panel, label=_("Loading..."))
        buttons.Add(self.status, 1, wx.ALIGN_CENTER_VERTICAL)
        self.save_btn = wx.Button(panel, label=_("&Save login"))
        self.cancel_btn = wx.Button(panel, wx.ID_CANCEL, _("Cancel"))
        buttons.Add(self.save_btn, 0, wx.RIGHT, 6)
        buttons.Add(self.cancel_btn, 0)
        root.Add(buttons, 0, wx.ALL | wx.EXPAND, 6)
        panel.SetSizer(root)

        self.back_btn.Bind(wx.EVT_BUTTON, lambda e: self.web.CanGoBack() and self.web.GoBack())
        self.go_btn.Bind(wx.EVT_BUTTON, self._on_go)
        self.address.Bind(wx.EVT_TEXT_ENTER, self._on_go)
        self.save_btn.Bind(wx.EVT_BUTTON, self._on_save)
        self.cancel_btn.Bind(wx.EVT_BUTTON, lambda e: self.Close())
        self.web.Bind(html2.EVT_WEBVIEW_LOADED, self._on_loaded)
        self.web.Bind(html2.EVT_WEBVIEW_TITLE_CHANGED, self._on_title)
        self.web.Bind(html2.EVT_WEBVIEW_NEWWINDOW, self._on_new_window)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.Bind(wx.EVT_ACTIVATE, self._on_activate)
        self._page_had_focus = False

        save_id, addr_id = wx.NewIdRef(), wx.NewIdRef()
        self.Bind(wx.EVT_MENU, self._on_save, id=save_id)
        self.Bind(wx.EVT_MENU, lambda e: (self.address.SetFocus(), self.address.SelectAll()), id=addr_id)
        self.SetAcceleratorTable(wx.AcceleratorTable([
            (wx.ACCEL_CTRL, ord("S"), save_id),
            (wx.ACCEL_CTRL, ord("L"), addr_id),
        ]))
        # WebView2 keeps keystrokes inside the page, so the accelerators above only work
        # while a wx control has focus. A small page script forwards the same shortcuts.
        try:
            if self.web.AddScriptMessageHandler(_SCRIPT_HANDLER):
                self.web.Bind(html2.EVT_WEBVIEW_SCRIPT_MESSAGE_RECEIVED, self._on_script_message)
                self.web.AddUserScript(_SHORTCUT_SCRIPT)
        except Exception:
            log.debug("Could not install the login window shortcut script", exc_info=True)
        self.web.LoadURL(url)
        self.Centre()
        if auto_consent:
            self._auto_started = time.time()
            self._auto_timer = wx.Timer(self)
            self.Bind(wx.EVT_TIMER, self._auto_step, self._auto_timer)
            self._auto_timer.Start(1500)

    # -- automatic cookie consent
    def _auto_step(self, event):
        if self.saved or not self:
            return
        now = time.time()
        url = self.web.GetCurrentURL() or ""
        if now - self._auto_started > AUTO_CONSENT_TIMEOUT_S:
            self._auto_timer.Stop()
            self.status.SetLabel(_("Could not accept the cookie consent automatically."))
            self.result["consent_failed"] = True
            self.Destroy()
            return
        if url in ("", "about:blank"):
            return
        # Pages full of ads never stop "loading"; only wait briefly for the first load.
        if self.web.IsBusy() and not self._clicks and now - self._auto_started < 6:
            return
        try:
            ok, res = self.web.RunScript(_CONSENT_SCRIPT)
            clicked = int(res) if ok and str(res).strip().isdigit() else 0
        except Exception:
            clicked = 0
        if clicked:
            self._clicks += clicked
            self._last_click = now
            self.status.SetLabel(_("Consent accepted, waiting for the page..."))
            return
        on_wall = site_accounts.is_consent_url(url)
        settled = now - max(self._last_click, self._auto_started) >= 4
        log.debug("auto-consent: url=%s wall=%s clicks=%s", url, on_wall, self._clicks)
        if on_wall and self._clicks and settled and self._reloads < 3:
            # Consent given but the wall page did not redirect: open the article again.
            self._reloads += 1
            self._last_click = now
            self.web.LoadURL(self._target_url)
            return
        if not on_wall and settled:
            self._auto_timer.Stop()
            if self._save(quiet=True):
                self.Destroy()
            else:
                self.result["consent_failed"] = True
                self.Destroy()

    def _focus_page(self):
        if self:
            self.web.SetFocus()

    def _on_activate(self, event):
        event.Skip()
        if not event.GetActive():
            focus = wx.Window.FindFocus()
            self._page_had_focus = focus is None or focus is self.web
            return
        # Coming back to the window: put the keyboard back into the page if it was there,
        # so the screen reader continues on the web page.
        if self._page_had_focus and not self._first_load:
            wx.CallLater(100, self._focus_page)

    def _on_script_message(self, event):
        msg = event.GetString()
        if msg == "save":
            wx.CallAfter(self._on_save, None)
        elif msg == "address":
            self.address.SetFocus()
            self.address.SelectAll()

    def _on_go(self, event):
        url = self.address.GetValue().strip()
        if url:
            if "://" not in url:
                url = "https://" + url
            self.web.LoadURL(url)

    def _on_loaded(self, event):
        if self.web.GetCurrentURL() in ("", "about:blank"):
            return
        try:
            self.address.SetValue(self.web.GetCurrentURL())
        except Exception:
            pass
        self.status.SetLabel(_("Page loaded: {title}").format(title=self.web.GetCurrentTitle() or ""))
        if self._first_load:
            self._first_load = False
            self._page_had_focus = True
            wx.CallLater(150, self._focus_page)

    def _on_title(self, event):
        title = event.GetString()
        if title:
            self.status.SetLabel(title)

    def _on_new_window(self, event):
        # Popups (e.g. "log in with ...") open in the same window so their cookies are captured.
        url = event.GetURL()
        if url:
            self.web.LoadURL(url)

    def _save(self, quiet: bool = False) -> bool:
        try:
            cookies = read_browser_cookies(self.profile_dir, self.domains)
        except Exception as e:
            log.exception("Could not read cookies from the login window")
            if quiet:
                return False
            wx.MessageBox(_("Could not read the login from the browser: {error}").format(error=e),
                          _("Site Logins"), wx.ICON_ERROR, self)
            return False
        if not cookies and quiet:
            return False
        if not cookies:
            if wx.MessageBox(
                _("No cookies were found for {domains}. Are you logged in on the right site? Close anyway?")
                .format(domains=", ".join(self.domains)),
                _("Site Logins"), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
            ) != wx.YES:
                return False
        site_accounts.write_protected_json(self.out_path, {"cookies": cookies})
        self.saved = True
        self.result["saved"] = True
        return True

    def _on_save(self, event):
        if self._save():
            self.Destroy()

    def _on_close(self, event):
        if self.saved or not event.CanVeto():
            self.Destroy()
            return
        answer = wx.MessageBox(
            _("Save the login before closing?"),
            _("Site Logins"),
            wx.YES_NO | wx.CANCEL | wx.YES_DEFAULT | wx.ICON_QUESTION,
            self,
        )
        if answer == wx.CANCEL:
            event.Veto()
            return
        if answer == wx.YES and not self._save():
            event.Veto()
            return
        self.Destroy()

