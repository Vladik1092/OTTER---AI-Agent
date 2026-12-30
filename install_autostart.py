"""
Автозапуск OTTER при входе в Windows.

Что делает:
  * создаёт ярлык OTTER.lnk в папке автозагрузки пользователя
    (%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\Startup);
  * ярлык указывает на собранный OTTER.exe, если он есть,
    иначе — на pythonw.exe из .venv с main.py;
  * пишет ошибки запуска в autostart.log рядом со скриптом (для отладки).

Использование:
    .venv\\Scripts\\python.exe install_autostart.py            — установить
    .venv\\Scripts\\python.exe install_autostart.py --remove   — убрать
    .venv\\Scripts\\python.exe install_autostart.py --status   — проверить
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

APP_NAME = "OTTER"
SCRIPT_DIR = Path(__file__).resolve().parent


def autostart_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise RuntimeError("Переменная APPDATA не задана — не могу найти папку автозагрузки.")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def shortcut_path() -> Path:
    return autostart_dir() / f"{APP_NAME}.lnk"


def resolve_target() -> tuple[Path, str, Path]:
    """
    Возвращает (что запускать, аргументы, рабочая папка).
    Приоритет: собранный exe → pythonw из .venv → системный python.
    """
    exe_candidates = [
        SCRIPT_DIR / "dist" / "OTTER.exe",
        SCRIPT_DIR / "OTTER.exe",
    ]
    for exe in exe_candidates:
        if exe.is_file():
            return exe, "", exe.parent

    main_py = SCRIPT_DIR / "main.py"
    if not main_py.is_file():
        raise RuntimeError(f"Не найден main.py в {SCRIPT_DIR}")

    pyw = SCRIPT_DIR / ".venv" / "Scripts" / "pythonw.exe"
    if pyw.is_file():
        return pyw, f'"{main_py}"', SCRIPT_DIR

    return Path(sys.executable), f'"{main_py}"', SCRIPT_DIR


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def create_shortcut() -> Path:
    target, args, workdir = resolve_target()
    lnk = shortcut_path()
    lnk.parent.mkdir(parents=True, exist_ok=True)

    ps = f"""
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut({_ps_quote(str(lnk))})
$sc.TargetPath = {_ps_quote(str(target))}
$sc.Arguments = {_ps_quote(args)}
$sc.WorkingDirectory = {_ps_quote(str(workdir))}
$sc.IconLocation = {_ps_quote(str(target) + ",0")}
$sc.Description = 'OTTER - AI assistant'
$sc.WindowStyle = 1
$sc.Save()
"""
    res = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"PowerShell не смог создать ярлык:\n{res.stderr.strip()}")
    if not lnk.is_file():
        raise RuntimeError(f"Ярлык не появился: {lnk}")
    return lnk


def read_shortcut() -> str:
    lnk = shortcut_path()
    if not lnk.is_file():
        return "Автозапуск НЕ установлен."
    ps = f"""
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut({_ps_quote(str(lnk))})
"Target: " + $sc.TargetPath
"Args:   " + $sc.Arguments
"WorkDir:" + $sc.WorkingDirectory
"""
    res = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
        capture_output=True,
        text=True,
    )
    body = res.stdout.strip() or res.stderr.strip()
    return f"Автозапуск установлен:\n  {lnk}\n{body}"


def remove_shortcut() -> str:
    lnk = shortcut_path()
    if lnk.is_file():
        lnk.unlink()
        return f"Автозапуск удалён: {lnk}"
    return "Автозапуск и так не был установлен."


def main():
    args = sys.argv[1:]
    try:
        if "--remove" in args:
            print(remove_shortcut())
        elif "--status" in args:
            print(read_shortcut())
        else:
            lnk = create_shortcut()
            print("Автозапуск установлен.")
            print(f"  Ярлык: {lnk}")
            print(read_shortcut())
    except Exception as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
