# BlindRSS

BlindRSS is a screen-reader-friendly desktop RSS and podcast app. It is built for fast feed reading and reliable audio playback.

This is a fork maintained by **Martin Baláž**: <https://github.com/balaz-martin/blindrss>.
BlindRSS was originally written by **serrebi**. The original repository no longer exists.
Current version: **1.7.0**. See [CHANGELOG.md](CHANGELOG.md) for what the fork changed.

## What BlindRSS Does

- Reads RSS/Atom feeds and plays podcast/video enclosures.
- Supports local feeds plus hosted providers: Miniflux, Inoreader, The Old Reader, and BazQux.
- Includes All/Unread/Read/Favorites views, plus mark read/unread and mark all read.
- Extracts full article text when feeds only provide summaries.
- Built-in catalog of Czech news feeds and podcasts (File > Czech Feed Catalog). A new installation starts with no feeds; on the first start BlindRSS offers to pick some from the catalog.
- Shows articles as an accessible web page (Microsoft Edge WebView2 / Chromium): navigate by headings, links and lists in your screen reader's browse mode. Can be switched back to plain text in Settings > General. See [docs/article-view.md](docs/article-view.md).
- Finds feeds from URLs and search providers (Apple Podcasts, gPodder, Feedly, NewsBlur, Reddit, Fediverse, Feedsearch, and local discovery).
- Supports YouTube, Rumble, and Odysee URL discovery/media handling through yt-dlp and local resolvers.
- Uses a local range-cache proxy for faster seeking and smoother VLC playback.
- Casts to Chromecast, DLNA/UPnP, and AirPlay.
- Supports tray controls, media keys, saved searches, and startup restore of your last selected feed/folder.
- Supports Windows notifications for new articles with per-feed exclusions and per-refresh limits.
- User interface in English and Czech (Settings > General > Language).
- Read aloud (F5): Windows voices, Microsoft Edge neural voices, Azure, Google Cloud, Gemini or OpenAI, with adjustable rate, pitch and volume.
- Site logins (Tools > Site Logins): log in to paywalled sites such as iDNES.cz; the cookies are used for their feeds, full articles and media.

## Install and Update

1. Download `BlindRSS-Setup-vX.Y.Z.exe` from [Releases](https://github.com/balaz-martin/blindrss/releases).
2. Run it. BlindRSS is installed for the current user (no administrator rights needed).
3. To update, download and run the newer installer. Your settings, database, and downloaded podcasts are kept.
4. Uninstalling asks whether to delete your data as well (feeds, settings, podcasts, site logins).

The app has no built-in updater; updates are delivered only through the installer.

## Site Logins

Tools > Site Logins manages accounts for websites that need a login (iDNES.cz, Lidovky.cz, Deník N, Respekt, Hospodářské noviny, Seznam Zprávy and any other site).

- **Log in**: opens the site's login page in a built-in browser window (Microsoft Edge WebView2). Log in as usual and press **Save login** (Ctrl+S).
- **Import from browser**: reads the cookies from Firefox, Edge, Chrome, Brave, Opera, Vivaldi or Chromium. Chrome and Edge must be closed, and newer Chrome versions encrypt cookies so they cannot be read; Firefox or the login window are more reliable.
- **Import cookie file**: a `cookies.txt` (Netscape format) or a JSON export from a cookie extension.

The cookies are sent automatically with feeds, full-text article downloads and media (yt-dlp) from the account's domains. They are stored in `accounts\accounts.json`, encrypted with Windows DPAPI for the current Windows user.

## Run From Python (Any OS)

1. Install Python 3.12+.
2. Install dependencies: `pip install -r requirements.txt`
3. Run: `python main.py`

## Languages

The UI language follows Windows by default and can be changed in Settings > General (restart required).
Translations live in `core/locales/` (one Python dict per language); see `core/i18n.py` for how to add a language.

## Documentation

- [CHANGELOG.md](CHANGELOG.md): changes in this fork
- [docs/translations.md](docs/translations.md): multi-language UI, adding a language
- [docs/site-logins.md](docs/site-logins.md): site logins, cookies, storage and security
- [docs/read-aloud.md](docs/read-aloud.md): read aloud, speech engines and voice settings
- [docs/article-view.md](docs/article-view.md): article web view, navigation, shortcuts and security
- [build.md](build.md): building and releasing

## How to build

See [`build.md`](build.md).

## Help

Press **F1** (Help > Help) to open the user guide in your browser (Czech or English, following the UI language). The guide lives in `data/help/`.

## License

BlindRSS is free software under the [GNU General Public License v3](LICENSE). The installer shows the license, and Help > License displays it in the app.

## Bugs and pull requests

Report bugs in [issues](https://github.com/balaz-martin/blindrss/issues). Pull requests are welcome.

---

## Česky

BlindRSS je RSS čtečka a přehrávač podcastů přizpůsobený pro čtečky obrazovky. Tento fork spravuje
Martin Baláž; původním autorem je serrebi (původní repozitář už neexistuje). Aktuální verze: **1.7.0**. Změny ve forku: [CHANGELOG.md](CHANGELOG.md).

- Nápověda: klávesa F1 (Nápověda > Nápověda) otevře uživatelskou příručku v prohlížeči.
- Licence: GNU General Public License v3 (soubor [LICENSE](LICENSE), Nápověda > Licence).
- Instalace a aktualizace: stáhněte a spusťte `BlindRSS-Setup-vX.Y.Z.exe` z [Releases](https://github.com/balaz-martin/blindrss/releases).
  Novější instalátor aplikaci aktualizuje a zachová nastavení, databázi i stažené podcasty.
  Při odinstalaci se BlindRSS zeptá, zda smazat i vaše data (kanály, nastavení, podcasty, přihlášení).
- Jazyk rozhraní se řídí jazykem Windows; změnit ho jde v Nastavení > Obecné > Jazyk (projeví se po restartu).
- Články se zobrazují jako přístupná webová stránka (Microsoft Edge WebView2 / Chromium): ve čtečce obrazovky se dá
  pohybovat po nadpisech (H), odkazech (K), seznamech (L) a odstavcích. Odkazy se otevírají ve výchozím prohlížeči.
  Prostý text lze vrátit v Nastavení > Obecné (projeví se po restartu). Podrobnosti: [docs/article-view.md](docs/article-view.md).
- Katalog českých kanálů (Soubor > Katalog českých kanálů): velký ověřený seznam českých zpravodajských webů,
  regionálních zpráv, institucí a podcastů (včetně Českého rozhlasu). Hledání funguje i bez diakritiky, kanály se
  zaškrtávají mezerníkem a přidají se najednou (Enter přidá kanál pod kurzorem). Kanály i jejich články se uloží do databáze.
  Po instalaci je seznam kanálů prázdný; při prvním spuštění BlindRSS katalog sám nabídne.
- Čtení nahlas: F5 čte vybraný článek (další stisk pozastaví/obnoví), Shift+F5 zastaví; obnovení kanálů je nyní Ctrl+R.
  Hlas, rychlost, výšku a hlasitost nastavíte v Nástroje > Nastavení hlasu (hlasy Windows včetně Jakuba, neurální hlasy
  Microsoft Edge zdarma, Azure, Google Cloud, Gemini, OpenAI). Podrobnosti: [docs/read-aloud.md](docs/read-aloud.md).
- Přihlášení na webech (Nástroje > Přihlášení na webech): přihlaste se např. na iDNES.cz ve vestavěném okně prohlížeče
  (tlačítko Uložit přihlášení nebo Ctrl+S), nebo cookies importujte z prohlížeče či souboru. BlindRSS pak cookies posílá
  s kanály, celými články i médii z daného webu. Ukládají se zašifrovaně (Windows DPAPI) do `accounts\accounts.json`. Podrobnosti: [docs/site-logins.md](docs/site-logins.md).
