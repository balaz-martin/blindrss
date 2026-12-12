"""Adding feeds from the Czech catalog: first-start offer and the catalog dialog."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wx

import gui.feed_catalog_dialog as catalog_dialog
import gui.mainframe as mainframe


class _Config:
    def __init__(self, **values):
        self.values = dict(values)

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


class _Provider:
    def __init__(self, feeds=()):
        self.feeds = list(feeds)

    def get_feeds(self):
        return list(self.feeds)


class _Host:
    _should_offer_feed_catalog = mainframe.MainFrame._should_offer_feed_catalog
    _offer_feed_catalog = mainframe.MainFrame._offer_feed_catalog

    def __init__(self, config, provider):
        self.config_manager = config
        self.provider = provider
        self.catalog_opened = False

    def on_feed_catalog(self, event):
        self.catalog_opened = True


def test_catalog_is_offered_once_for_an_empty_local_database(monkeypatch):
    asked = []
    monkeypatch.setattr(mainframe.wx, "MessageBox", lambda *a, **k: asked.append(a) or wx.YES)
    host = _Host(_Config(active_provider="local"), _Provider())
    assert host._should_offer_feed_catalog()
    host._offer_feed_catalog()
    assert host.catalog_opened and len(asked) == 1
    assert host.config_manager.get("feed_catalog_offered") is True
    assert not host._should_offer_feed_catalog()


def test_catalog_is_not_offered_for_hosted_providers_or_existing_feeds(monkeypatch):
    monkeypatch.setattr(mainframe.wx, "MessageBox", lambda *a, **k: pytest.fail("must not ask"))
    assert not _Host(_Config(active_provider="miniflux"), _Provider())._should_offer_feed_catalog()
    host = _Host(_Config(active_provider="local"), _Provider(feeds=["x"]))
    host._offer_feed_catalog()
    assert not host.catalog_opened


@pytest.fixture
def dialog():
    app = wx.App(False) if not wx.GetApp() else None
    frame = wx.Frame(None)
    dlg = catalog_dialog.FeedCatalogDialog(frame, subscribed_urls=())
    ended = []
    dlg.EndModal = lambda code: ended.append(code)
    dlg.ended = ended
    try:
        yield dlg
    finally:
        dlg.Destroy()
        frame.Destroy()
        if app is not None:
            app.Destroy()


def test_enter_adds_the_feed_under_the_cursor(dialog):
    dialog.list.SetSelection(0)
    dialog._on_add(None, from_list=True)
    assert dialog.ended == [wx.ID_OK]
    assert [f.url for f in dialog.selected_feeds()] == [dialog._shown[0].url]
    assert dialog.list.IsChecked(0)


def test_adding_many_feeds_asks_first(dialog, monkeypatch):
    for f in dialog._shown[: dialog.MANY_FEEDS + 1]:
        dialog._checked[f.url] = f
    monkeypatch.setattr(catalog_dialog.wx, "MessageBox", lambda *a, **k: wx.NO)
    dialog._on_add(None)
    assert dialog.ended == []
    monkeypatch.setattr(catalog_dialog.wx, "MessageBox", lambda *a, **k: wx.YES)
    dialog._on_add(None)
    assert dialog.ended == [wx.ID_OK]
