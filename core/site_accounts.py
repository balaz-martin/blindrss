"""Site logins: cookies for websites that need an account (e.g. iDNES.cz Premium).

Each account has a name, the domains it covers and a login page. Its cookies are
captured from the login window (gui/site_login.py), imported from an installed
browser or loaded from a cookies.txt / JSON export.

Stored cookies are attached automatically to every request for a matching domain
(``core.utils.safe_requests_get``), to the range cache proxy and to yt-dlp.

The file lives in ``accounts/accounts.json`` next to config.json. On Windows the
payload is encrypted with DPAPI, so only the same Windows user can read it.
"""

from __future__ import annotations

import atexit
import base64
import copy
import http.cookiejar
import json
import logging
import os
import re
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from urllib.parse import urlparse

from core.config import APP_DIR

log = logging.getLogger(__name__)

ACCOUNTS_DIR = os.path.join(APP_DIR, "accounts")
ACCOUNTS_FILE = os.path.join(ACCOUNTS_DIR, "accounts.json")
# Persistent WebView2 profile of the login window (keeps you logged in there too).
BROWSER_PROFILE_DIR = os.path.join(ACCOUNTS_DIR, "browser")

_FILE_VERSION = 1
_DPAPI_ENTROPY = b"BlindRSS site accounts"

# Ready-made accounts offered in the Add dialog. Domains cover the login (SSO) hosts too.
PRESETS: list[dict] = [
    {"name": "iDNES.cz", "domains": ["idnes.cz"], "login_url": "https://www.idnes.cz/ucet/prihlasit"},
    {"name": "Lidovky.cz", "domains": ["lidovky.cz", "idnes.cz"], "login_url": "https://www.lidovky.cz/ucet/prihlasit"},
    {"name": "Deník N", "domains": ["denikn.cz"], "login_url": "https://denikn.cz/"},
    {"name": "Respekt", "domains": ["respekt.cz"], "login_url": "https://www.respekt.cz/"},
    {"name": "Hospodářské noviny", "domains": ["hn.cz", "ihned.cz"], "login_url": "https://www.hn.cz/"},
    {"name": "Seznam Zprávy", "domains": ["seznamzpravy.cz", "seznam.cz", "szn.cz"], "login_url": "https://login.szn.cz/"},
    {"name": "Aktuálně.cz", "domains": ["aktualne.cz"], "login_url": "https://www.aktualne.cz/"},
    {"name": "Echo24", "domains": ["echo24.cz"], "login_url": "https://www.echo24.cz/"},
]

# Browsers yt-dlp can read cookies from, with display names.
BROWSERS: list[tuple[str, str]] = [
    ("firefox", "Firefox"),
    ("edge", "Microsoft Edge"),
    ("chrome", "Google Chrome"),
    ("brave", "Brave"),
    ("opera", "Opera"),
    ("vivaldi", "Vivaldi"),
    ("chromium", "Chromium"),
]


# --------------------------------------------------------------------------- domains

def normalize_domain(text: str) -> str:
    """'https://www.iDNES.cz/foo' -> 'idnes.cz'. Returns '' when it is not a domain."""
    s = str(text or "").strip().lower()
    if not s:
        return ""
    if "://" in s:
        s = urlparse(s).hostname or ""
    else:
        s = s.split("/", 1)[0].split(":", 1)[0]
    s = s.strip(".")
    if s.startswith("www."):
        s = s[4:]
    if "." not in s or not re.fullmatch(r"[a-z0-9.\-]+", s) or ".." in s:
        return ""
    return s


def parse_domains(text) -> list[str]:
    """Split a user-entered list ('idnes.cz, lidovky.cz') into normalized domains."""
    if isinstance(text, (list, tuple)):
        parts = list(text)
    else:
        parts = re.split(r"[\s,;]+", str(text or ""))
    out: list[str] = []
    for p in parts:
        d = normalize_domain(p)
        if d and d not in out:
            out.append(d)
    return out


def host_matches(host: str, domain: str) -> bool:
    host = str(host or "").lower().strip(".")
    domain = str(domain or "").lower().strip(".")
    if not host or not domain:
        return False
    return host == domain or host.endswith("." + domain)


def _host_of(url: str) -> str:
    try:
        return (urlparse(str(url or "")).hostname or "").lower()
    except Exception:
        return ""


# --------------------------------------------------------------------------- cookie consent walls

# URL fragments of cookie-consent pages ("consent or pay" walls) that sites redirect to.
CONSENT_URL_MARKERS = (
    "nastaveni-souhlasu",      # iDNES/Lidovky (MAFRA), Seznam CMP
    "cmp.seznam.cz",
    "consent.google.",
    "consent.youtube.",
    "consent.yahoo.",
    "/cookiewall",
    "cookie-wall",
    "/consent?",
    "/privacy-gate",
    "/souhlas-s-cookies",
)


def is_consent_url(url: str) -> bool:
    low = str(url or "").lower()
    return any(m in low for m in CONSENT_URL_MARKERS)


def registrable_domain(host: str) -> str:
    """'www.novinky.cz' -> 'novinky.cz', 'news.bbc.co.uk' -> 'bbc.co.uk' (simple heuristic)."""
    host = normalize_domain(host)
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "gov", "ac", "edu"):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def consent_domains(article_url: str, wall_url: str = "") -> list[str]:
    """Domains whose cookies hold the consent: the article's site and the consent service's."""
    out = []
    for u in (article_url, wall_url):
        d = registrable_domain(_host_of(u))
        if d and d not in out:
            out.append(d)
    return out


# --------------------------------------------------------------------------- DPAPI

def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _blob(b: bytes):
        buf = ctypes.create_string_buffer(b, len(b))
        return _Blob(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    blob_in, _keep_in = _blob(data)
    blob_entropy, _keep_entropy = _blob(_DPAPI_ENTROPY)
    blob_out = _Blob()
    flags = 0x1  # CRYPTPROTECT_UI_FORBIDDEN
    if protect:
        ok = crypt32.CryptProtectData(
            ctypes.byref(blob_in), "BlindRSS", ctypes.byref(blob_entropy), None, None, flags, ctypes.byref(blob_out)
        )
    else:
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, ctypes.byref(blob_entropy), None, None, flags, ctypes.byref(blob_out)
        )
    if not ok:
        raise OSError(ctypes.GetLastError(), "DPAPI call failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def protect_bytes(data: bytes) -> tuple[str, str]:
    """Return (encoding, text) for storing secret bytes."""
    if sys.platform.startswith("win"):
        try:
            return "dpapi", base64.b64encode(_dpapi(data, True)).decode("ascii")
        except Exception:
            log.exception("DPAPI encryption failed; storing site accounts unencrypted")
    return "plain", base64.b64encode(data).decode("ascii")


def unprotect_bytes(encoding: str, text: str) -> bytes:
    raw = base64.b64decode(text.encode("ascii"))
    if encoding == "dpapi":
        return _dpapi(raw, False)
    if encoding == "plain":
        return raw
    raise ValueError(f"Unknown encoding: {encoding}")


def write_protected_json(path: str, obj) -> None:
    payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    encoding, text = protect_bytes(payload)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"version": _FILE_VERSION, "encoding": encoding, "payload": text}, f)
    os.replace(tmp, path)


def read_protected_json(path: str):
    with open(path, "r", encoding="utf-8") as f:
        wrapper = json.load(f)
    data = unprotect_bytes(str(wrapper.get("encoding") or ""), str(wrapper.get("payload") or ""))
    return json.loads(data.decode("utf-8"))


# --------------------------------------------------------------------------- cookies

def _clean_cookie(d: dict) -> dict | None:
    """Normalize a cookie dict (our format) or return None when unusable."""
    if not isinstance(d, dict):
        return None
    name = str(d.get("name") or "")
    domain = str(d.get("domain") or "").strip().lower()
    if not name or not domain:
        return None
    expires = d.get("expires")
    try:
        expires = int(float(expires)) if expires not in (None, "", -1, "-1") else None
    except (TypeError, ValueError):
        expires = None
    if expires is not None and expires <= 0:
        expires = None
    return {
        "name": name,
        "value": str(d.get("value") if d.get("value") is not None else ""),
        "domain": domain,
        "path": str(d.get("path") or "/"),
        "expires": expires,
        "secure": bool(d.get("secure")),
        "http_only": bool(d.get("http_only", d.get("httpOnly", False))),
    }


def cookie_from_cookiejar(c: http.cookiejar.Cookie) -> dict | None:
    http_only = False
    try:
        http_only = c.has_nonstandard_attr("HttpOnly") or c.has_nonstandard_attr("httponly")
    except Exception:
        pass
    return _clean_cookie({
        "name": c.name,
        "value": c.value,
        "domain": c.domain,
        "path": c.path,
        "expires": c.expires,
        "secure": c.secure,
        "http_only": http_only,
    })


def cookie_from_cdp(d: dict) -> dict | None:
    """Convert a Chrome DevTools Protocol cookie (Storage.getCookies)."""
    if not isinstance(d, dict):
        return None
    expires = d.get("expires")
    if d.get("session") or expires in (None, -1):
        expires = None
    return _clean_cookie({
        "name": d.get("name"),
        "value": d.get("value"),
        "domain": d.get("domain"),
        "path": d.get("path"),
        "expires": expires,
        "secure": d.get("secure"),
        "http_only": d.get("httpOnly"),
    })


def cookie_to_cookiejar(d: dict) -> http.cookiejar.Cookie:
    domain = d["domain"]
    return http.cookiejar.Cookie(
        version=0,
        name=d["name"],
        value=d["value"],
        port=None,
        port_specified=False,
        domain=domain,
        domain_specified=domain.startswith("."),
        domain_initial_dot=domain.startswith("."),
        path=d.get("path") or "/",
        path_specified=True,
        secure=bool(d.get("secure")),
        expires=d.get("expires"),
        discard=d.get("expires") is None,
        comment=None,
        comment_url=None,
        rest={"HttpOnly": None} if d.get("http_only") else {},
    )


def _cookie_key(d: dict) -> tuple:
    return (d["name"], d["domain"], d.get("path") or "/")


def cookie_matches_domains(cookie: dict, domains: list[str]) -> bool:
    cd = str(cookie.get("domain") or "").lower().strip(".")
    return any(host_matches(cd, dom) for dom in domains or [])


def filter_cookies(cookies, domains: list[str]) -> list[dict]:
    """Keep only valid cookies belonging to ``domains``; later duplicates win."""
    by_key: dict[tuple, dict] = {}
    for c in cookies or []:
        cc = _clean_cookie(c)
        if cc and cookie_matches_domains(cc, domains):
            by_key[_cookie_key(cc)] = cc
    return list(by_key.values())


def is_expired(cookie: dict, now: float | None = None) -> bool:
    exp = cookie.get("expires")
    return exp is not None and exp <= (now if now is not None else time.time())


def load_cookies_file(path: str) -> list[dict]:
    """Read a Netscape cookies.txt or a JSON export (Cookie-Editor / EditThisCookie / CDP)."""
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        text = f.read()
    stripped = text.lstrip()
    if stripped.startswith("[") or stripped.startswith("{"):
        data = json.loads(stripped)
        if isinstance(data, dict):
            data = data.get("cookies") or []
        out = []
        for item in data if isinstance(data, list) else []:
            if not isinstance(item, dict):
                continue
            item = dict(item)
            if "expirationDate" in item and "expires" not in item:
                item["expires"] = item.get("expirationDate")
            if item.get("hostOnly") is False and item.get("domain") and not str(item["domain"]).startswith("."):
                item["domain"] = "." + str(item["domain"])
            c = cookie_from_cdp(item)
            if c:
                out.append(c)
        return out

    jar = http.cookiejar.MozillaCookieJar()
    # MozillaCookieJar insists on the magic header line; add it when missing.
    if not re.match(r"#( Netscape)? HTTP Cookie File", text):
        text = "# Netscape HTTP Cookie File\n" + text
    # "#HttpOnly_" prefixed lines are cookies, not comments.
    http_only_keys = set()
    lines = []
    for line in text.splitlines():
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
            http_only_keys.add(line.split("\t", 1)[0])
        lines.append(line)
    fd, tmp = tempfile.mkstemp(suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        jar.load(tmp, ignore_discard=True, ignore_expires=True)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    out = []
    for c in jar:
        d = cookie_from_cookiejar(c)
        if d:
            if c.domain in http_only_keys:
                d["http_only"] = True
            out.append(d)
    return out


def load_browser_cookies(browser: str, profile: str | None = None) -> list[dict]:
    """Read cookies from an installed browser through yt-dlp. Raises on failure."""
    from yt_dlp.cookies import extract_cookies_from_browser

    class _Logger:
        def debug(self, msg, *a, **k):
            log.debug("browser cookies: %s", msg)

        info = debug

        def warning(self, msg, *a, **k):
            log.warning("browser cookies: %s", msg)

        def error(self, msg, *a, **k):
            log.error("browser cookies: %s", msg)

    jar = extract_cookies_from_browser(browser, profile, _Logger())
    return [d for d in (cookie_from_cookiejar(c) for c in jar) if d]


# --------------------------------------------------------------------------- accounts

@dataclass
class SiteAccount:
    id: str
    name: str
    domains: list[str]
    login_url: str = ""
    cookies: list[dict] = field(default_factory=list)
    source: str = ""  # "window", "browser:<name>", "file", "manual"
    updated_at: float = 0.0
    # Also remember new cookies the site sets during normal requests. Off by default:
    # metered paywalls count free articles in cookies.
    collect: bool = False

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "domains": list(self.domains),
            "login_url": self.login_url,
            "cookies": list(self.cookies),
            "source": self.source,
            "updated_at": self.updated_at,
            "collect": self.collect,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SiteAccount | None":
        if not isinstance(d, dict):
            return None
        domains = parse_domains(d.get("domains") or [])
        if not domains:
            return None
        return cls(
            id=str(d.get("id") or uuid.uuid4().hex),
            name=str(d.get("name") or domains[0]),
            domains=domains,
            login_url=str(d.get("login_url") or ""),
            cookies=filter_cookies(d.get("cookies") or [], domains),
            source=str(d.get("source") or ""),
            updated_at=float(d.get("updated_at") or 0.0),
            collect=bool(d.get("collect", False)),
        )

    def effective_login_url(self) -> str:
        return self.login_url or f"https://www.{self.domains[0]}/"

    def matches_host(self, host: str) -> bool:
        return any(host_matches(host, d) for d in self.domains)

    def valid_cookies(self, now: float | None = None) -> list[dict]:
        return [c for c in self.cookies if not is_expired(c, now)]

    def status(self, now: float | None = None) -> dict:
        """Summary for the UI: counts and the latest expiry of persistent cookies."""
        now = now if now is not None else time.time()
        valid = self.valid_cookies(now)
        expiries = [c["expires"] for c in valid if c.get("expires")]
        return {
            "total": len(self.cookies),
            "valid": len(valid),
            "expired": len(self.cookies) - len(valid),
            "session": sum(1 for c in valid if not c.get("expires")),
            "expires": max(expiries) if expiries else None,
        }


class SiteAccountStore:
    def __init__(self, path: str = ACCOUNTS_FILE):
        self.path = path
        self._lock = threading.RLock()
        self._accounts: list[SiteAccount] = []
        self._loaded = False
        self._revision = 0
        self._jar_cache = None
        self._jar_revision = -1
        self._netscape_cache: dict[tuple, str] = {}

    # -- persistence
    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            self._loaded = True
            if not os.path.exists(self.path):
                return
            try:
                data = read_protected_json(self.path)
                for item in (data or {}).get("accounts") or []:
                    acc = SiteAccount.from_dict(item)
                    if acc:
                        self._accounts.append(acc)
            except Exception:
                log.exception("Failed to load site accounts from %s", self.path)

    def save(self) -> None:
        with self._lock:
            self._ensure_loaded()
            data = {"accounts": [a.to_dict() for a in self._accounts]}
            try:
                write_protected_json(self.path, data)
            except Exception:
                log.exception("Failed to save site accounts")
                raise

    def _changed(self) -> None:
        self._revision += 1
        self.save()

    # -- queries
    @property
    def revision(self) -> int:
        self._ensure_loaded()
        return self._revision

    def accounts(self) -> list[SiteAccount]:
        self._ensure_loaded()
        with self._lock:
            return [copy.deepcopy(a) for a in self._accounts]

    def get(self, account_id: str) -> SiteAccount | None:
        self._ensure_loaded()
        with self._lock:
            for a in self._accounts:
                if a.id == account_id:
                    return copy.deepcopy(a)
        return None

    def accounts_for_url(self, url: str) -> list[SiteAccount]:
        host = _host_of(url)
        if not host:
            return []
        self._ensure_loaded()
        with self._lock:
            return [copy.deepcopy(a) for a in self._accounts if a.cookies and a.matches_host(host)]

    def has_cookies_for_url(self, url: str) -> bool:
        host = _host_of(url)
        if not host:
            return False
        self._ensure_loaded()
        with self._lock:
            return any(a.cookies and a.matches_host(host) for a in self._accounts)

    def wants_url(self, url: str) -> bool:
        """True when requests to ``url`` send stored cookies or collect new ones."""
        host = _host_of(url)
        if not host:
            return False
        self._ensure_loaded()
        with self._lock:
            return any((a.cookies or a.collect) and a.matches_host(host) for a in self._accounts)

    # -- edits
    def add(self, name: str, domains, login_url: str = "", collect: bool = False) -> SiteAccount:
        doms = parse_domains(domains)
        if not doms:
            raise ValueError("At least one domain is required")
        acc = SiteAccount(id=uuid.uuid4().hex, name=str(name or doms[0]).strip(), domains=doms,
                          login_url=str(login_url or "").strip(), collect=bool(collect))
        self._ensure_loaded()
        with self._lock:
            self._accounts.append(acc)
            self._changed()
        return copy.deepcopy(acc)

    def update(self, account_id: str, name: str | None = None, domains=None, login_url: str | None = None,
               collect: bool | None = None) -> None:
        self._ensure_loaded()
        with self._lock:
            acc = self._find(account_id)
            if name is not None:
                acc.name = str(name).strip() or acc.name
            if domains is not None:
                doms = parse_domains(domains)
                if not doms:
                    raise ValueError("At least one domain is required")
                acc.domains = doms
                acc.cookies = filter_cookies(acc.cookies, doms)
            if login_url is not None:
                acc.login_url = str(login_url).strip()
            if collect is not None:
                acc.collect = bool(collect)
            self._changed()

    def remove(self, account_id: str) -> None:
        self._ensure_loaded()
        with self._lock:
            self._accounts = [a for a in self._accounts if a.id != account_id]
            self._changed()

    def set_cookies(self, account_id: str, cookies, source: str = "") -> int:
        """Replace the account's cookies with those matching its domains. Returns the count kept."""
        self._ensure_loaded()
        with self._lock:
            acc = self._find(account_id)
            acc.cookies = filter_cookies(cookies, acc.domains)
            acc.source = source
            acc.updated_at = time.time()
            self._changed()
            return len(acc.cookies)

    def merge_cookies(self, account_id: str, cookies, source: str = "") -> int:
        """Add/replace cookies (new values win) without dropping the account's other cookies."""
        self._ensure_loaded()
        with self._lock:
            acc = self._find(account_id)
            acc.cookies = filter_cookies(list(acc.cookies) + list(cookies or []), acc.domains)
            if source and not acc.source:
                acc.source = source
            acc.updated_at = time.time()
            self._changed()
            return len(acc.cookies)

    def find_for_url(self, url: str) -> SiteAccount | None:
        """The first account whose domains cover ``url`` (with or without cookies)."""
        host = _host_of(url)
        self._ensure_loaded()
        with self._lock:
            for a in self._accounts:
                if host and a.matches_host(host):
                    return copy.deepcopy(a)
        return None

    def clear_cookies(self, account_id: str) -> None:
        self.set_cookies(account_id, [], source="")

    def upsert_cookie(self, account_id: str, cookie: dict, replace_key: tuple | None = None) -> dict:
        """Add or replace one cookie (manual editing). ``replace_key`` is the edited cookie's old key."""
        cleaned = _clean_cookie(cookie)
        if not cleaned:
            raise ValueError("Cookie needs a name and a domain")
        self._ensure_loaded()
        with self._lock:
            acc = self._find(account_id)
            if not cookie_matches_domains(cleaned, acc.domains):
                raise ValueError("The cookie domain does not belong to this site")
            drop = {_cookie_key(cleaned)}
            if replace_key:
                drop.add(tuple(replace_key))
            acc.cookies = [c for c in acc.cookies if _cookie_key(c) not in drop] + [cleaned]
            acc.source = acc.source or "manual"
            acc.updated_at = time.time()
            self._changed()
            return dict(cleaned)

    def delete_cookies(self, account_id: str, keys) -> int:
        keys = {tuple(k) for k in keys or []}
        self._ensure_loaded()
        with self._lock:
            acc = self._find(account_id)
            before = len(acc.cookies)
            acc.cookies = [c for c in acc.cookies if _cookie_key(c) not in keys]
            removed = before - len(acc.cookies)
            if removed:
                self._changed()
            return removed

    def remove_expired(self, account_id: str) -> int:
        now = time.time()
        self._ensure_loaded()
        with self._lock:
            acc = self._find(account_id)
            expired = [_cookie_key(c) for c in acc.cookies if is_expired(c, now)]
        return self.delete_cookies(account_id, expired)

    def export_cookies(self, account_id: str, path: str) -> int:
        """Write the account's cookies to a Netscape cookies.txt file."""
        acc = self.get(account_id)
        if acc is None:
            raise KeyError(account_id)
        jar = http.cookiejar.MozillaCookieJar()
        for c in acc.cookies:
            jar.set_cookie(cookie_to_cookiejar(c))
        jar.save(path, ignore_discard=True, ignore_expires=True)
        return len(acc.cookies)

    def _find(self, account_id: str) -> SiteAccount:
        for a in self._accounts:
            if a.id == account_id:
                return a
        raise KeyError(account_id)

    # -- use in requests
    def cookie_jar(self):
        """A RequestsCookieJar with every valid stored cookie (domain matching is done by requests)."""
        import requests

        self._ensure_loaded()
        with self._lock:
            if self._jar_cache is not None and self._jar_revision == self._revision:
                return self._jar_cache
            jar = requests.cookies.RequestsCookieJar()
            now = time.time()
            for acc in self._accounts:
                for c in acc.valid_cookies(now):
                    jar.set_cookie(cookie_to_cookiejar(c))
            self._jar_cache = jar
            self._jar_revision = self._revision
            return jar

    def absorb_response(self, resp) -> None:
        """Keep sessions fresh: store cookies the site sets/rotates for a logged-in domain."""
        try:
            responses = list(getattr(resp, "history", None) or []) + [resp]
        except Exception:
            return
        updates = []
        for r in responses:
            try:
                for c in r.cookies:
                    d = cookie_from_cookiejar(c)
                    if d:
                        updates.append(d)
            except Exception:
                continue
        if not updates:
            return
        self._ensure_loaded()
        with self._lock:
            changed = False
            for d in updates:
                for acc in self._accounts:
                    if not (acc.cookies or acc.collect) or not cookie_matches_domains(d, acc.domains):
                        continue
                    key = _cookie_key(d)
                    for i, old in enumerate(acc.cookies):
                        if _cookie_key(old) == key:
                            if old.get("value") != d["value"] or old.get("expires") != d.get("expires"):
                                d["http_only"] = d["http_only"] or bool(old.get("http_only"))
                                acc.cookies[i] = d
                                changed = True
                            break
                    else:
                        acc.cookies.append(d)
                        changed = True
            if changed:
                try:
                    self._changed()
                except Exception:
                    pass

    def netscape_cookie_file(self, url: str) -> str | None:
        """Write the cookies for ``url``'s accounts to a temp cookies.txt (for yt-dlp)."""
        accounts = self.accounts_for_url(url)
        if not accounts:
            return None
        key = (tuple(sorted(a.id for a in accounts)), self._revision)
        with self._lock:
            cached = self._netscape_cache.get(key)
            if cached and os.path.exists(cached):
                return cached
            jar = http.cookiejar.MozillaCookieJar()
            now = time.time()
            for acc in accounts:
                for c in acc.valid_cookies(now):
                    jar.set_cookie(cookie_to_cookiejar(c))
            fd, path = tempfile.mkstemp(prefix="blindrss-cookies-", suffix=".txt")
            os.close(fd)
            jar.save(path, ignore_discard=True, ignore_expires=True)
            self._netscape_cache[key] = path
            _register_temp_file(path)
            return path


_temp_files: list[str] = []


def _register_temp_file(path: str) -> None:
    if not _temp_files:
        atexit.register(_cleanup_temp_files)
    _temp_files.append(path)


def _cleanup_temp_files() -> None:
    for p in _temp_files:
        try:
            os.remove(p)
        except OSError:
            pass


_store: SiteAccountStore | None = None
_store_lock = threading.Lock()


def get_store() -> SiteAccountStore:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = SiteAccountStore()
    return _store


def apply_to_request(url: str, kwargs: dict) -> bool:
    """Add stored cookies to requests kwargs when ``url`` belongs to a site account."""
    try:
        store = get_store()
        if not store.wants_url(url):
            return False
        if not store.has_cookies_for_url(url):
            return True  # nothing to send yet, but collect what the site sets
        jar = store.cookie_jar()
        existing = kwargs.get("cookies")
        if existing:
            import requests

            merged = requests.cookies.RequestsCookieJar()
            merged.update(jar)
            if isinstance(existing, dict):
                for k, v in existing.items():
                    merged.set(k, v)
            else:
                merged.update(existing)
            kwargs["cookies"] = merged
        else:
            kwargs["cookies"] = jar
        return True
    except Exception:
        log.debug("Could not apply site account cookies", exc_info=True)
        return False


def ytdlp_cookie_file(url: str) -> str | None:
    """Path to a cookies.txt with the site-account cookies for ``url``, or None."""
    try:
        return get_store().netscape_cookie_file(url)
    except Exception:
        log.debug("Could not write yt-dlp cookie file", exc_info=True)
        return None
