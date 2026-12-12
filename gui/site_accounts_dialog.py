"""Tools > Site Logins: manage accounts (cookies) for websites that need a login."""

from __future__ import annotations

import logging
import threading
import time

import wx

from core import site_accounts
from core.i18n import _
from gui import site_login

log = logging.getLogger(__name__)


def _format_time(ts: float | None) -> str:
    if not ts:
        return ""
    try:
        return time.strftime("%d.%m.%Y %H:%M", time.localtime(ts))
    except (OverflowError, OSError, ValueError):
        return ""


def _format_date(ts: float | None) -> str:
    if not ts:
        return ""
    try:
        return time.strftime("%d.%m.%Y", time.localtime(ts))
    except (OverflowError, OSError, ValueError):
        return ""


def describe_status(acc: site_accounts.SiteAccount) -> str:
    st = acc.status()
    if not st["total"]:
        return _("Not logged in")
    if not st["valid"]:
        return _("Login expired")
    if st["expires"]:
        return _("{count} cookies, valid until {date}").format(count=st["valid"], date=_format_date(st["expires"]))
    return _("{count} cookies").format(count=st["valid"])


def describe_source(source: str) -> str:
    if source == "window":
        return _("login window")
    if source == "file":
        return _("cookie file")
    if source == "consent":
        return _("cookie consent")
    if source == "manual":
        return _("edited manually")
    if source.startswith("browser:"):
        key = source.split(":", 1)[1]
        return dict(site_accounts.BROWSERS).get(key, key)
    return ""


class AccountEditDialog(wx.Dialog):
    """Add or edit an account: name, domains and login page."""

    def __init__(self, parent, account: site_accounts.SiteAccount | None = None):
        title = _("Edit Site Login") if account else _("Add Site Login")
        super().__init__(parent, title=title)
        self.account = account
        sizer = wx.BoxSizer(wx.VERTICAL)
        grid = wx.FlexGridSizer(cols=2, vgap=6, hgap=6)
        grid.AddGrowableCol(1, 1)

        self.preset = None
        if account is None:
            grid.Add(wx.StaticText(self, label=_("&Site:")), 0, wx.ALIGN_CENTER_VERTICAL)
            choices = [p["name"] for p in site_accounts.PRESETS] + [_("Other site")]
            self.preset = wx.Choice(self, choices=choices)
            self.preset.SetSelection(0)
            grid.Add(self.preset, 1, wx.EXPAND)
            self.preset.Bind(wx.EVT_CHOICE, self._on_preset)

        grid.Add(wx.StaticText(self, label=_("&Name:")), 0, wx.ALIGN_CENTER_VERTICAL)
        self.name = wx.TextCtrl(self, size=(380, -1))
        grid.Add(self.name, 1, wx.EXPAND)

        grid.Add(wx.StaticText(self, label=_("&Domains (comma separated):")), 0, wx.ALIGN_CENTER_VERTICAL)
        self.domains = wx.TextCtrl(self)
        grid.Add(self.domains, 1, wx.EXPAND)

        grid.Add(wx.StaticText(self, label=_("&Login page:")), 0, wx.ALIGN_CENTER_VERTICAL)
        self.login_url = wx.TextCtrl(self)
        grid.Add(self.login_url, 1, wx.EXPAND)

        sizer.Add(grid, 1, wx.ALL | wx.EXPAND, 10)
        self.collect = wx.CheckBox(self, label=_("Re&member new cookies the site sets"))
        self.collect.SetToolTip(_(
            "Keeps cookies that the site sends while BlindRSS downloads pages (e.g. a session). "
            "Leave off for sites that count free articles in cookies."
        ))
        sizer.Add(self.collect, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        hint = wx.StaticText(self, label=_(
            "Cookies of these domains (and their subdomains) are sent with feeds, articles and media from them. "
            "Add the login server's domain if the site logs in elsewhere."
        ))
        hint.Wrap(520)
        sizer.Add(hint, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        sizer.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizerAndFit(sizer)

        if account is not None:
            self.name.SetValue(account.name)
            self.domains.SetValue(", ".join(account.domains))
            self.login_url.SetValue(account.login_url)
            self.collect.SetValue(bool(account.collect))
        else:
            self._on_preset(None)
        self.Bind(wx.EVT_BUTTON, self._on_ok, id=wx.ID_OK)
        self.CentreOnParent()

    def _on_preset(self, event):
        idx = self.preset.GetSelection()
        if 0 <= idx < len(site_accounts.PRESETS):
            p = site_accounts.PRESETS[idx]
            self.name.SetValue(p["name"])
            self.domains.SetValue(", ".join(p["domains"]))
            self.login_url.SetValue(p["login_url"])
        else:
            self.name.SetValue("")
            self.domains.SetValue("")
            self.login_url.SetValue("")
            self.name.SetFocus()

    def _on_ok(self, event):
        domains = site_accounts.parse_domains(self.domains.GetValue())
        if not domains:
            wx.MessageBox(_("Enter at least one domain, for example idnes.cz."), _("Site Logins"),
                          wx.ICON_WARNING, self)
            self.domains.SetFocus()
            return
        url = self.login_url.GetValue().strip()
        if url and "://" not in url:
            self.login_url.SetValue("https://" + url)
        if not self.name.GetValue().strip():
            self.name.SetValue(domains[0])
        event.Skip()

    def get_data(self) -> dict:
        return {
            "name": self.name.GetValue().strip(),
            "domains": site_accounts.parse_domains(self.domains.GetValue()),
            "login_url": self.login_url.GetValue().strip(),
            "collect": self.collect.GetValue(),
        }


class SiteAccountsDialog(wx.Dialog):
    CONSENT_MODES = ("ask", "auto", "never")

    def __init__(self, parent, store: site_accounts.SiteAccountStore | None = None, config_manager=None):
        super().__init__(parent, title=_("Site Logins and Cookies"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.store = store or site_accounts.get_store()
        self.config_manager = config_manager
        self._busy = False
        self._accounts: list[site_accounts.SiteAccount] = []

        sizer = wx.BoxSizer(wx.VERTICAL)
        intro = wx.StaticText(self, label=_(
            "Log in to websites such as iDNES.cz so BlindRSS can read paywalled feeds, full articles and media. "
            "Logins are stored encrypted for your Windows account."
        ) + " " + _(
            "For sites that only ask for cookie consent, add the site and press Accept cookie consent; "
            "Test article shows what BlindRSS can extract."
        ))
        intro.Wrap(760)
        sizer.Add(intro, 0, wx.ALL, 10)

        sizer.Add(wx.StaticText(self, label=_("Accou&nts:")), 0, wx.LEFT | wx.RIGHT, 10)
        self.list = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL, size=(720, 220))
        self.list.SetName(_("Accounts"))
        self.list.InsertColumn(0, _("Name"), width=150)
        self.list.InsertColumn(1, _("Domains"), width=150)
        self.list.InsertColumn(2, _("Status"), width=210)
        self.list.InsertColumn(3, _("Updated"), width=190)
        sizer.Add(self.list, 1, wx.ALL | wx.EXPAND, 10)

        row1 = wx.BoxSizer(wx.HORIZONTAL)
        self.add_btn = wx.Button(self, label=_("&Add..."))
        self.edit_btn = wx.Button(self, label=_("&Edit..."))
        self.remove_btn = wx.Button(self, label=_("&Remove"))
        for b in (self.add_btn, self.edit_btn, self.remove_btn):
            row1.Add(b, 0, wx.RIGHT, 6)
        sizer.Add(row1, 0, wx.LEFT | wx.RIGHT, 10)

        row2 = wx.BoxSizer(wx.HORIZONTAL)
        self.login_btn = wx.Button(self, label=_("&Log in..."))
        self.browser_btn = wx.Button(self, label=_("Import from &browser..."))
        self.file_btn = wx.Button(self, label=_("Import cookie &file..."))
        self.clear_btn = wx.Button(self, label=_("Log &out"))
        for b in (self.login_btn, self.browser_btn, self.file_btn, self.clear_btn):
            row2.Add(b, 0, wx.RIGHT, 6)
        sizer.Add(row2, 0, wx.ALL, 10)

        row3 = wx.BoxSizer(wx.HORIZONTAL)
        self.cookies_btn = wx.Button(self, label=_("Coo&kies..."))
        self.consent_btn = wx.Button(self, label=_("Acce&pt cookie consent"))
        self.test_btn = wx.Button(self, label=_("&Test article..."))
        for b in (self.cookies_btn, self.consent_btn, self.test_btn):
            row3.Add(b, 0, wx.RIGHT, 6)
        sizer.Add(row3, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        mode_row = wx.BoxSizer(wx.HORIZONTAL)
        mode_row.Add(wx.StaticText(self, label=_("When a site asks for cookie consent:")), 0,
                     wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.consent_mode = wx.Choice(self, choices=[_("Ask me"), _("Accept automatically"), _("Do nothing")])
        mode = str(config_manager.get("cookie_consent_mode", "ask") if config_manager else "ask")
        self.consent_mode.SetSelection(self.CONSENT_MODES.index(mode) if mode in self.CONSENT_MODES else 0)
        self.consent_mode.Enable(config_manager is not None)
        mode_row.Add(self.consent_mode, 0)
        sizer.Add(mode_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        self.status = wx.StaticText(self, label="")
        sizer.Add(self.status, 0, wx.LEFT | wx.RIGHT | wx.EXPAND, 10)

        close_sizer = self.CreateStdDialogButtonSizer(wx.CLOSE)
        sizer.Add(close_sizer, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizerAndFit(sizer)
        self.SetEscapeId(wx.ID_CLOSE)

        self.add_btn.Bind(wx.EVT_BUTTON, self.on_add)
        self.edit_btn.Bind(wx.EVT_BUTTON, self.on_edit)
        self.remove_btn.Bind(wx.EVT_BUTTON, self.on_remove)
        self.login_btn.Bind(wx.EVT_BUTTON, self.on_login)
        self.browser_btn.Bind(wx.EVT_BUTTON, self.on_import_browser)
        self.file_btn.Bind(wx.EVT_BUTTON, self.on_import_file)
        self.clear_btn.Bind(wx.EVT_BUTTON, self.on_clear)
        self.cookies_btn.Bind(wx.EVT_BUTTON, self.on_cookies)
        self.consent_btn.Bind(wx.EVT_BUTTON, self.on_consent)
        self.consent_mode.Bind(wx.EVT_CHOICE, self._on_consent_mode)
        self.test_btn.Bind(wx.EVT_BUTTON, self.on_test_article)
        self.Bind(wx.EVT_BUTTON, lambda e: self.Close(), id=wx.ID_CLOSE)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.list.Bind(wx.EVT_LIST_ITEM_SELECTED, lambda e: self._update_buttons())
        self.list.Bind(wx.EVT_LIST_ITEM_DESELECTED, lambda e: self._update_buttons())
        self.list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self.on_login)
        self.list.Bind(wx.EVT_KEY_DOWN, self._on_list_key)

        self.refresh()
        self.CentreOnParent()
        self.list.SetFocus()

    # -- list
    def refresh(self, select_id: str | None = None) -> None:
        if select_id is None:
            cur = self.selected()
            select_id = cur.id if cur else None
        self._accounts = sorted(self.store.accounts(), key=lambda a: a.name.lower())
        self.list.DeleteAllItems()
        select_idx = 0
        for i, acc in enumerate(self._accounts):
            self.list.InsertItem(i, acc.name)
            self.list.SetItem(i, 1, ", ".join(acc.domains))
            self.list.SetItem(i, 2, describe_status(acc))
            updated = _format_time(acc.updated_at)
            src = describe_source(acc.source)
            self.list.SetItem(i, 3, f"{updated} ({src})" if updated and src else updated)
            if acc.id == select_id:
                select_idx = i
        if self._accounts:
            self.list.Select(select_idx)
            self.list.Focus(select_idx)
        self._update_buttons()

    def selected(self) -> site_accounts.SiteAccount | None:
        idx = self.list.GetFirstSelected()
        if 0 <= idx < len(self._accounts):
            return self._accounts[idx]
        return None

    def _update_buttons(self) -> None:
        has = self.selected() is not None and not self._busy
        for b in (self.edit_btn, self.remove_btn, self.login_btn, self.browser_btn, self.file_btn, self.clear_btn,
                  self.cookies_btn, self.consent_btn):
            b.Enable(has)
        self.add_btn.Enable(not self._busy)
        self.test_btn.Enable(not self._busy)

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self._busy = busy
        self.status.SetLabel(message)
        self._update_buttons()

    def _on_list_key(self, event):
        if event.GetKeyCode() == wx.WXK_DELETE:
            self.on_remove(None)
        else:
            event.Skip()

    def _on_close(self, event):
        if self._busy and event.CanVeto():
            wx.MessageBox(_("Finish the login window first."), _("Site Logins"), wx.ICON_INFORMATION, self)
            event.Veto()
            return
        if self.IsModal():
            self.EndModal(wx.ID_CLOSE)
        else:
            self.Destroy()

    # -- actions
    def on_add(self, event):
        dlg = AccountEditDialog(self)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            data = dlg.get_data()
        finally:
            dlg.Destroy()
        try:
            acc = self.store.add(data["name"], data["domains"], data["login_url"], collect=data["collect"])
        except Exception as e:
            wx.MessageBox(_("Could not save the account: {error}").format(error=e), _("Site Logins"), wx.ICON_ERROR, self)
            return
        self.refresh(acc.id)
        if wx.MessageBox(_("Log in to {name} now?").format(name=acc.name), _("Site Logins"),
                         wx.YES_NO | wx.YES_DEFAULT | wx.ICON_QUESTION, self) == wx.YES:
            self.on_login(None)

    def on_edit(self, event):
        acc = self.selected()
        if not acc:
            return
        dlg = AccountEditDialog(self, acc)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            data = dlg.get_data()
        finally:
            dlg.Destroy()
        try:
            self.store.update(acc.id, name=data["name"], domains=data["domains"], login_url=data["login_url"],
                              collect=data["collect"])
        except Exception as e:
            wx.MessageBox(_("Could not save the account: {error}").format(error=e), _("Site Logins"), wx.ICON_ERROR, self)
        self.refresh(acc.id)

    def on_cookies(self, event):
        acc = self.selected()
        if not acc or self._busy:
            return
        dlg = CookieListDialog(self, self.store, acc.id)
        try:
            dlg.ShowModal()
        finally:
            dlg.Destroy()
        self.refresh(acc.id)

    def _on_consent_mode(self, event):
        if self.config_manager is not None:
            self.config_manager.set("cookie_consent_mode", self.CONSENT_MODES[self.consent_mode.GetSelection()])

    def on_consent(self, event):
        acc = self.selected()
        if not acc or self._busy:
            return
        if not site_login.webview_available():
            wx.MessageBox(
                _("The login window needs the Microsoft Edge WebView2 Runtime. Install it from Microsoft, "
                  "or import cookies from a browser or a file instead."),
                _("Site Logins"), wx.ICON_ERROR, self,
            )
            return
        self._set_busy(True, _("Accepting the cookie consent of {site}...").format(site=acc.name))

        def done(result, error):
            if error is None and result is not None and result.status == "saved" and result.cookies:
                count = self.store.merge_cookies(acc.id, result.cookies, "consent")
                self.refresh(acc.id)
                self.status.SetLabel(_("Cookie consent for {site} saved ({count} cookies).").format(
                    site=acc.name, count=count))
                return
            self.status.SetLabel("")
            wx.MessageBox(
                _("Could not accept the cookie consent automatically. Press Log in and accept it on the page, "
                  "then press Save login."),
                _("Site Logins"), wx.ICON_WARNING, self,
            )

        self._run_in_thread(lambda: site_login.run_login_process(acc, auto_consent=True), done)

    def on_test_article(self, event):
        if self._busy:
            return
        default = ""
        acc = self.selected()
        if acc:
            default = acc.effective_login_url()
        dlg = ExtractTestDialog(self, self.store, default)
        try:
            dlg.ShowModal()
        finally:
            dlg.Destroy()
        self.refresh()

    def on_remove(self, event):
        acc = self.selected()
        if not acc or self._busy:
            return
        if wx.MessageBox(_("Remove the account {name} and its saved login?").format(name=acc.name),
                         _("Site Logins"), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) != wx.YES:
            return
        self.store.remove(acc.id)
        self.refresh()
        self.status.SetLabel(_("Account {name} removed.").format(name=acc.name))

    def on_clear(self, event):
        acc = self.selected()
        if not acc:
            return
        if wx.MessageBox(
            _("Forget the saved login for {name}? The login window keeps its own browser session; "
              "log out on the web page to end it there too.").format(name=acc.name),
            _("Site Logins"), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) != wx.YES:
            return
        self.store.clear_cookies(acc.id)
        self.refresh(acc.id)
        self.status.SetLabel(_("Login for {name} forgotten.").format(name=acc.name))

    def _apply_cookies(self, acc, cookies, source: str) -> None:
        count = self.store.set_cookies(acc.id, cookies, source=source)
        self.refresh(acc.id)
        if count:
            msg = _("Saved {count} cookies for {name}.").format(count=count, name=acc.name)
            self.status.SetLabel(msg)
            wx.MessageBox(msg, _("Site Logins"), wx.ICON_INFORMATION, self)
        else:
            msg = _("No cookies for {domains} were found.").format(domains=", ".join(acc.domains))
            self.status.SetLabel(msg)
            wx.MessageBox(msg, _("Site Logins"), wx.ICON_WARNING, self)

    def _run_in_thread(self, work, done) -> None:
        def runner():
            try:
                result, error = work(), None
            except Exception as e:  # noqa: BLE001 - shown to the user
                log.exception("Site login action failed")
                result, error = None, e
            wx.CallAfter(self._finish, done, result, error)

        threading.Thread(target=runner, daemon=True).start()

    def _finish(self, done, result, error) -> None:
        if not self:
            return
        self._set_busy(False)
        done(result, error)
        self.list.SetFocus()

    def on_login(self, event):
        acc = self.selected()
        if not acc or self._busy:
            return
        if not site_login.webview_available():
            wx.MessageBox(
                _("The login window needs the Microsoft Edge WebView2 Runtime. Install it from Microsoft, "
                  "or import cookies from a browser or a file instead."),
                _("Site Logins"), wx.ICON_ERROR, self,
            )
            return
        self._set_busy(True, _("The login window for {name} is open. Log in there and press Save login.")
                       .format(name=acc.name))

        def done(result, error):
            if error or result is None:
                wx.MessageBox(_("The login window failed: {error}").format(error=error), _("Site Logins"),
                              wx.ICON_ERROR, self)
                return
            if result.status == "saved":
                self._apply_cookies(acc, result.cookies, "window")
            elif result.status == "cancelled":
                self.status.SetLabel(_("Login cancelled."))
            elif result.status == "no_webview":
                self.status.SetLabel(_("Microsoft Edge WebView2 Runtime is missing."))
            else:
                wx.MessageBox(_("The login window failed: {error}").format(error=result.error), _("Site Logins"),
                              wx.ICON_ERROR, self)

        self._run_in_thread(lambda: site_login.run_login_process(acc), done)

    def on_import_browser(self, event):
        acc = self.selected()
        if not acc or self._busy:
            return
        names = [label for _key, label in site_accounts.BROWSERS]
        dlg = wx.SingleChoiceDialog(
            self,
            _("Import the login for {name} from which browser? You must be logged in to the site there.")
            .format(name=acc.name),
            _("Import from Browser"),
            names,
        )
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            browser, browser_label = site_accounts.BROWSERS[dlg.GetSelection()]
        finally:
            dlg.Destroy()
        self._set_busy(True, _("Reading cookies from {browser}...").format(browser=browser_label))

        def done(cookies, error):
            if error is not None:
                wx.MessageBox(
                    _("Could not read cookies from the browser: {error}\n\nChrome and Edge lock and encrypt their "
                      "cookies; close the browser and try again, or use Log in or Firefox instead.").format(error=error),
                    _("Site Logins"), wx.ICON_ERROR, self,
                )
                self.status.SetLabel("")
                return
            self._apply_cookies(acc, cookies, "browser:" + browser)

        self._run_in_thread(lambda: site_accounts.load_browser_cookies(browser), done)

    def on_import_file(self, event):
        acc = self.selected()
        if not acc or self._busy:
            return
        with wx.FileDialog(
            self,
            _("Import cookie file"),
            wildcard=_("Cookie files (*.txt;*.json)|*.txt;*.json|All files (*.*)|*.*"),
            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
        ) as fd:
            if fd.ShowModal() != wx.ID_OK:
                return
            path = fd.GetPath()
        try:
            cookies = site_accounts.load_cookies_file(path)
        except Exception as e:
            wx.MessageBox(_("Could not read the cookie file: {error}").format(error=e), _("Site Logins"),
                          wx.ICON_ERROR, self)
            return
        self._apply_cookies(acc, cookies, "file")



def _parse_expiry(text: str) -> int | None:
    """'2027-01-31 12:00' / '31.1.2027' / '' -> epoch seconds or None (session)."""
    text = str(text or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d", "%d.%m.%Y %H:%M", "%d.%m.%Y"):
        try:
            return int(time.mktime(time.strptime(text, fmt)))
        except ValueError:
            continue
    raise ValueError(text)


class CookieEditDialog(wx.Dialog):
    """Add or edit one cookie."""

    def __init__(self, parent, account: site_accounts.SiteAccount, cookie: dict | None = None):
        super().__init__(parent, title=_("Edit Cookie") if cookie else _("Add Cookie"))
        self.account = account
        sizer = wx.BoxSizer(wx.VERTICAL)
        grid = wx.FlexGridSizer(cols=2, vgap=6, hgap=8)
        grid.AddGrowableCol(1, 1)

        def row(label, ctrl_factory):
            grid.Add(wx.StaticText(self, label=label), 0, wx.ALIGN_CENTER_VERTICAL)
            ctrl = ctrl_factory()
            grid.Add(ctrl, 1, wx.EXPAND)
            return ctrl

        self.name = row(_("&Name:"), lambda: wx.TextCtrl(self, size=(380, -1)))
        self.value = row(_("&Value:"), lambda: wx.TextCtrl(self))
        self.domain = row(_("&Domain:"), lambda: wx.TextCtrl(self))
        self.path = row(_("&Path:"), lambda: wx.TextCtrl(self, value="/"))
        self.expires = row(_("E&xpires (YYYY-MM-DD HH:MM, empty = session):"), lambda: wx.TextCtrl(self))
        sizer.Add(grid, 1, wx.ALL | wx.EXPAND, 10)
        self.secure = wx.CheckBox(self, label=_("&Secure (HTTPS only)"))
        self.http_only = wx.CheckBox(self, label=_("&HttpOnly"))
        sizer.Add(self.secure, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        sizer.Add(self.http_only, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        sizer.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizerAndFit(sizer)

        if cookie:
            self.name.SetValue(cookie["name"])
            self.value.SetValue(cookie.get("value", ""))
            self.domain.SetValue(cookie["domain"])
            self.path.SetValue(cookie.get("path") or "/")
            if cookie.get("expires"):
                self.expires.SetValue(time.strftime("%Y-%m-%d %H:%M", time.localtime(cookie["expires"])))
            self.secure.SetValue(bool(cookie.get("secure")))
            self.http_only.SetValue(bool(cookie.get("http_only")))
        else:
            self.domain.SetValue("." + account.domains[0])
            self.secure.SetValue(True)
            exp = time.time() + 365 * 86400
            self.expires.SetValue(time.strftime("%Y-%m-%d %H:%M", time.localtime(exp)))
        self.Bind(wx.EVT_BUTTON, self._on_ok, id=wx.ID_OK)
        self.CentreOnParent()

    def _on_ok(self, event):
        try:
            cookie = self.get_cookie()
        except ValueError:
            wx.MessageBox(_("Enter the expiry as YYYY-MM-DD HH:MM, or leave it empty."), _("Cookies"),
                          wx.ICON_WARNING, self)
            self.expires.SetFocus()
            return
        if not cookie["name"]:
            wx.MessageBox(_("Enter the cookie name."), _("Cookies"), wx.ICON_WARNING, self)
            self.name.SetFocus()
            return
        if not site_accounts.cookie_matches_domains(cookie, self.account.domains):
            wx.MessageBox(_("The domain must be one of: {domains}").format(domains=", ".join(self.account.domains)),
                          _("Cookies"), wx.ICON_WARNING, self)
            self.domain.SetFocus()
            return
        event.Skip()

    def get_cookie(self) -> dict:
        return {
            "name": self.name.GetValue().strip(),
            "value": self.value.GetValue(),
            "domain": self.domain.GetValue().strip().lower(),
            "path": self.path.GetValue().strip() or "/",
            "expires": _parse_expiry(self.expires.GetValue()),
            "secure": self.secure.GetValue(),
            "http_only": self.http_only.GetValue(),
        }


class CookieListDialog(wx.Dialog):
    """View, add, edit, delete and export the cookies of one site."""

    def __init__(self, parent, store: site_accounts.SiteAccountStore, account_id: str):
        acc = store.get(account_id)
        super().__init__(parent, title=_("Cookies: {name}").format(name=acc.name if acc else ""),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.store = store
        self.account_id = account_id
        self._cookies: list[dict] = []

        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(wx.StaticText(self, label=_("&Cookies:")), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.list = wx.ListCtrl(self, style=wx.LC_REPORT, size=(760, 300))
        self.list.SetName(_("Cookies"))
        for i, (title, width) in enumerate(((_("Name"), 180), (_("Domain"), 170), (_("Path"), 80),
                                            (_("Expires"), 170), (_("Flags"), 140))):
            self.list.InsertColumn(i, title, width=width)
        sizer.Add(self.list, 1, wx.ALL | wx.EXPAND, 10)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.add_btn = wx.Button(self, label=_("&Add..."))
        self.edit_btn = wx.Button(self, label=_("&Edit..."))
        self.delete_btn = wx.Button(self, label=_("&Delete"))
        self.expired_btn = wx.Button(self, label=_("Delete e&xpired"))
        self.export_btn = wx.Button(self, label=_("Ex&port..."))
        for b in (self.add_btn, self.edit_btn, self.delete_btn, self.expired_btn, self.export_btn):
            row.Add(b, 0, wx.RIGHT, 6)
        sizer.Add(row, 0, wx.LEFT | wx.RIGHT, 10)
        self.summary = wx.StaticText(self, label="")
        sizer.Add(self.summary, 0, wx.ALL | wx.EXPAND, 10)
        sizer.Add(self.CreateStdDialogButtonSizer(wx.CLOSE), 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizerAndFit(sizer)
        self.SetEscapeId(wx.ID_CLOSE)

        self.add_btn.Bind(wx.EVT_BUTTON, self.on_add)
        self.edit_btn.Bind(wx.EVT_BUTTON, self.on_edit)
        self.delete_btn.Bind(wx.EVT_BUTTON, self.on_delete)
        self.expired_btn.Bind(wx.EVT_BUTTON, self.on_delete_expired)
        self.export_btn.Bind(wx.EVT_BUTTON, self.on_export)
        self.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_CLOSE), id=wx.ID_CLOSE)
        self.list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self.on_edit)
        self.list.Bind(wx.EVT_LIST_ITEM_SELECTED, lambda e: self._update_buttons())
        self.list.Bind(wx.EVT_LIST_ITEM_DESELECTED, lambda e: self._update_buttons())
        self.list.Bind(wx.EVT_KEY_DOWN, self._on_key)
        self.refresh()
        self.CentreOnParent()
        self.list.SetFocus()

    def _account(self):
        return self.store.get(self.account_id)

    def refresh(self, select_key: tuple | None = None) -> None:
        acc = self._account()
        self._cookies = sorted(acc.cookies if acc else [], key=lambda c: (c["domain"], c["name"]))
        self.list.DeleteAllItems()
        now = time.time()
        select_idx = 0
        for i, c in enumerate(self._cookies):
            self.list.InsertItem(i, c["name"])
            self.list.SetItem(i, 1, c["domain"])
            self.list.SetItem(i, 2, c.get("path") or "/")
            if c.get("expires"):
                exp = _format_time(c["expires"])
                if site_accounts.is_expired(c, now):
                    exp = _("{date} (expired)").format(date=exp)
            else:
                exp = _("Session")
            self.list.SetItem(i, 3, exp)
            flags = [f for f, on in (("Secure", c.get("secure")), ("HttpOnly", c.get("http_only"))) if on]
            self.list.SetItem(i, 4, ", ".join(flags))
            if select_key and (c["name"], c["domain"], c.get("path") or "/") == tuple(select_key):
                select_idx = i
        if self._cookies:
            self.list.Select(select_idx)
            self.list.Focus(select_idx)
        expired = sum(1 for c in self._cookies if site_accounts.is_expired(c, now))
        self.summary.SetLabel(_("{count} cookies, {expired} expired.").format(count=len(self._cookies),
                                                                             expired=expired))
        self._update_buttons()

    def _selected(self) -> list[dict]:
        out = []
        idx = self.list.GetFirstSelected()
        while idx != -1:
            if 0 <= idx < len(self._cookies):
                out.append(self._cookies[idx])
            idx = self.list.GetNextSelected(idx)
        return out

    def _update_buttons(self) -> None:
        sel = self._selected()
        self.edit_btn.Enable(len(sel) == 1)
        self.delete_btn.Enable(bool(sel))
        self.export_btn.Enable(bool(self._cookies))
        self.expired_btn.Enable(bool(self._cookies))

    def _on_key(self, event):
        if event.GetKeyCode() == wx.WXK_DELETE:
            self.on_delete(None)
        else:
            event.Skip()

    def _edit(self, cookie: dict | None) -> None:
        acc = self._account()
        if not acc:
            return
        dlg = CookieEditDialog(self, acc, cookie)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            new = dlg.get_cookie()
        finally:
            dlg.Destroy()
        old_key = (cookie["name"], cookie["domain"], cookie.get("path") or "/") if cookie else None
        try:
            saved = self.store.upsert_cookie(self.account_id, new, replace_key=old_key)
        except ValueError as e:
            wx.MessageBox(str(e), _("Cookies"), wx.ICON_ERROR, self)
            return
        self.refresh((saved["name"], saved["domain"], saved["path"]))

    def on_add(self, event):
        self._edit(None)

    def on_edit(self, event):
        sel = self._selected()
        if len(sel) == 1:
            self._edit(sel[0])

    def on_delete(self, event):
        sel = self._selected()
        if not sel:
            return
        if wx.MessageBox(_("Delete {count} selected cookies?").format(count=len(sel)), _("Cookies"),
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) != wx.YES:
            return
        self.store.delete_cookies(self.account_id, [(c["name"], c["domain"], c.get("path") or "/") for c in sel])
        self.refresh()

    def on_delete_expired(self, event):
        removed = self.store.remove_expired(self.account_id)
        self.refresh()
        self.summary.SetLabel(_("Deleted {count} expired cookies.").format(count=removed))

    def on_export(self, event):
        with wx.FileDialog(self, _("Export cookies"), wildcard=_("Cookie files (*.txt)|*.txt"),
                           defaultFile="cookies.txt", style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as fd:
            if fd.ShowModal() != wx.ID_OK:
                return
            path = fd.GetPath()
        if wx.MessageBox(_("The exported file is not encrypted and anyone who reads it can use your login. Continue?"),
                         _("Cookies"), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self) != wx.YES:
            return
        try:
            count = self.store.export_cookies(self.account_id, path)
        except Exception as e:
            wx.MessageBox(_("Export failed: {error}").format(error=e), _("Cookies"), wx.ICON_ERROR, self)
            return
        self.summary.SetLabel(_("Exported {count} cookies.").format(count=count))


class ExtractTestDialog(wx.Dialog):
    """Try full-text extraction of an article URL with the stored cookies."""

    def __init__(self, parent, store: site_accounts.SiteAccountStore, url: str = ""):
        super().__init__(parent, title=_("Test Article Extraction"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.store = store
        self._gen = 0
        sizer = wx.BoxSizer(wx.VERTICAL)
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(wx.StaticText(self, label=_("Article &URL:")), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.url = wx.TextCtrl(self, value=url, size=(520, -1), style=wx.TE_PROCESS_ENTER)
        row.Add(self.url, 1, wx.RIGHT, 6)
        self.run_btn = wx.Button(self, label=_("&Extract"))
        row.Add(self.run_btn, 0)
        sizer.Add(row, 0, wx.ALL | wx.EXPAND, 10)
        self.summary = wx.StaticText(self, label=_("Paste the address of an article and press Extract."))
        sizer.Add(self.summary, 0, wx.LEFT | wx.RIGHT | wx.EXPAND, 10)
        sizer.Add(wx.StaticText(self, label=_("&Result:")), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.result = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2, size=(700, 320))
        self.result.SetName(_("Result"))
        sizer.Add(self.result, 1, wx.ALL | wx.EXPAND, 10)
        sizer.Add(self.CreateStdDialogButtonSizer(wx.CLOSE), 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizerAndFit(sizer)
        self.SetEscapeId(wx.ID_CLOSE)
        self.run_btn.Bind(wx.EVT_BUTTON, self.on_run)
        self.url.Bind(wx.EVT_TEXT_ENTER, self.on_run)
        self.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_CLOSE), id=wx.ID_CLOSE)
        self.CentreOnParent()
        self.url.SetFocus()
        self.url.SelectAll()

    def on_run(self, event):
        url = self.url.GetValue().strip()
        if not url:
            return
        if "://" not in url:
            url = "https://" + url
            self.url.SetValue(url)
        host = site_accounts._host_of(url)
        sent = sum(len([c for c in acc.valid_cookies() if site_accounts.host_matches(host, c["domain"].lstrip("."))])
                   for acc in self.store.accounts_for_url(url))
        self._gen += 1
        gen = self._gen
        self.run_btn.Disable()
        self.summary.SetLabel(_("Extracting..."))
        self.result.SetValue("")

        def work():
            started = time.time()
            try:
                from core import article_extractor

                art, error = article_extractor.extract_full_article(url), None
            except Exception as e:  # noqa: BLE001 - shown to the user
                art, error = None, e
            wx.CallAfter(self._done, gen, art, error, sent, time.time() - started)

        threading.Thread(target=work, daemon=True).start()

    def _done(self, gen, art, error, sent, seconds) -> None:
        if not self or gen != self._gen:
            return
        self.run_btn.Enable()
        if error is not None or art is None or not (art.text or "").strip():
            self.summary.SetLabel(_("No article text could be extracted ({cookies} cookies sent). {error}").format(
                cookies=sent, error=error or ""))
            self.result.SetValue("")
            return
        text = art.text.strip()
        words = len(text.split())
        self.summary.SetLabel(_("Extracted {words} words in {seconds} s; {cookies} cookies sent.").format(
            words=words, seconds=round(seconds, 1), cookies=sent))
        header = (art.title or "").strip()
        self.result.SetValue((header + "\n\n" if header else "") + text)
        self.result.SetInsertionPoint(0)
        self.result.SetFocus()
