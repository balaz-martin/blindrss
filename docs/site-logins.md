# Site logins (paywalled websites and cookies)

Some websites (for example iDNES.cz Premium) only show full articles, or even their feeds, to
logged-in subscribers. **Tools > Site Logins** stores a login for such sites, and BlindRSS then
sends the site's cookies with its own requests, as a browser would.

## For users

### Add an account

1. **Tools > Site Logins > Add...**
2. Pick a site from the list (iDNES.cz, Lidovky.cz, Deník N, Respekt, Hospodářské noviny,
   Seznam Zprávy, Aktuálně.cz, Echo24) or *Other site* and fill in:
   - **Name**: any label.
   - **Domains**: comma-separated, e.g. `idnes.cz`. Subdomains are included
     (`premium.idnes.cz`, `www.idnes.cz`). If the site logs in on a different server
     (e.g. Seznam uses `szn.cz`), add that domain too.
   - **Login page**: where the login window opens.
3. Confirm, then choose how to log in.

### Log in (recommended)

**Log in...** opens the login page in a built-in browser window (Microsoft Edge WebView2, part of
Windows 10/11). The keyboard focus is in the web page, so the screen reader reads it as in a browser.

- Log in as usual, then press **Ctrl+S** or the **Save login** button.
- **Ctrl+L** moves to the address field, **Alt+B** (*Zpět* in Czech: **Alt+Z**) goes back.
- Closing the window asks whether to save.
- Popups (e.g. "log in with Google/Seznam") open in the same window.

The window keeps its own browser profile (`accounts\browser\`), so you stay logged in there too
and renewing a login is usually just *Log in* > *Ctrl+S*.

### Import from a browser

**Import from browser...** reads the site's cookies from Firefox, Edge, Chrome, Brave, Opera,
Vivaldi or Chromium (you must be logged in to the site there).

- Chrome and Edge lock their cookie database while running: close them first.
- Recent Chrome versions encrypt cookies with app-bound encryption, which other programs cannot
  read. Firefox or the login window are more reliable.

### Import a cookie file

**Import cookie file...** accepts a Netscape `cookies.txt` (as written by yt-dlp or the
"Get cookies.txt" extensions) or a JSON export (Cookie-Editor, EditThisCookie, DevTools format).

### Status and log out

The list shows each account's status: *Not logged in*, *Login expired*, or the number of cookies
and the date until which they are valid. **Log out** forgets the saved cookies (log out on the web
page inside the login window to end that session too). **Remove** deletes the account.

## What the cookies are used for

Cookies are sent **only to the account's domains and their subdomains**, with standard cookie
rules (domain, path, `Secure`), for:

- feed downloads (`providers/local.py`),
- full-text article extraction (`core/article_extractor.py`),
- media streamed through the local range-cache proxy (`core/range_cache_proxy.py`),
- yt-dlp extraction in the player and discovery (`cookiefile` / `--cookies`).

When a site sets or rotates a cookie for a logged-in domain, the stored value is updated, so
sliding sessions stay valid.

Hosted providers (Miniflux, Inoreader, ...) download feeds on their own servers, so site logins
only help there for full-text extraction and media, not for the feed itself.

## Storage and security

- File: `accounts\accounts.json` next to `BlindRSS.exe`
  (installed app: `%LOCALAPPDATA%\Programs\BlindRSS\accounts\`).
- The content (account list and cookies) is encrypted with **Windows DPAPI** for the current
  Windows user (`CryptProtectData` with an application-specific entropy). Other Windows users and
  other computers cannot decrypt it; copying the file to another PC will not carry the logins over.
- On non-Windows systems the file is stored base64-encoded, **not encrypted**.
- Passwords are never stored, only the cookies the site issues after login.
- The installer never ships or deletes `accounts\`; uninstalling leaves it in place. Delete the
  folder to remove all logins and the login window's browser profile.
- While the login window is open, its browser listens on a random local DevTools port
  (`127.0.0.1` only) so BlindRSS can read the cookies. It closes with the window. During that time
  another program running under the same Windows user could connect to it.

## Implementation

| File | Role |
| --- | --- |
| `core/site_accounts.py` | `SiteAccount` / `SiteAccountStore`: accounts, domain matching, DPAPI storage, cookie import (browser via yt-dlp, `cookies.txt`, JSON), `apply_to_request()`, `ytdlp_cookie_file()`, `absorb_response()`. |
| `gui/site_accounts_dialog.py` | Site Logins manager and the add/edit dialog. |
| `gui/site_login.py` | Login window. Runs as a child process: `BlindRSS.exe --site-login --url ... --domains ... --out ...`. |
| `core/utils.py` | `safe_requests_get` / `safe_requests_head` attach matching cookies; pass `use_site_accounts=False` to opt out. |

### Why a separate process and the DevTools protocol

WebView2 does not write session cookies to disk, and wxPython has no cookie API. The login process
starts WebView2 with its own user-data folder (`WEBVIEW2_USER_DATA_FOLDER`) and
`--remote-debugging-port=0`. On *Save login* it calls `Storage.getCookies` over the DevTools
WebSocket (aiohttp), which returns every cookie including HttpOnly and session ones. It filters
them to the account's domains and writes them DPAPI-encrypted to a temp file that the main process
reads and deletes. Running in a separate process keeps the DevTools port open only while the
window is open and lets WebView2 shut down cleanly.

WebView2 keeps keystrokes inside the page, so Ctrl+S / Ctrl+L are forwarded from the page by a
small user script (`AddUserScript` + `AddScriptMessageHandler`).

### Stored format

```json
{"version": 1, "encoding": "dpapi", "payload": "<base64>"}
```

Decrypted payload:

```json
{"accounts": [{
  "id": "…", "name": "iDNES.cz", "domains": ["idnes.cz"],
  "login_url": "https://www.idnes.cz/ucet/prihlasit",
  "source": "window", "updated_at": 1764970000.0,
  "cookies": [{"name": "…", "value": "…", "domain": ".idnes.cz", "path": "/",
               "expires": 1767560000, "secure": true, "http_only": true}]
}]}
```

`expires: null` marks a session cookie; BlindRSS keeps it until the site replaces it or you log out.

### Tests

`tests/test_site_accounts.py` covers domain parsing and matching (no lookalike domains), the
encrypted round trip, which hosts receive which cookies, `safe_requests_get` integration and
opt-out, cookie rotation, `cookies.txt`/JSON import, and the yt-dlp cookie file.
