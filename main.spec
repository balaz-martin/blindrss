# -*- mode: python ; coding: utf-8 -*-

import os
import sys
import importlib.util
from PyInstaller.utils.hooks import collect_all

# VLC path - adjust this if VLC is installed elsewhere
vlc_path = r'C:\Program Files\VideoLAN\VLC'
bin_path = os.path.join(os.getcwd(), 'bin')

# Exhaustive collection of dependencies as mentioned in agents.md
packages_to_collect = [
    'pyatv', 'pychromecast', 'async_upnp_client', 'trafilatura', 
    'yt_dlp', 'aiohttp', 'zeroconf', 'pydantic', 'lxml', 
    'readability', 'sgmllib', 'six', 'soupsieve', 'xmltodict', 
    'defusedxml', 'didl_lite', 'ifaddr', 'langcodes', 'language_data',
    'certifi', 'edge_tts', 'comtypes'
]

datas = []
binaries = [
    (os.path.join(vlc_path, 'libvlc.dll'), '.'),
    (os.path.join(vlc_path, 'libvlccore.dll'), '.'),
    (os.path.join(bin_path, 'yt-dlp.exe'), 'bin'),
    (os.path.join(bin_path, 'deno.exe'), 'bin'),
]
hiddenimports = [
    'vlc',
    'trafilatura',
]

try:
    import webrtcvad  # noqa: F401
    hiddenimports.append('webrtcvad')
except Exception:
    pass

for pkg in packages_to_collect:
    try:
        spec = importlib.util.find_spec(pkg)
    except Exception:
        spec = None
    if spec is None:
        # Module not installed in this environment; skip it.
        continue
    is_pkg = bool(spec.submodule_search_locations)

    if not is_pkg:
        hiddenimports.append(pkg)
        continue

    try:
        d, b, h = collect_all(pkg)
    except Exception:
        hiddenimports.append(pkg)
        continue
    datas.extend(d)
    binaries.extend(b)
    hiddenimports.extend(h)

# UI translation catalogs (core/locales) are imported lazily; list them explicitly.
hiddenimports.append('core.locales.cs')

# Site Logins: the login window embeds Edge WebView2 (wx.html2). WebView2Loader.dll is
# loaded at runtime by wx, so PyInstaller does not see it; bundle it next to the wx DLLs.
hiddenimports += ['wx.html2', 'gui.site_login', 'gui.site_accounts_dialog', 'core.site_accounts']
# Read aloud (F5): imported lazily from gui/mainframe.py
hiddenimports += ['core.tts', 'gui.speech_reader']
try:
    import wx as _wx_mod
    _wv2_loader = os.path.join(os.path.dirname(_wx_mod.__file__), 'WebView2Loader.dll')
    if os.path.isfile(_wv2_loader):
        binaries.append((_wv2_loader, 'wx'))
        binaries.append((_wv2_loader, '.'))
except Exception:
    pass

# wxWidgets' own Czech strings (stock buttons, standard dialogs); see core/i18n.py.
try:
    import wx as _wx
    _wx_cs = os.path.join(os.path.dirname(_wx.__file__), 'locale', 'cs')
    if os.path.isdir(_wx_cs):
        datas.append((_wx_cs, os.path.join('wx', 'locale', 'cs')))
except Exception:
    pass

# Add VLC plugins
datas.append((os.path.join(vlc_path, 'plugins'), 'plugins'))

# Add sounds
datas.append(('sounds', 'sounds'))
# Built-in catalog of Czech feeds (core/feed_catalog.py)
datas.append(('data', 'data'))

# Add VLC assets (locales, Lua scripts, HRTF data)
for asset_dir in ('lua', 'locale', 'hrtfs'):
    asset_path = os.path.join(vlc_path, asset_dir)
    if os.path.isdir(asset_path):
        datas.append((asset_path, asset_dir))

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[os.path.join(os.getcwd(), 'hooks')],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='BlindRSS',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False, # Use debug mode to show a console when needed
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='BlindRSS',
)
