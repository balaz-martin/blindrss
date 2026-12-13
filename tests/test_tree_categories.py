"""View > Show Categories in Feed Tree: the tree with category folders, or a flat list of feeds."""

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
import wx

import gui.mainframe as mainframe


class _Config(dict):
    def get(self, key, default=None):
        return super().get(key, default)

    def set(self, key, value):
        self[key] = value


class _Host:
    _update_tree = mainframe.MainFrame._update_tree
    _show_tree_categories = mainframe.MainFrame._show_tree_categories

    def __init__(self, tree, config):
        self.tree = tree
        self.root = tree.AddRoot("root")
        self.all_feeds_node = self.root
        self.config_manager = config
        self.provider = SimpleNamespace(supports_favorites=lambda: True)
        self._is_first_tree_load = False
        self._selection_hint = None
        self.reloaded = 0

    def _should_offer_feed_catalog(self):
        return False

    def _reload_selected_articles(self):
        self.reloaded += 1


def _feed(fid, title, category, unread=0):
    return SimpleNamespace(id=fid, title=title, category=category, unread_count=unread)


FEEDS = [_feed("1", "Zprávy", "News", 2), _feed("2", "Aktuálně", "News"), _feed("3", "Podcast", "")]


@pytest.fixture
def tree():
    app = wx.App(False) if not wx.GetApp() else None
    frame = wx.Frame(None)
    tree = wx.TreeCtrl(frame, style=wx.TR_HIDE_ROOT | wx.TR_HAS_BUTTONS)
    try:
        yield tree
    finally:
        frame.Destroy()
        if app is not None:
            app.Destroy()


def _children(tree, node):
    out = []
    child, cookie = tree.GetFirstChild(node)
    while child.IsOk():
        out.append((tree.GetItemText(child), tree.GetItemData(child)))
        child, cookie = tree.GetNextChild(node, cookie)
    return out


def test_tree_groups_feeds_into_categories_by_default(tree):
    host = _Host(tree, _Config())
    host._update_tree(FEEDS, ["News", "Uncategorized"], {})
    top = _children(tree, host.root)
    assert [d["type"] for _t, d in top] == ["all", "all", "all", "all", "category", "category"]
    news = next(i for i in host.feed_nodes.values() if tree.GetItemText(i).startswith("Zprávy"))
    assert tree.GetItemData(tree.GetItemParent(news)) == {"type": "category", "id": "News"}


def test_tree_without_categories_lists_feeds_alphabetically(tree):
    host = _Host(tree, _Config(show_tree_categories=False))
    tree.SetItemData(tree.AppendItem(host.root, "old"), {"type": "category", "id": "News"})
    tree.SelectItem(tree.GetLastChild(host.root))
    host._update_tree(FEEDS, ["News", "Uncategorized"], {})
    top = _children(tree, host.root)
    assert [d["type"] for _t, d in top] == ["all"] * 4 + ["feed"] * 3
    assert [t for t, d in top if d["type"] == "feed"] == ["Aktuálně", "Podcast", "Zprávy (2)"]
    assert set(host.feed_nodes) == {"1", "2", "3"}
    # A selected category no longer exists: fall back to All Articles.
    assert tree.GetItemData(tree.GetSelection()) == {"type": "all", "id": "all"}
