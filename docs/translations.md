# Translations (multi-language UI)

BlindRSS ships with English and Czech. The system is deliberately simple: no gettext tool chain,
no `.po`/`.mo` files, just Python dictionaries.

## For users

**Settings > General > Language**

| Option | Meaning |
| --- | --- |
| Follow Windows | Uses the Windows display language if it is supported, otherwise English. Slovak uses Czech. |
| English | Always English. |
| Čeština | Always Czech. |

Restart BlindRSS after changing the language. The setting is stored in `config.json` as
`"language": "auto" | "en" | "cs"`.

## How it works

- `core/i18n.py` provides `_()` (alias of `gettext`). The English source string is the lookup key.
- Each language is `core/locales/<code>.py` with `TRANSLATIONS = {"English text": "Translated text"}`.
- A missing entry falls back to English, so a partly translated language still works.
- The language is resolved lazily on the first `_()` call from `config.json`. The environment
  variable `BLINDRSS_LANG` overrides it (tests force `en`).
- `install_wx_translations()` loads wxWidgets' own catalog (stock buttons such as OK/Cancel,
  standard dialogs) through `wx.Translations` *without* `wx.Locale`, so the C locale and date
  parsing stay unchanged. The PyInstaller build bundles `wx/locale/cs`.

## Writing translatable code

```python
from core.i18n import _

wx.MessageBox(_("Could not update feed."), _("Error"))
label = _("Refreshing {name}...").format(name=feed.title)
menu.Append(wx.ID_ANY, _("&Refresh Feeds\tF5"))
```

Rules:

- Wrap every user-visible string: labels, menu items, messages, tooltips, and screen-reader
  names set with `SetName()`.
- Use **named placeholders** and call `.format()` on the *result* of `_()`.
  Never pass an f-string to `_()`, it would never match a catalog key.
- Keep the `\t` shortcut suffix of menu items identical in the translation.
- Menu access keys (`&`) must stay unique inside each menu/dialog in every language.
- **Never translate stored values.** Config and database values stay English
  (retention `"1 week"`, category `"Uncategorized"`, feed-search source labels); translate only
  when displaying them.
- Do not assign to `_` (e.g. `for _ in range(3)`) in a module that uses `_()`; use `_i`/`_key`.

## Checks

`tests/test_i18n.py` scans (AST) every module that imports `_` from `core.i18n` and fails when:

- a `_()` string has no Czech entry,
- placeholders (`{name}`) differ between English and Czech,
- a menu shortcut suffix (`\tCtrl+N`) differs.

Strings passed to `_()` through a variable are listed in `DYNAMIC_MSGIDS` in the test.

## Adding a language

1. Copy `core/locales/cs.py` to `core/locales/<code>.py` and translate the values.
2. Add the code and native name to `LANGUAGES` in `core/i18n.py` and import the module in
   `_load_catalog()` (explicit import so PyInstaller bundles it).
3. Add `hiddenimports.append('core.locales.<code>')` and the `wx/locale/<code>` data folder to `main.spec`.
4. Extend `tests/test_i18n.py` to check the new catalog.
