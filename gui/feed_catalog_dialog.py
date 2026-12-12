"""Catalog of Czech feeds: browse, search and subscribe to many feeds at once."""

from __future__ import annotations

import wx

from core import feed_catalog
from core.i18n import _


class FeedCatalogDialog(wx.Dialog):
    """Pick feeds from the bundled catalog. ``selected_feeds()`` returns the checked ones."""

    _KINDS = (("all", "All types"), ("articles", "Articles"), ("podcasts", "Podcasts"))
    # Adding more feeds than this at once asks for confirmation (refresh gets slow).
    MANY_FEEDS = 50

    def __init__(self, parent, subscribed_urls=()):
        super().__init__(parent, title=_("Czech Feed Catalog"), size=(900, 650),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self._all = feed_catalog.load_catalog()
        self._subscribed = {feed_catalog.normalize_url(u) for u in subscribed_urls if u}
        self._checked: dict[str, feed_catalog.CatalogFeed] = {}
        self._shown: list[feed_catalog.CatalogFeed] = []
        self._filter_timer = wx.Timer(self)

        root = wx.BoxSizer(wx.VERTICAL)
        intro = wx.StaticText(self, label=_(
            "{count} Czech news feeds and podcasts. Check the feeds you want with Space and press Add; "
        "Enter in the list adds the feed under the cursor. The feeds and their articles are saved in "
        "your database."
        ).format(count=len(self._all)))
        root.Add(intro, 0, wx.ALL, 6)

        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(wx.StaticText(self, label=_("&Search:")), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        self.search = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        self.search.SetName(_("Search the catalog"))
        row.Add(self.search, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        row.Add(wx.StaticText(self, label=_("&Category:")), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        self._cats = [("", len(self._all))] + feed_catalog.categories(self._all)
        cat_labels = [_("All categories ({count})").format(count=len(self._all))] + [
            f"{name} ({count})" for name, count in self._cats[1:]
        ]
        self.category = wx.Choice(self, choices=cat_labels)
        self.category.SetSelection(0)
        self.category.SetName(_("Category"))
        row.Add(self.category, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        row.Add(wx.StaticText(self, label=_("&Type:")), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        self.kind = wx.Choice(self, choices=[_(label) for _key, label in self._KINDS])
        self.kind.SetSelection(0)
        self.kind.SetName(_("Type"))
        row.Add(self.kind, 0, wx.ALIGN_CENTER_VERTICAL)
        root.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 6)

        root.Add(wx.StaticText(self, label=_("&Feeds:")), 0, wx.LEFT | wx.TOP, 6)
        self.list = wx.CheckListBox(self)
        self.list.SetName(_("Feeds"))
        root.Add(self.list, 1, wx.EXPAND | wx.ALL, 6)

        root.Add(wx.StaticText(self, label=_("&Details:")), 0, wx.LEFT, 6)
        self.details = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 90))
        self.details.SetName(_("Details"))
        root.Add(self.details, 0, wx.EXPAND | wx.ALL, 6)

        self.status = wx.StaticText(self, label="")
        root.Add(self.status, 0, wx.LEFT | wx.RIGHT, 6)

        self.use_categories = wx.CheckBox(self, label=_("Put feeds into the catalog &categories"))
        self.use_categories.SetValue(True)
        root.Add(self.use_categories, 0, wx.ALL, 6)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.add_btn = wx.Button(self, wx.ID_OK, _("&Add Checked Feeds"))
        self.clear_btn = wx.Button(self, label=_("&Uncheck All"))
        close_btn = wx.Button(self, wx.ID_CANCEL, _("Close"))
        buttons.Add(self.clear_btn, 0, wx.RIGHT, 6)
        buttons.AddStretchSpacer()
        buttons.Add(self.add_btn, 0, wx.RIGHT, 6)
        buttons.Add(close_btn, 0)
        root.Add(buttons, 0, wx.EXPAND | wx.ALL, 6)
        self.SetSizer(root)
        self.add_btn.SetDefault()

        self.search.Bind(wx.EVT_TEXT, lambda e: self._filter_timer.StartOnce(300))
        self.search.Bind(wx.EVT_TEXT_ENTER, lambda e: self._apply_filter(focus_list=True))
        self.Bind(wx.EVT_TIMER, lambda e: self._apply_filter(), self._filter_timer)
        self.category.Bind(wx.EVT_CHOICE, lambda e: self._apply_filter())
        self.kind.Bind(wx.EVT_CHOICE, lambda e: self._apply_filter())
        self.list.Bind(wx.EVT_CHECKLISTBOX, self._on_check)
        self.list.Bind(wx.EVT_LISTBOX, self._on_select)
        self.list.Bind(wx.EVT_KEY_DOWN, self._on_list_key)
        self.clear_btn.Bind(wx.EVT_BUTTON, self._on_clear)
        self.add_btn.Bind(wx.EVT_BUTTON, self._on_add)

        self._apply_filter()
        self.search.SetFocus()
        self.CentreOnParent()

    # ------------------------------------------------------------------ list
    def _label(self, f: feed_catalog.CatalogFeed) -> str:
        parts = [f.title, f.category]
        if feed_catalog.normalize_url(f.url) in self._subscribed:
            parts.append(_("already subscribed"))
        return " — ".join(parts)

    def _apply_filter(self, focus_list: bool = False):
        cat = self._cats[self.category.GetSelection()][0] if self.category.GetSelection() > 0 else ""
        kind = self._KINDS[max(0, self.kind.GetSelection())][0]
        self._shown = feed_catalog.search(self._all, self.search.GetValue(), cat, kind)
        self.list.Freeze()
        try:
            self.list.Set([self._label(f) for f in self._shown])
            for i, f in enumerate(self._shown):
                if f.url in self._checked:
                    self.list.Check(i, True)
        finally:
            self.list.Thaw()
        self.details.SetValue("")
        self._update_status()
        if focus_list and self._shown:
            self.list.SetSelection(0)
            self._on_select(None)
            self.list.SetFocus()

    def _update_status(self):
        self.status.SetLabel(_("Showing {shown} of {total}. Checked: {checked}.").format(
            shown=len(self._shown), total=len(self._all), checked=len(self._checked)))

    def _on_check(self, event):
        i = event.GetInt()
        if 0 <= i < len(self._shown):
            f = self._shown[i]
            if self.list.IsChecked(i):
                self._checked[f.url] = f
            else:
                self._checked.pop(f.url, None)
        self._update_status()

    def _on_select(self, event):
        i = self.list.GetSelection()
        if i == wx.NOT_FOUND or i >= len(self._shown):
            self.details.SetValue("")
            return
        f = self._shown[i]
        lines = [f.title]
        if f.description:
            lines.append(f.description)
        lines.append(_("Category: {category}").format(category=f.category))
        lines.append(_("Type: {kind}").format(kind=_("Podcast") if f.podcast else _("Articles")))
        if f.updated:
            lines.append(_("Last update: {date}").format(date=f.updated))
        if f.site:
            lines.append(_("Website: {url}").format(url=f.site))
        lines.append(_("Feed: {url}").format(url=f.url))
        self.details.SetValue("\n".join(lines))

    def _on_clear(self, event):
        self._checked.clear()
        for i in range(self.list.GetCount()):
            self.list.Check(i, False)
        self._update_status()

    def _current_feed(self):
        i = self.list.GetSelection()
        if i == wx.NOT_FOUND or not (0 <= i < len(self._shown)):
            return None
        return self._shown[i]

    def _on_list_key(self, event):
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.HasAnyModifiers():
            self._on_add(None, from_list=True)
            return
        event.Skip()

    def _on_add(self, event, from_list: bool = False):
        if not self._checked:
            # Nothing checked: add the feed under the cursor (Enter in the list, or the button).
            f = self._current_feed()
            if f is None:
                wx.MessageBox(_("No feeds are checked. Check feeds with Space first."), _("Czech Feed Catalog"),
                              wx.ICON_INFORMATION, self)
                return
            if feed_catalog.normalize_url(f.url) in self._subscribed:
                wx.MessageBox(_("You already follow '{title}'.").format(title=f.title), _("Czech Feed Catalog"),
                              wx.ICON_INFORMATION, self)
                return
            self._checked[f.url] = f
            self.list.Check(self.list.GetSelection(), True)
            self._update_status()
        feeds = self.selected_feeds()
        if not feeds:
            wx.MessageBox(_("You already follow all checked feeds."), _("Czech Feed Catalog"),
                          wx.ICON_INFORMATION, self)
            return
        if len(feeds) > self.MANY_FEEDS:
            answer = wx.MessageBox(
                _("You are adding {count} feeds. Many feeds make refreshing slower and the database "
                  "larger. Add them anyway?").format(count=len(feeds)),
                _("Czech Feed Catalog"), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self)
            if answer != wx.YES:
                return
        self.EndModal(wx.ID_OK)

    # ------------------------------------------------------------------ result
    def selected_feeds(self) -> list[feed_catalog.CatalogFeed]:
        """Checked feeds that are not subscribed yet."""
        return [f for f in self._checked.values()
                if feed_catalog.normalize_url(f.url) not in self._subscribed]
