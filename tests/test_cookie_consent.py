import http.cookiejar
import time

import pytest
import requests

from core import article_extractor as ae
from core import i18n
from core import site_accounts as sa
from core import utils


@pytest.fixture
def store(tmp_path, monkeypatch):
    s = sa.SiteAccountStore(str(tmp_path / "accounts.json"))
    monkeypatch.setattr(sa, "_store", s)
    return s


@pytest.fixture(autouse=True)
def _clear_walls():
    ae.clear_consent_walls()
    yield
    ae.clear_consent_walls()


class FakeResp:
    def __init__(self, url, text="", status=200):
        self.url = url
        self.text = text
        self.status_code = status
        self.encoding = "utf-8"
        self.history = []
        self.cookies = requests.cookies.RequestsCookieJar()


IDNES_WALL_TEXT = (
    "Pokud využijete místo platby udělení souhlasu s reklamou (tj. souhlas s využitím cookies a dalších "
    "síťových identifikátorů pro účely cílení reklamy), budou Vám zobrazovány reklamy. Nastavení souhlasu "
    "můžete kdykoli změnit. Bez reklam za 49 Kč měsíčně. Souhlasím. Cookies používáme také pro analýzu."
)


def test_consent_url_detection_and_domains():
    assert sa.is_consent_url("https://www.idnes.cz/nastaveni-souhlasu?url=https%3A%2F%2Fwww.idnes.cz%2Fx")
    assert sa.is_consent_url("https://cmp.seznam.cz/nastaveni-souhlasu?service=bcr")
    assert sa.is_consent_url("https://consent.google.com/ml?continue=x")
    assert not sa.is_consent_url("https://www.idnes.cz/zpravy/domaci/clanek.A261204")
    assert sa.registrable_domain("www.novinky.cz") == "novinky.cz"
    assert sa.registrable_domain("news.bbc.co.uk") == "bbc.co.uk"
    assert sa.consent_domains("https://www.novinky.cz/clanek/1", "https://cmp.seznam.cz/nastaveni-souhlasu") == [
        "novinky.cz", "seznam.cz"]
    assert sa.consent_domains("https://www.idnes.cz/a", "https://www.idnes.cz/nastaveni-souhlasu") == ["idnes.cz"]


def test_strip_cookie_notices_keeps_article_text():
    text = (
        "Vláda schválila rozpočet.\n"
        "Tento web používá soubory cookies k personalizaci reklam a analýze návštěvnosti.\n"
        "Souhlasím\n"
        "Přijmout vše\n"
        "Recept: upečte cookies s čokoládou při 180 stupních.\n"
        "We use cookies to improve your experience. Accept all to continue.\n"
        "Poslanci budou hlasovat ve středu."
    )
    out = ae._strip_cookie_notices(text)
    assert "Vláda schválila rozpočet." in out
    assert "Poslanci budou hlasovat ve středu." in out
    assert "upečte cookies s čokoládou" in out
    assert "používá soubory cookies" not in out
    assert "Souhlasím" not in out and "Přijmout vše" not in out
    assert "We use cookies" not in out


def test_consent_wall_text_detection():
    assert ae.looks_like_consent_wall(IDNES_WALL_TEXT)
    assert not ae.looks_like_consent_wall("Běžný článek o politice. " * 50)
    long_article = ("Běžný článek o ekonomice a trzích. " * 300) + " Nastavení souhlasu s cookies."
    assert not ae.looks_like_consent_wall(long_article)


def test_redirect_to_consent_page_raises_consent_required(monkeypatch):
    article = "https://www.idnes.cz/zpravy/domaci/clanek.A261204_1"
    wall = "https://www.idnes.cz/nastaveni-souhlasu?url=x"
    monkeypatch.setattr(utils, "safe_requests_get", lambda url, **kw: FakeResp(wall, "<html>wall</html>"))
    with pytest.raises(ae.ConsentRequiredError) as info:
        ae.extract_full_article(article)
    assert info.value.wall_url == wall
    assert ae.consent_wall_for(article) == wall

    # With feed content available the user gets the feed text, never the consent page.
    rendered = ae.render_full_article(article, fallback_html="<p>Text z kanálu o rozpočtu.</p>",
                                      fallback_title="Rozpočet", prefer_feed_content=False)
    assert "Text z kanálu o rozpočtu." in rendered
    assert "souhlas" not in rendered.lower()

    with pytest.raises(ae.ConsentRequiredError):
        ae.render_full_article(article, fallback_html="", prefer_feed_content=False)


def test_inline_consent_wall_is_not_shown_as_article(monkeypatch):
    article = "https://www.example.cz/clanek/1"
    html = "<html><body><article><p>" + IDNES_WALL_TEXT + "</p></article></body></html>"
    monkeypatch.setattr(utils, "safe_requests_get", lambda url, **kw: FakeResp(article, html))
    with pytest.raises(ae.ConsentRequiredError):
        ae.extract_full_article(article)


def test_full_text_header_is_translated():
    before = i18n.get_language()
    try:
        i18n.set_language("cs")
        out = ae.render_full_article("", fallback_html="<p>Obsah článku je tady a je dost dlouhý.</p>",
                                     fallback_title="Nadpis", fallback_author="")
        assert out.startswith("Název: Nadpis\nAutor: (neznámý)")
        assert "Title:" not in out and "Author:" not in out
    finally:
        i18n.set_language(before)


def test_merge_and_find_for_url(store):
    acc = store.add("Novinky", "novinky.cz, seznam.cz")
    store.set_cookies(acc.id, [{"name": "login", "value": "L", "domain": ".seznam.cz"}], "window")
    count = store.merge_cookies(acc.id, [
        {"name": "euconsent-v2", "value": "C", "domain": ".novinky.cz"},
        {"name": "login", "value": "L2", "domain": ".seznam.cz"},
        {"name": "other", "value": "x", "domain": ".example.com"},
    ], "consent")
    assert count == 2
    values = {c["name"]: c["value"] for c in store.get(acc.id).cookies}
    assert values == {"login": "L2", "euconsent-v2": "C"}
    assert store.get(acc.id).source == "window"
    assert store.find_for_url("https://www.novinky.cz/clanek/1").id == acc.id
    assert store.find_for_url("https://example.com/") is None


def test_manual_cookie_editing(store, tmp_path):
    acc = store.add("iDNES.cz", "idnes.cz")
    store.upsert_cookie(acc.id, {"name": "a", "value": "1", "domain": ".idnes.cz", "expires": int(time.time()) + 99})
    store.upsert_cookie(acc.id, {"name": "a2", "value": "2", "domain": ".idnes.cz"}, replace_key=("a", ".idnes.cz", "/"))
    assert [c["name"] for c in store.get(acc.id).cookies] == ["a2"]
    with pytest.raises(ValueError):
        store.upsert_cookie(acc.id, {"name": "x", "value": "1", "domain": ".evil.com"})
    store.upsert_cookie(acc.id, {"name": "old", "value": "1", "domain": ".idnes.cz", "expires": int(time.time()) - 5})
    assert store.remove_expired(acc.id) == 1
    path = str(tmp_path / "export.txt")
    assert store.export_cookies(acc.id, path) == 1
    jar = http.cookiejar.MozillaCookieJar()
    jar.load(path, ignore_discard=True, ignore_expires=True)
    assert [c.name for c in jar] == ["a2"]
    assert store.delete_cookies(acc.id, [("a2", ".idnes.cz", "/")]) == 1
    assert store.get(acc.id).cookies == []


def test_collect_option_stores_new_cookies(store, monkeypatch):
    acc = store.add("Echo24", "echo24.cz", collect=True)
    jar = requests.cookies.RequestsCookieJar()
    jar.set("session", "S", domain="www.echo24.cz", path="/")
    resp = FakeResp("https://www.echo24.cz/a")
    resp.cookies = jar
    monkeypatch.setattr(utils.requests, "get", lambda url, **kw: resp)
    utils.safe_requests_get("https://www.echo24.cz/a", timeout=5)
    assert [c["name"] for c in store.get(acc.id).cookies] == ["session"]

    # Without the option, an account without cookies does not collect anything.
    acc2 = store.add("Deník N", "denikn.cz")
    jar2 = requests.cookies.RequestsCookieJar()
    jar2.set("meter", "3", domain="denikn.cz", path="/")
    resp.cookies = jar2
    utils.safe_requests_get("https://denikn.cz/1", timeout=5)
    assert store.get(acc2.id).cookies == []
    assert store.get(acc2.id).collect is False
