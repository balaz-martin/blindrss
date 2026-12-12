# Article view (web page)

Since version 1.7.0 BlindRSS shows the selected article as a real web page rendered by
Microsoft Edge WebView2 (Chromium) instead of a plain text field. Screen readers (NVDA, JAWS,
Narrator) use their browse mode there, so an article reads like any web page.

## Navigating

| Key (screen reader browse mode) | Moves to |
| --- | --- |
| **H** / **Shift+H** | next / previous heading |
| **1**–**6** | heading of that level |
| **K** | link |
| **L** / **I** | list / list item |
| **T** | table |
| **Q** | quote |
| **Tab** / **Shift+Tab** | leave the page to the next / previous control |

The page starts with the article title as heading level 1, followed by the date, author and a
link to the original article. Podcast chapters are added as a list at the end; adding them does
not move your reading position.

Links open in your default browser; the pane always keeps showing the article.

## Application shortcuts inside the page

WebView2 keeps keystrokes inside the page, so BlindRSS forwards its own shortcuts from the page
to the main window: all menu accelerators (for example F5 / Shift+F5 read aloud, Ctrl+R refresh,
Ctrl+N, Ctrl+D, Ctrl+Shift+F), **Alt** or **F10** for the menu bar, and **Alt+letter** for a menu.
Browser shortcuts (Ctrl+P, Ctrl+F, F12 and others) and developer tools are turned off.

## What is shown

- **Full articles** keep their structure: headings, links, lists and tables extracted by
  trafilatura, filtered to the same blocks as the cleaned text, so site navigation and other
  boilerplate stay out.
- **Feed summaries** show the feed's own HTML after sanitizing: scripts, styles, frames, forms,
  event handlers and remote images are removed; images are replaced by their alternative text.
  Only `http`, `https`, `mailto`, `ftp` and `tel` links are kept, made absolute.
- A Content-Security-Policy (`default-src 'none'`) blocks anything else the page might try to load.
- Read aloud, translation and the full-text cache still use the plain text of the article.

## Setting and fallback

**Settings > General > Show articles as a web page with headings and links** (on by default,
applied after restart). When it is off, or when the Microsoft Edge WebView2 Runtime is not
installed, the plain multi-line text field is used as before. The runtime is part of Windows 11
and current Windows 10; otherwise install the *Evergreen WebView2 Runtime* from Microsoft.

## Data

WebView2 keeps its cache in the `webview` folder next to `BlindRSS.exe`. It is not user data:
it is recreated on demand, the installer never ships it and uninstalling removes it.
The Site Logins window uses its own separate WebView2 profile, so site cookies never reach the
article view.

## Code

- `gui/article_view.py`: the `ArticleView` widget (WebView2 page with a `wx.TextCtrl`-like API,
  shortcut forwarding script, link handling, caret position for read aloud) and the plain-text fallback.
- `core/article_html.py`: GUI-free HTML helpers: `sanitize_html`, `text_to_html`,
  `filter_html_to_text`, `build_document` (page with CSP), `RenderedText` (text carrying `.html`).
- `core/article_extractor.py`: `render_full_article(..., with_html=True)` returns a `RenderedText`.
- Tests: `tests/test_article_html.py`.
