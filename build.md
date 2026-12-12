# BlindRSS Build and Release (Windows)

This is the only approved workflow for packaging and publishing BlindRSS.

## Commands

- Iterative local build: `.\build.bat build`
- Official release: `.\build.bat release`
- No-change preview: `.\build.bat dry-run`

## Mandatory Release Rule

Always publish with `.\build.bat release`.

Do not publish manually from GitHub UI/CLI without running this script first. The script is required because it:

- Builds the installer (`BlindRSS-Setup-vX.Y.Z.exe`), which is how users install and update BlindRSS.
- Signs `BlindRSS.exe` and the installer when `signtool.exe` is available.
- Bumps `core/version.py`, tags Git, pushes, and creates the GitHub release.

BlindRSS has no built-in updater. Users update by running a newer installer.

## Prerequisites

- Windows with Python 3.12+ (`python` or `py` on PATH).
- VLC 64-bit installed (expected at `C:\Program Files\VideoLAN\VLC`).
- Inno Setup 6 (`ISCC.exe`): `winget install JRSoftware.InnoSetup`. Required for `release`; `build` skips the installer with a warning when it is missing. Set `ISCC_PATH` to use a custom location.
- GitHub CLI (`gh`) authenticated for `release` mode.
- Windows SDK `signtool.exe` for signed builds/releases.
- Network access (the script installs deps and can download `yt-dlp.exe` and `deno.exe`).

## What Each Mode Does

### `build`

- Sets up/uses `.venv`.
- Installs dependencies.
- Runs PyInstaller using `main.spec`.
- Preserves `dist\BlindRSS` user data (`rss.db`, `rss.db-wal`, `rss.db-shm`, `podcasts\`) between iterative builds.
- Signs when possible (or skip with `SKIP_SIGN=1`).
- Produces:
  - `dist\BlindRSS\`
  - `dist\BlindRSS-vX.Y.Z.zip` (portable build)
  - `dist\BlindRSS-Setup-vX.Y.Z.exe` (when Inno Setup is installed)
  - `BlindRSS.zip` in repo root

### `release`

- Computes next version and bumps `core/version.py`.
- Performs a clean build (wipes `build\` and `dist\`).
- Signs the executable and the installer.
- Produces:
  - `dist\BlindRSS-Setup-vX.Y.Z.exe`
  - `dist\BlindRSS-vX.Y.Z.zip`
  - `dist\release-notes-vX.Y.Z.md`
- Commits version bump, tags, pushes, and creates the GitHub release (installer + ZIP).

### `dry-run`

- Shows next version and planned release steps.
- Does not modify files or Git state.

## Installer

`installer.iss` (Inno Setup 6) defines the installer:

- Per-user install to `%LOCALAPPDATA%\Programs\BlindRSS` (no admin rights; the app stores `config.json` and `rss.db` next to the exe).
- Running a newer installer updates in place: the old `_internal\` runtime is replaced, user data (`config.json`, `rss.db*`, `podcasts\`, `accounts\`) is never touched.
- Uninstalling asks whether to delete the user data too (default *No*; a silent uninstall always keeps it).
- Installing into a folder that holds data from an earlier, already uninstalled installation asks whether to use that data; *No* moves it to `%LOCALAPPDATA%\BlindRSS-data-<date-time>` and starts with an empty database.
- Asks to close a running BlindRSS first (`AppMutex` matches the app's single-instance lock).
- Czech and English setup languages.
- Never change `AppId` in `installer.iss`, or existing installations will not be updated.

## Optional Environment Variables

- `SIGNTOOL_PATH`: override default signtool path.
- `ISCC_PATH`: override the Inno Setup compiler path.
- `SKIP_SIGN=1`: skip signing (`build` and `release`). Use it for `release` only when no code-signing certificate is available; Windows SmartScreen may warn about unsigned installers. Without it, a missing signtool or certificate only prints a warning in `build` mode, while `release` stops.

## Typical Usage

```powershell
.\build.bat build
```

See `README.md` for end-user usage and feature overview.
