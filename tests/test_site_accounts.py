import http.cookiejar
import json
import os
import time

import pytest
import requests

from core import site_accounts as sa
from core import utils


@pytest.fixture
def store(tmp_path, monkeypatch):
    s = sa.SiteAccountStore(str(tmp_path / "accounts" / "accounts.json"))
    monkeypatch.setattr(sa, "_store", s)
    return s


def _cookie(name, value, domain, expires=None, path="/", secure=True, http_only=True):
    return {"name": name, "value": value, "domain": domain, "path": path, "expires": expires,
            "secure": secure, "http_only": http_only}


def _cookie_header(jar, url):
    req = requests.Request("GET", url)
    prepared = req.prepare()
    prepared.prepare_cookies(jar)
    return prepared.headers.get("Cookie", "")


def test_normalize_and_parse_domains():
    assert sa.normalize_domain("https://www.iDNES.cz/ucet/prihlasit") == "idnes.cz"
    assert sa.normalize_domain(".idnes.cz") == "idnes.cz"
    assert sa.normalize_domain("premium.idnes.cz:443") == "premium.idnes.cz"
    assert sa.normalize_domain("localhost") == ""
    assert sa.normalize_domain("not a domain") == ""
    assert sa.parse_domains("idnes.cz, lidovky.cz;idnes.cz  www.hn.cz") == ["idnes.cz", "lidovky.cz", "hn.cz"]


def test_host_matching_does_not_match_lookalike_domains():
    assert sa.host_matches("www.idnes.cz", "idnes.cz")
    assert sa.host_matches("idnes.cz", "idnes.cz")
    assert not sa.host_matches("evilidnes.cz", "idnes.cz")
    assert not sa.host_matches("idnes.cz.evil.com", "idnes.cz")


def test_store_roundtrip_is_encrypted(store, tmp_path):
    acc = store.add("iDNES.cz", "idnes.cz", "https://www.idnes.cz/ucet/prihlasit")
    kept = store.set_cookies(acc.id, [
        _cookie("sid", "secret-value", ".idnes.cz", expires=int(time.time()) + 3600),
        _cookie("other", "x", ".example.com"),
    ], source="window")
    assert kept == 1

    raw = open(store.path, encoding="utf-8").read()
    assert "secret-value" not in raw
    if os.name == "nt":
        assert json.loads(raw)["encoding"] == "dpapi"

    fresh = sa.SiteAccountStore(store.path)
    [loaded] = fresh.accounts()
    assert loaded.name == "iDNES.cz"
    assert loaded.domains == ["idnes.cz"]
    assert loaded.source == "window"
    assert [c["value"] for c in loaded.cookies] == ["secret-value"]


def test_cookie_jar_only_sends_to_matching_hosts(store):
    acc = store.add("iDNES.cz", "idnes.cz")
    store.set_cookies(acc.id, [
        _cookie("sid", "abc", ".idnes.cz"),
        _cookie("host", "only", "www.idnes.cz", secure=False),
        _cookie("old", "gone", ".idnes.cz", expires=int(time.time()) - 10),
    ])
    jar = store.cookie_jar()
    assert "sid=abc" in _cookie_header(jar, "https://premium.idnes.cz/clanek")
    assert "host=only" not in _cookie_header(jar, "https://premium.idnes.cz/clanek")
    assert "host=only" in _cookie_header(jar, "https://www.idnes.cz/")
    assert "old=" not in _cookie_header(jar, "https://www.idnes.cz/")
    assert _cookie_header(jar, "https://evilidnes.cz/") == ""
    assert _cookie_header(jar, "http://www.idnes.cz/") == "host=only"  # secure cookies stay on https


def test_apply_to_request_and_safe_requests_get(store, monkeypatch):
    acc = store.add("iDNES.cz", "idnes.cz")
    store.set_cookies(acc.id, [_cookie("sid", "abc", ".idnes.cz")])

    seen = {}

    class _Resp:
        history = []
        cookies = requests.cookies.RequestsCookieJar()

    def fake_get(url, **kwargs):
        seen[url] = kwargs.get("cookies")
        return _Resp()

    monkeypatch.setattr(utils.requests, "get", fake_get)
    utils.safe_requests_get("https://www.idnes.cz/rss", timeout=5)
    utils.safe_requests_get("https://example.com/rss", timeout=5)
    utils.safe_requests_get("https://www.idnes.cz/x", timeout=5, use_site_accounts=False)
    assert seen["https://www.idnes.cz/rss"] is not None
    assert "sid=abc" in _cookie_header(seen["https://www.idnes.cz/rss"], "https://www.idnes.cz/rss")
    assert seen["https://example.com/rss"] is None
    assert seen["https://www.idnes.cz/x"] is None

    kwargs = {"cookies": {"extra": "1"}}
    assert sa.apply_to_request("https://www.idnes.cz/", kwargs)
    header = _cookie_header(kwargs["cookies"], "https://www.idnes.cz/")
    assert "sid=abc" in header and "extra=1" in header


def test_absorb_response_updates_rotated_cookies(store):
    acc = store.add("iDNES.cz", "idnes.cz")
    store.set_cookies(acc.id, [_cookie("sid", "old", ".idnes.cz")])

    class _Resp:
        def __init__(self, cookies):
            self.cookies = cookies
            self.history = []

    jar = requests.cookies.RequestsCookieJar()
    jar.set("sid", "new", domain=".idnes.cz", path="/")
    jar.set("tracker", "t", domain=".example.com", path="/")
    store.absorb_response(_Resp(jar))

    [loaded] = sa.SiteAccountStore(store.path).accounts()
    assert {c["name"]: c["value"] for c in loaded.cookies} == {"sid": "new"}


def test_update_domains_drops_foreign_cookies(store):
    acc = store.add("Seznam", "seznamzpravy.cz, szn.cz")
    store.set_cookies(acc.id, [_cookie("a", "1", ".szn.cz"), _cookie("b", "2", ".seznamzpravy.cz")])
    store.update(acc.id, domains="seznamzpravy.cz")
    assert [c["name"] for c in store.get(acc.id).cookies] == ["b"]
    with pytest.raises(ValueError):
        store.update(acc.id, domains="nonsense")


def test_status_summary():
    now = time.time()
    acc = sa.SiteAccount(id="1", name="x", domains=["idnes.cz"], cookies=[
        _cookie("a", "1", ".idnes.cz", expires=int(now) + 100),
        _cookie("b", "1", ".idnes.cz", expires=int(now) - 100),
        _cookie("c", "1", ".idnes.cz"),
    ])
    st = acc.status(now)
    assert st == {"total": 3, "valid": 2, "expired": 1, "session": 1, "expires": int(now) + 100}
    assert acc.effective_login_url() == "https://www.idnes.cz/"


def test_load_netscape_cookie_file(tmp_path):
    p = tmp_path / "cookies.txt"
    future = int(time.time()) + 3600
    p.write_text(
        "# Netscape HTTP Cookie File\n"
        f".idnes.cz\tTRUE\t/\tTRUE\t{future}\tsid\tabc\n"
        f"#HttpOnly_.idnes.cz\tTRUE\t/\tTRUE\t{future}\tauth\tdef\n"
        "www.idnes.cz\tFALSE\t/\tFALSE\t0\tsess\tghi\n",
        encoding="utf-8",
    )
    cookies = {c["name"]: c for c in sa.load_cookies_file(str(p))}
    assert cookies["sid"]["value"] == "abc" and cookies["sid"]["expires"] == future
    assert cookies["auth"]["http_only"] is True
    assert cookies["sess"]["expires"] is None


def test_load_json_cookie_export(tmp_path):
    p = tmp_path / "cookies.json"
    p.write_text(json.dumps([
        {"name": "sid", "value": "abc", "domain": "idnes.cz", "hostOnly": False, "path": "/",
         "expirationDate": 1999999999.5, "secure": True, "httpOnly": True},
        {"name": "s", "value": "x", "domain": "www.idnes.cz", "hostOnly": True, "session": True},
    ]), encoding="utf-8")
    cookies = {c["name"]: c for c in sa.load_cookies_file(str(p))}
    assert cookies["sid"]["domain"] == ".idnes.cz"
    assert cookies["sid"]["expires"] == 1999999999
    assert cookies["sid"]["http_only"] is True
    assert cookies["s"]["domain"] == "www.idnes.cz" and cookies["s"]["expires"] is None


def test_cdp_cookie_conversion():
    c = sa.cookie_from_cdp({"name": "a", "value": "1", "domain": ".idnes.cz", "path": "/", "expires": -1,
                            "session": True, "secure": True, "httpOnly": True})
    assert c == _cookie("a", "1", ".idnes.cz")


def test_netscape_cookie_file_for_ytdlp(store):
    acc = store.add("iDNES.cz", "idnes.cz")
    store.set_cookies(acc.id, [_cookie("sid", "abc", ".idnes.cz"), _cookie("s", "x", "www.idnes.cz")])
    assert store.netscape_cookie_file("https://example.com/video") is None
    path = store.netscape_cookie_file("https://www.idnes.cz/video")
    try:
        jar = http.cookiejar.MozillaCookieJar()
        jar.load(path, ignore_discard=True, ignore_expires=True)
        assert {c.name for c in jar} == {"sid", "s"}
        assert sa.ytdlp_cookie_file("https://www.idnes.cz/video") == path
    finally:
        os.remove(path)


def test_corrupt_file_does_not_crash(tmp_path):
    p = tmp_path / "accounts.json"
    p.write_text("{not json", encoding="utf-8")
    assert sa.SiteAccountStore(str(p)).accounts() == []


def test_protected_json_roundtrip(tmp_path):
    p = str(tmp_path / "x.json")
    sa.write_protected_json(p, {"cookies": [1, "č"]})
    assert sa.read_protected_json(p) == {"cookies": [1, "č"]}
