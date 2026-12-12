import json
import os

from bs4 import BeautifulSoup

from core import feed_catalog


def _write(tmp_path, feeds):
    path = os.path.join(tmp_path, "c.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"version": 1, "feeds": feeds}, fh, ensure_ascii=False)
    return path


FEEDS = [
    {"title": "Zprávy z domova", "url": "https://a.cz/rss", "category": "Zpravodajství", "description": "Domácí zprávy"},
    {"title": "Technet", "url": "https://b.cz/rss", "category": "Technologie a IT"},
    {"title": "Vinohradská 12", "url": "https://c.cz/pod.rss", "category": "Podcasty – Zprávy", "podcast": True},
    {"title": "", "url": "https://broken.cz/rss", "category": "X"},
]


def test_load_and_search_ignore_diacritics_and_filter_kind(tmp_path):
    feeds = feed_catalog.load_catalog(_write(tmp_path, FEEDS))
    assert len(feeds) == 3  # entry without a title is skipped
    assert [f.title for f in feed_catalog.search(feeds, "zpravy domov")] == ["Zprávy z domova"]
    assert [f.title for f in feed_catalog.search(feeds, "", kind="podcasts")] == ["Vinohradská 12"]
    assert len(feed_catalog.search(feeds, "", kind="articles")) == 2
    assert [f.title for f in feed_catalog.search(feeds, "", category="Technologie a IT")] == ["Technet"]


def test_categories_put_podcasts_last(tmp_path):
    feeds = feed_catalog.load_catalog(_write(tmp_path, FEEDS))
    names = [name for name, _count in feed_catalog.categories(feeds)]
    assert names[-1].startswith("Podcasty")
    assert dict(feed_catalog.categories(feeds))["Zpravodajství"] == 1


def test_build_opml_groups_by_category_and_escapes(tmp_path):
    feeds = feed_catalog.load_catalog(_write(tmp_path, FEEDS + [
        {"title": 'A & B "quoted"', "url": "https://d.cz/rss?a=1&b=2", "category": "Zpravodajství"}]))
    soup = BeautifulSoup(feed_catalog.build_opml(feeds), "xml")
    folders = {o["text"]: o for o in soup.body.find_all("outline", recursive=False)}
    assert "Zpravodajství" in folders
    urls = [o["xmlUrl"] for o in folders["Zpravodajství"].find_all("outline")]
    assert "https://d.cz/rss?a=1&b=2" in urls
    flat = BeautifulSoup(feed_catalog.build_opml(feeds, use_categories=False), "xml")
    assert all(o.get("xmlUrl") for o in flat.body.find_all("outline", recursive=False))


def test_normalize_url():
    assert feed_catalog.normalize_url("https://www.A.cz/rss/") == feed_catalog.normalize_url("http://a.cz/rss")


def test_bundled_catalog_is_large_and_valid():
    feeds = feed_catalog.load_catalog(feed_catalog.catalog_path())
    assert len(feeds) >= 1000
    urls = [feed_catalog.normalize_url(f.url) for f in feeds]
    assert len(urls) == len(set(urls))
    assert all(f.url.startswith(("http://", "https://")) for f in feeds)
    assert any(f.podcast for f in feeds) and any(not f.podcast for f in feeds)


def test_catalog_opml_imports_into_local_provider_with_categories(tmp_path, monkeypatch):
    from core import db
    from core.config import DEFAULT_CONFIG
    from providers.local import LocalProvider

    monkeypatch.setattr(db, "DB_FILE", os.path.join(tmp_path, "rss.db"))
    db.init_db()
    provider = LocalProvider(dict(DEFAULT_CONFIG))
    feeds = feed_catalog.load_catalog(_write(tmp_path, FEEDS))
    path = feed_catalog.write_temp_opml(feeds)
    try:
        assert provider.import_opml(path)
    finally:
        os.remove(path)
    got = {f.url: f.category for f in provider.get_feeds()}
    assert got == {
        "https://a.cz/rss": "Zpravodajství",
        "https://b.cz/rss": "Technologie a IT",
        "https://c.cz/pod.rss": "Podcasty – Zprávy",
    }


def test_catalog_builder_lowercases_url_scheme():
    import importlib.util

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "build_czech_catalog.py")
    spec = importlib.util.spec_from_file_location("build_czech_catalog", path)
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    assert builder.clean_url("Https://Anchor.FM/s/AbC/podcast/rss") == "https://anchor.fm/s/AbC/podcast/rss"
    assert builder.clean_url("https://a.cz/rss?x=Y") == "https://a.cz/rss?x=Y"
