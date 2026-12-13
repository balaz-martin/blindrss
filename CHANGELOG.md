# Changelog

## 1.7.1 (2026-12-13)

- Read aloud (F5) with Microsoft Edge voices no longer stops after the first few words. When the
  next part of the text was not synthesized yet, the reader skipped all remaining parts; it now
  waits for them. Edge text parts are shorter, so the next one is ready in time.
- View > Show Categories in Feed Tree: turn it off to see only an alphabetical list of feeds
  without category folders.

## 1.7.0 (2026-12-12)

First release of the fork distributed as an installer (`BlindRSS-Setup-v1.7.0.exe`).
It contains all fork changes listed below, most notably:

- Articles shown as an accessible web page (Microsoft Edge WebView2): headings, links, lists
  and tables in screen reader browse mode. See [docs/article-view.md](docs/article-view.md).
- Built-in catalog of Czech feeds and podcasts (File > Czech Feed Catalog), rebuilt and verified
  for this release.
- Czech user interface, read aloud (F5), site logins for paywalled websites.
- Per-user Inno Setup installer instead of the built-in updater.

- User guide in Czech and English: **F1** or Help > Help opens `data/help/<lang>.html` in the browser
  (getting started, main window, feeds, reading, player, read aloud, site logins, settings,
  keyboard shortcuts, data and troubleshooting).
- Licensed under the GNU General Public License v3: `LICENSE` in the repository, `LICENSE.txt` next to
  `BlindRSS.exe`, a license page in the installer, Help > License and a note in the About dialog.

Version numbering now follows `MAJOR.MINOR.PATCH` (previous fork version: 1.6027).

## Fork by Martin Baláž

BlindRSS was originally written by **serrebi**; the original repository no longer exists.
This fork is maintained by **Martin Baláž** at <https://github.com/balaz-martin/blindrss>.
The changes below are the fork's work on top of the original code base (version 1.63.26).
The fork's first own version is **1.6027**.

### Multi-language user interface (English, Czech)

- New translation layer `core/i18n.py`: every user-visible string goes through `_()`.
  English source strings double as lookup keys; each language is a plain Python dict in
  `core/locales/<code>.py`.
- Complete Czech translation (`core/locales/cs.py`, ~610 strings): menus, dialogs, player,
  tray menu, messages and screen-reader names of controls. Menu access keys were chosen so they
  stay unique in Czech.
- wxWidgets' own strings (OK/Cancel buttons, standard dialogs) are translated too, without
  switching the process locale, so date parsing is unaffected.
- New setting **Settings > General > Language**: *Follow Windows* (default), *English*, *Čeština*.
  Slovak Windows falls back to Czech. A restart applies the change.
- Values stored in `config.json` and `rss.db` stay in English (e.g. retention "1 week", category
  "Uncategorized"); only their display is translated, so switching language never breaks data.
- `tests/test_i18n.py` fails when any `_()` string lacks a Czech entry or when placeholders differ.

Details: [docs/translations.md](docs/translations.md).

### Read aloud (text-to-speech)

- **F5** reads the selected article aloud (again = pause/resume), **Shift+F5** stops.
  Feed refresh moved from F5 to **Ctrl+R** (Ctrl+R already refreshed feeds).
- Reads from the cursor when the article text is focused; skips the header lines and web addresses.
- **Tools > Speech Settings**: engine, voice, rate (-50..+200 %), pitch, volume, *Test voice*.
- Engines: Windows voices (SAPI 5 + OneCore, offline, incl. Czech *Microsoft Jakub*),
  Microsoft Edge neural voices (free, online), Microsoft Azure Speech, Google Cloud Text-to-Speech,
  Google Gemini TTS (with style instructions) and OpenAI speech.
- Long articles are synthesized in chunks ahead of playback, so speech starts within seconds.
- API keys are stored DPAPI-encrypted; Gemini/OpenAI reuse the Translate keys when empty.
- Fix (1.7.0): the Rate, Pitch and Volume sliders in Speech Settings are announced by screen
  readers with their name and real value ("Rate, +20 %", "normal (0 %)") instead of the min/max
  label and a percentage of the slider range.

Details: [docs/read-aloud.md](docs/read-aloud.md).

### Site logins for paywalled websites (cookies)

- New **Tools > Site Logins** manager for accounts on websites that need a login
  (iDNES.cz, Lidovky.cz, Deník N, Respekt, Hospodářské noviny, Seznam Zprávy, Aktuálně.cz,
  Echo24 presets, or any other site).
- Three ways to get a login:
  - **Log in** in a built-in browser window (Microsoft Edge WebView2), saved with *Save login* / Ctrl+S.
    It captures HttpOnly and session cookies that browsers never write to disk.
  - **Import from browser**: Firefox, Edge, Chrome, Brave, Opera, Vivaldi, Chromium.
  - **Import cookie file**: Netscape `cookies.txt` or a JSON export from a cookie extension.
- Cookies are sent automatically, and only to the account's domains, for feed downloads,
  full-text article extraction, the media range-cache proxy and yt-dlp.
- Cookies the site rotates or renews are written back, so logins stay valid longer.
- Stored encrypted with Windows DPAPI in `accounts\accounts.json` (readable only by the same Windows user).

Details: [docs/site-logins.md](docs/site-logins.md).

### Accessible web view of articles (Chromium)

- The article pane is now a real web page rendered by Microsoft Edge WebView2 (Chromium) instead
  of a plain text field. Screen readers (NVDA, JAWS, Narrator) use their browse mode there:
  headings (H, 1-6), links (K), lists (L), paragraphs, tables and quotes.
- Full articles keep their structure: trafilatura extracts headings, links, lists and tables
  as HTML, filtered to the same blocks as the cleaned text (site boilerplate stays out).
  Feed summaries show the feed's own HTML, sanitized (no scripts, styles, frames, forms or
  remote images; Content-Security-Policy blocks everything else).
- The page starts with the article title as heading level 1, then date/author and a link to
  the original article. Podcast chapters are added as a list without moving the reading position.
- Links open in the default browser; the pane always shows the article.
- Application shortcuts keep working inside the page (F5/Shift+F5, Ctrl+R, Ctrl+N, Ctrl+D,
  Ctrl+Shift+F, Alt and Alt+letter or F10 for the menu bar); Tab/Shift+Tab leave the page.
- Read aloud, translation and full-text caching still work with the plain text.
- Fix: web pages served without a charset in `Content-Type` were decoded as ISO-8859-1, which
  garbled UTF-8 text in full articles ("Whatâs" instead of "What’s"). The page's `<meta charset>`
  or UTF-8 is used now.
- New setting **Settings > General > Show articles as a web page with headings and links**
  (on by default, applied after restart). Without the WebView2 Runtime the plain text field is used.
- Code: `gui/article_view.py` (widget), `core/article_html.py` (sanitizing, text to HTML, page),
  `render_full_article(..., with_html=True)` in `core/article_extractor.py`; tests in
  `tests/test_article_html.py`. Details: [docs/article-view.md](docs/article-view.md).

### Built-in catalog of Czech feeds and podcasts

- New **File > Czech Feed Catalog**: a large catalog of Czech news feeds and podcasts
  (national and regional news, economy, tech, science, culture, sport, institutions,
  Czech Radio podcasts and Czech podcasts from all Apple Podcasts genres).
  Search (diacritics optional), filter by category and type, check feeds with Space and add
  them all at once; they are imported like an OPML file, optionally into the catalog categories.
  Feeds you already follow are marked.
- The catalog is also a source in **Find a Podcast or RSS Feed** (works offline).
- 1.7.0: a fresh installation starts with an empty database on purpose. On the first start with no
  feeds BlindRSS offers the catalog once. In the catalog, Enter adds the feed under the cursor;
  adding more than 50 feeds at once asks first (many feeds slow down refreshing). Added feeds are
  saved in `rss.db` and their articles are downloaded right away.
- Every catalog entry was downloaded and parsed as a valid, active Czech feed when the catalog
  was built. Rebuild it with `tools/build_czech_catalog.py` (writes `data/czech_feeds.json`).
- Code: `core/feed_catalog.py`, `gui/feed_catalog_dialog.py`; tests in `tests/test_feed_catalog.py`.

### Installer instead of the built-in updater

- Removed the built-in updater (`core/updater.py`, `core/update_config.py`, `update_helper.bat`,
  *Help > Check for Updates*, the auto-check setting and the release manifest). The obsolete
  `auto_check_updates` config key is removed automatically.
- New Inno Setup installer (`installer.iss`), built by `build.bat`:
  - per-user install to `%LOCALAPPDATA%\Programs\BlindRSS`, no administrator rights;
  - running a newer installer updates in place and keeps `config.json`, `rss.db`, `podcasts\` and `accounts\`;
  - asks to close a running BlindRSS; Czech and English setup wizard;
  - uninstalling asks whether to delete the user data too; installing over data left by an earlier
    uninstall asks whether to reuse it or start fresh (the old data is moved to a backup folder);
  - Start Menu shortcut, clean uninstall of the startup entry and notification registration.
- `build.bat release` publishes `BlindRSS-Setup-vX.Y.Z.exe` and the portable ZIP.

### Project and credits

- About dialog shows the fork maintainer, a link to the fork repository and credits the original
  author (serrebi) without a link, because the original repository no longer exists.
- README, `build.md` and `agents.md` updated for the fork, the installer, translations and site logins.
