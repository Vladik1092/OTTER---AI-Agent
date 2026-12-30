# -*- mode: python ; coding: utf-8 -*-
r"""
PyInstaller spec для OTTER (--onedir).

Структура результата:
    dist/OTTER/
        OTTER.exe
        _internal/        <- библиотеки,Python-модули, DLL
        .env              <- копируется вручную/скриптом после сборки
        ARCHITECTURE.md   <- копируется вручную/скриптом после сборки
        .otter_state.md   <- рантайм, копируется при первом запуске
        xray/             <- копируется скриптом после сборки
        vpn_on.ps1 / vpn_off.ps1 <- копируется скриптом после сборки

Почему именно так:
  * .env и ARCHITECTURE.md НЕ кладём внутрь бандла: config.py и chat.py ищут их
    в папке exe (sys.executable.parent), а не в _internal. Если положить в бандл,
    при первом запуске придётся распаковывать, и пользователь не сможет править
    .env без пересборки.
  * .otter_state.md / .otter.log / .otter_backups — рантайм-данные, их пишет
    сам OTTER в BASE_DIR (= папка exe). Предустановленный state перезатёр бы
    рабочий, поэтому не бандлим.
  * xray/ — отдельная папка с бинарником, скрипт vpn_on.ps1 запускает его по
    $PSScriptRoot\xray\xray.exe. Внутри _internal путь сломается, поэтому
    xray остаётся рядом с exe.
"""

from PyInstaller.utils.hooks import collect_all

# ---- тяжёлые пакеты, которые PyInstaller не видит целиком ----
# faster_whisper / ctranslate2 тянут нативные .pyd и модели
# (проверено: без collect_all exe падал на первом transcribe с ImportError).
datas = []
binaries = []
hiddenimports = []

for pkg in ("faster_whisper", "ctranslate2", "playwright", "sounddevice", "soundfile"):
    try:
        d, b, h = collect_all(pkg)
    except Exception:
        # Если пакета нет в текущем окружении — не валим сборку, просто пропускаем.
        continue
    datas += d
    binaries += b
    hiddenimports += h

# Playwright-браузеры лежат в %LOCALAPPDATA%\ms-playwright и в бандл не входят —
# exe найдёт их через переменную окружения PLAYWRIGHT_BROWSERS_PATH (ставится
# в web.py) или через стандартный путь. Ничего дополнительного не тянем.

# Точка входа
a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # tkinter, PIL, requests, numpy, cv2, easyocr и прочее PyInstaller видит сам.
    # Если появится «ModuleNotFoundError» в рантайме — добавлять сюда.
    excludes=[
        "matplotlib",   # не используется, а весит до 40 МБ
        "scipy",        # не используется
        "torch",        # не используется (whisper идёт через ctranslate2)
        "torchvision",
        "pytest",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,   # --onedir
    name="OTTER",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,               # upx ломает ctranslate2/pyav — не трогаем
    console=False,           # GUI-приложение, без консольного окна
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
    upx=False,
    upx_exclude=[],
    name="OTTER",
)
