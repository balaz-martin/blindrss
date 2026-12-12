Install anything you need.

You are a python expert skilled in yt-dlp, ffmpeg, and rss.

# BlindRSS Architecture & Dev Guide

## System Overview
- Stack: Python 3.13, wxPython (GUI), SQLite (storage), feedparser + requests.
- Entry: `main.py` -> `core.factory` -> `gui.mainframe`.
- Build: PyInstaller directory distribution (`main.spec` -> `dist/BlindRSS/BlindRSS.exe`), packaged by Inno Setup (`installer.iss`).
- Fork maintained by Martin Baláž (https://github.com/balaz-martin/blindrss); original author serrebi (original repo no longer exists). Metadata in `core/version.py`.
- App version source: `core/version.py` (`MAJOR.MINOR.PATCH`, currently 1.7.0).
- User docs: `README.md`, `CHANGELOG.md`, `docs/` (article view, read aloud, site logins, translations).
- In-app help: `data/help/cs.html` and `data/help/en.html` (F1, `core/help_docs.py`); keep both in sync with UI changes (menus, shortcuts).
- License: GNU GPL v3 (`LICENSE`; copied as `dist\BlindRSS\LICENSE.txt` by `build.bat`, shown by the installer via `LicenseFile`).

## Build & Release
- Full build/release instructions are in `build.md`.
- Mandatory release protocol: always use `.\build.bat release`.
- Never publish manually from GitHub UI/CLI without generating artifacts via `build.bat release` first.

## File Structure & Responsibilities
- `main.py`
  - App bootstrap, dependency checks, provider creation, and main frame startup.
  - Starts UI and refresh work without blocking startup.

- `core/`
  - `db.py`: SQLite schema setup/migrations, WAL/busy timeout pragmas, connection helpers, retention cleanup.
    - Includes tables: `feeds`, `articles`, `chapters`, `categories`, `playback_state`.
  - `utils.py`: Critical helpers.
    - `HEADERS` and request helpers (`safe_requests_get` / `safe_requests_head`).
    - `normalize_date(raw, title, content, url)` with priority: title > URL > feed date > content.
    - `get_chapters_batch(ids)` for list performance.
  - `range_cache_proxy.py`: Local VLC HTTP range proxy/cache.
    - Uses isolated `requests.Session` per operation for thread safety.
    - Resolves redirects early, supports partial chunk persistence, and optimized seek behavior.
  - `stream_proxy.py`: Network proxy for cast targets.
    - Serves local/remote media to external devices.
    - Supports header forwarding and HLS remuxing via ffmpeg for compatibility.
  - `feed_catalog.py`: Bundled catalog of Czech feeds/podcasts (`data/czech_feeds.json`, bundled via `main.spec` datas). Load, search (diacritics-insensitive), categories, OPML export for import. Regenerate with `tools/build_czech_catalog.py` (verifies every feed by downloading it); never hand-edit URLs into the JSON.
  - `article_html.py`: GUI-free HTML for the article view: `sanitize_html` (allowlist, absolute safe links, no scripts/images), `text_to_html`, `filter_html_to_text` (keeps only blocks present in the cleaned text), `build_document` (CSP), `RenderedText` (str carrying `.html`).
  - `article_extractor.py`: Full-text extraction (trafilatura primary, BeautifulSoup fallback), pagination merge, boilerplate cleanup.
    - Ning handling: avoid pagination-follow on `*.ning.com`; prefer web full-text for forum/topic/article links, and prefer feed fragments only for profile-style activity links.
  - `casting.py`: Unified casting manager for Chromecast, DLNA/UPnP, and AirPlay.
  - `discovery.py`: Feed/media discovery and yt-dlp URL support checks.
    - Supports direct handling/discovery logic for YouTube, Rumble, and Odysee.
  - `audio_silence.py`: Silence scanning/detection pipeline used by skip-silence playback.
  - `playback_state.py`: Resume position persistence and lock-safe playback state writes.
  - `i18n.py`: UI translations. `_()` looks up English source strings in `core/locales/<code>.py`; language from config `language` (`auto`/`en`/`cs`), applied on restart.
  - `tts.py`: Text-to-speech engines (SAPI/OneCore via comtypes, Edge via edge-tts, Azure, Google Cloud, Gemini, OpenAI), text chunking, `"tts"` config with DPAPI-encrypted keys.
  - `site_accounts.py`: Site logins (Tools > Site Logins). Accounts = name + domains + login URL + cookies, stored DPAPI-encrypted in `accounts/accounts.json`. Cookies are attached by `safe_requests_get`/`safe_requests_head` (opt out with `use_site_accounts=False`), the range cache proxy session, and yt-dlp (`cookiefile` / `--cookies`).
  - `windows_integration.py`: Windows startup registration and shortcut creation helpers.
  - `dependency_check.py`: Dependency/path handling and media tool availability logic.
  - `config.py`: Config defaults + migrations; paths are exe-relative when frozen.
  - `factory.py`: Provider wiring; initializes DB.

- `gui/`
  - `feed_catalog_dialog.py`: File > Czech Feed Catalog dialog (search, category/type filter, CheckListBox); selected feeds are imported through a temporary OPML.
  - `article_view.py`: Article pane. Edge WebView2 (Chromium) page so screen readers get browse mode (headings/links/lists); plain `wx.TextCtrl` fallback (config `article_view_web`, or WebView2 missing). TextCtrl-like API (`SetValue`/`GetValue`/`AppendText`); a `RenderedText` value shows its `.html`. Links open in the default browser; menu accelerators, Alt/F10 are forwarded from the page by a user script (WebView2 swallows keys). WebView2 data in `<app>/webview`.
  - `mainframe.py`: Main UI, feed refresh orchestration, list rendering, notifications, and menu actions.
    - Includes special views: All, Unread, Read, Favorites.
    - Includes persistent search UI and remember-last-feed restore behavior.
  - `player.py`: VLC-backed player window with proxy integration and async chapter/media load.
  - `hotkeys.py`: Global media key event filter.
  - `tray.py`: System tray icon and tray media controls.
  - `speech_reader.py`: Read aloud (F5 toggle, Shift+F5 stop) with chunked synthesis + private VLC player, and the Speech Settings dialog.
  - `site_accounts_dialog.py`: Site Logins manager (add/edit/remove, log in, import from browser or cookie file, log out).
  - `site_login.py`: Login window, run as a child process (`BlindRSS.exe --site-login ...`) with Edge WebView2; reads cookies (incl. HttpOnly/session) over the DevTools protocol and returns them DPAPI-encrypted.
  - `dialogs.py`: Add feed, settings, provider auth, feed discovery search, and Windows notification controls.

- `providers/`
  - `base.py`: `RSSProvider` interface.
  - `local.py`: Local RSS provider, parallel refresh (`ThreadPoolExecutor`), conditional GET, cache revalidation headers.
  - `miniflux.py`, `inoreader.py`, `theoldreader.py`, `bazqux.py`: Hosted provider implementations.
  - Favorites are supported across providers through `supports_favorites` / `set_favorite` / `toggle_favorite`.
  - Inoreader note: `stream/contents` expects URL-encoded `streamId` in path segment, not `s=` query parameter.

## Data Model (`rss.db`)
- `feeds`: `id`, `url`, `title`, `category`, `icon_url`, `etag`, `last_modified`.
- `articles`: `id`, `feed_id`, `title`, `url`, `content`, `date`, `author`, `is_read`, `is_favorite`, `media_url`, `media_type`.
  - Indexed for `feed_id`, `is_read`, `date`, plus composite indexes for common list/count paths.
- `chapters`: `id`, `article_id`, `start`, `title`, `href`.
- `categories`: `id`, `title`.
- `playback_state`: `id`, `position_ms`, `duration_ms`, `updated_at`, `completed`, `seek_supported`, `title`.

## Key Workflows

### 1. Feed Refresh
- Local provider refreshes feeds in parallel; each worker uses its own DB connection.
- Conditional refresh uses ETag/Last-Modified.
- Revalidation headers (`Cache-Control: no-cache`, `Pragma: no-cache`) are sent to avoid stale CDN-cached feed responses.
- Date normalization is strict; title/URL-derived dates can override feed metadata when inconsistent.
- Retention cleanup runs in refresh execution flow to avoid read-state resurrection bugs.
- Provider HTTP requests must use finite timeouts (`feed_timeout_seconds`).

### 2. UI & Threading
- Startup refresh is backgrounded; tree/list updates are marshaled to main thread via `wx.CallAfter`.
- Main window supports tray minimize/close-to-tray behavior with tray controls.
- Remember-last-feed can restore the last selected feed/folder/special view on startup.

### 3. Media Playback & Caching
- Player opens immediately; media/chapter loads continue asynchronously.
- Optional local range cache proxy can reduce seek latency and improve scrubbing reliability.
- Partial downloaded media chunks are retained for faster rewind/reseek.
- Skip-silence pipeline can analyze media and skip detected silent spans.
- Casting path proxies media for external devices and remuxes when required.

### 4. Full Text & Discovery
- Full-text extraction runs when feed content is missing/partial.
- `render_full_article(..., with_html=True)` returns a `RenderedText` whose `.html` holds the structured body (trafilatura HTML filtered to the cleaned text); the plain text stays the source for read aloud, translation and caching.
- Discovery dialog aggregates multiple providers in parallel (Apple Podcasts, gPodder, Feedly, NewsBlur, Reddit, Fediverse, Feedsearch, local discovery).
- URL-based media/feed support includes YouTube, Rumble, and Odysee handling.

### 5. Updates (Windows packaged app)
- There is no built-in updater. Users install and update with the Inno Setup installer (`installer.iss`).
- The installer is per-user (`%LOCALAPPDATA%\Programs\BlindRSS`), replaces `_internal\` and keeps user data (`config.json`, `rss.db*`, `podcasts\`, `accounts\`).
- Uninstall asks whether to delete user data (default No). Install into a folder with data left by an earlier uninstall asks to reuse it or move it to a backup folder.
- Never change the installer `AppId`.

### 6. Site Logins
- Never log, print or send cookie values anywhere except to the account's own domains.
- New HTTP code should use `core.utils.safe_requests_get` so site-login cookies apply; yt-dlp calls should pass `site_accounts.ytdlp_cookie_file(url)` as `cookiefile`.
- `accounts/` is user data: the installer must never ship it and never delete it on update; only the uninstaller removes it, together with the other user data, after the user confirms.

### 7. Translations
- Wrap every user-visible string in `_()` from `core.i18n` (labels, menus, messages, accessible names via `SetName`).
- Use named placeholders: `_("Could not remove feed '{title}'.").format(title=t)`; never pass f-strings to `_()`.
- Do not translate values stored in config/DB (e.g. retention `"1 week"`, category `"Uncategorized"`); translate only their display.
- Add the Czech text to `core/locales/cs.py`; `tests/test_i18n.py` fails when a `_()` string has no Czech entry.
- Do not assign to `_` (e.g. `for _ in ...`) in modules that use `_()`.

## Build Quality
- When building, always fix any warnings, bugs, or errors you can before considering the build complete.

## Operational Mandates
1. User-Agent safety: always use `core.utils.safe_requests_get` / `core.utils.HEADERS` for network requests.
2. Date handling: use `core.utils.normalize_date`; trust title/URL-derived dates over feed metadata when mismatched.
3. Performance: use `get_chapters_batch` for lists; avoid per-item DB loops in UI thread.
4. Network safety: in `RangeCacheProxy`, never share `requests.Session` instances across threads.
5. Naming: app name is **BlindRSS**.
6. Timeouts: all provider HTTP requests must set finite timeouts.
7. Inoreader OAuth: HTTPS localhost redirect URIs may require pasted redirect URL flow; validate `state`.
8. Releases: use `.\build.bat release` only (details in `build.md`).
9. Tests: add/extend tests in `tests/` for behavior changes and regressions.
10. Translations: new UI strings go through `_()` and get a Czech entry in `core/locales/cs.py`.
