"""
Память и телеметрия OTTER.

Три вещи, которые переживают сброс контекста:
  1) .otter_state.md   — что сделано / что в работе / что осталось / договорённости.
  2) .otter.log        — журнал вызовов инструментов (что дёргал, чем кончилось).
  3) .otter_backups/   — копии файлов перед write_file / edit_file.

Модуль намеренно без внешних зависимостей и без падений: любая ошибка глотается,
потому что память не должна ломать работу.
"""

import json
import re
import shutil
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

try:
    from config import BASE_DIR
except Exception:  # config может ругаться отсутствием KEY
    BASE_DIR = Path(__file__).resolve().parent

STATE_FILE = Path(BASE_DIR) / ".otter_state.md"
LOG_FILE = Path(BASE_DIR) / ".otter.log"
BACKUP_DIR = Path(BASE_DIR) / ".otter_backups"
LOG_MAX_BYTES = 512 * 1024   # 512 КБ — потом лог ротируется

DEFAULT_STATE = """# Состояние сессии OTTER

## Сделано
- (пусто)

## В работе
- (пусто)

## Осталось
- (пусто)

## Договорённости с пользователем
- (пусто)
"""


# ---------------------------------------------------------------- state file

def state_exists() -> bool:
    try:
        return STATE_FILE.exists()
    except Exception:
        return False


def is_fresh(max_age_minutes: int = 10) -> bool:
    """True, если state-файл менялся недавно (моложе max_age_minutes)."""
    try:
        if not STATE_FILE.exists():
            return False
        age = (datetime.now() - datetime.fromtimestamp(STATE_FILE.stat().st_mtime)).total_seconds()
        return age <= max_age_minutes * 60
    except Exception:
        return False


def read_state() -> str:
    """Возвращает текст state-файла (или пустую строку)."""
    try:
        if STATE_FILE.exists():
            return STATE_FILE.read_text(encoding="utf-8", errors="replace")
    except Exception:
        pass
    return ""


def write_state(content: str) -> str:
    """Полностью перезаписывает state-файл."""
    try:
        STATE_FILE.write_text(content or DEFAULT_STATE, encoding="utf-8")
        return f"Успешно: состояние сохранено в '{STATE_FILE}'."
    except Exception as e:
        return f"Ошибка записи состояния: {e}"


def update_state(section: str, items: str, mode: str = "replace") -> str:
    """
    Правит один из разделов state-файла.

    section: "сделано" | "в работе" | "осталось" | "договорённости"
    items:   строки (через \n). Ведущие "- " добавляются автоматически.
    mode:    "replace" — заменить содержимое раздела,
             "append"  — добавить в конец раздела.
    """
    try:
        text = read_state() or DEFAULT_STATE
        sections = _parse_state(text)
        key = _normalize_section(section)
        if key is None:
            return (f"Ошибка: неизвестный раздел '{section}'. "
                    f"Допустимо: сделано, в работе, осталось, договорённости.")

        new_lines = [
            (line.strip() if line.strip().startswith("-") else f"- {line.strip()}")
            for line in str(items).splitlines()
            if line.strip()
        ]
        if mode == "append":
            current = [l for l in sections[key] if l.strip() and l.strip() != "- (пусто)"]
            sections[key] = current + new_lines
        else:
            sections[key] = new_lines or ["- (пусто)"]

        write_state(_render_state(sections))
        return f"Успешно: раздел «{key}» обновлён ({mode}), строк: {len(sections[key])}."
    except Exception as e:
        return f"Ошибка обновления состояния: {e}"


_STATE_TITLES = {
    "сделано": "## Сделано",
    "в работе": "## В работе",
    "осталось": "## Осталось",
    "договорённости": "## Договорённости с пользователем",
}


def _normalize_section(section: str):
    s = (section or "").strip().lower().replace("ё", "е")
    aliases = {
        "сделано": "сделано", "done": "сделано", "готово": "сделано",
        "в работе": "в работе", "work": "в работе", "сейчас": "в работе", "in progress": "в работе",
        "осталось": "осталось", "todo": "осталось", "остаток": "осталось", "план": "осталось",
        "договоренности": "договорённости", "договоренности с пользователем": "договорённости",
        "agreements": "договорённости", "договоренности ": "договорённости",
    }
    return aliases.get(s)


def _parse_state(text: str) -> dict:
    sections = {k: [] for k in _STATE_TITLES}
    current = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            title = stripped[3:].strip().lower().replace("ё", "е")
            current = None
            for k, v in _STATE_TITLES.items():
                if v[3:].strip().lower().replace("ё", "е") == title:
                    current = k
                    break
            continue
        if current and stripped:
            sections[current].append(stripped)
    for k in sections:
        if not sections[k]:
            sections[k] = ["- (пусто)"]
    return sections


def _render_state(sections: dict) -> str:
    out = ["# Состояние сессии OTTER", ""]
    for k, title in _STATE_TITLES.items():
        out.append(title)
        out.extend(sections.get(k) or ["- (пусто)"])
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def _shrink_state(text: str, limit: int, done_keep: int = 15) -> str:
    """
    Ужать state до limit символов, не потеряв важные разделы.

    Почему не text[:limit]: у пользователя раздел «Сделано» растёт как снежный
    ком и съедает весь бюджет. Тогда «В работе», «Осталось» и «Договорённости»
    молча пропадают из промпта — агент не помнит, что ему поручено.
    Здесь режем только «Сделано» (оставляем последние done_keep пунктов),
    остальные разделы идут целиком. Если и этого мало — дорезаем по строкам.
    """
    if len(text) <= limit:
        return text

    sections = _parse_state(text)
    trimmed = dict(sections)
    done = trimmed.get("сделано") or []
    if len(done) > done_keep:
        trimmed["сделано"] = ["- ... (ранние пункты свёрнуты)"] + done[-done_keep:]
    out = _render_state(trimmed)

    if len(out) <= limit:
        return out

    # Всё ещё длинно (например, гигантский единичный пункт в «Сделано»).
    # Тогда рубим построчно самые длинные строки, сохраняя структуру.
    lines = out.splitlines()
    while len("\n".join(lines)) > limit:
        # индекс самой длинной строки, которую ещё можно укоротить
        idx = max(range(len(lines)), key=lambda i: len(lines[i]), default=-1)
        if idx < 0 or len(lines[idx]) <= 120:
            break
        lines[idx] = lines[idx][: max(120, len(lines[idx]) // 2)] + "…"
    out = "\n".join(lines)
    if len(out) > limit:
        out = out[:limit] + "\n... [state обрезан]"
    return out


def state_for_prompt(limit: int = 8000) -> str:
    """Кусок текста для системного промпта: напоминание, где мы остановились."""
    text = read_state().strip()
    if not text:
        return ""
    text = _shrink_state(text, limit)
    return (
        "\n\nПАМЯТЬ ПРОШЛЫХ СЕССИЙ (файл .otter_state.md, веду его сам):\n"
        f"{text}\n"
        "Если задача продолжает прошлую — сверяйся с этим. Обновляй файл через state_update, "
        "когда закрыл пункт или появилась новая договорённость."
    )


# ---------------------------------------------------------------------- log

def log_action(tool: str, args_summary: str, result: str, ok: bool = True) -> None:
    """Пишет одну строку в .otter.log. Никогда не бросает исключений."""
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > LOG_MAX_BYTES:
            old = LOG_FILE.with_suffix(".log.1")
            try:
                if old.exists():
                    old.unlink()
                LOG_FILE.rename(old)
            except Exception:
                pass
        line = json.dumps(
            {
                "t": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "tool": tool,
                "args": _short(args_summary, 300),
                "ok": bool(ok),
                "result": _short(result, 400),
            },
            ensure_ascii=False,
        )
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def read_log(tail: int = 30) -> str:
    """Последние N записей лога в читаемом виде."""
    try:
        if not LOG_FILE.exists():
            return "Журнал пуст."
        lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        lines = lines[-max(1, int(tail)):]
        out = []
        for ln in lines:
            try:
                d = json.loads(ln)
                mark = "OK " if d.get("ok") else "ERR"
                out.append(f"[{d.get('t','')}] {mark} {d.get('tool','')} {d.get('args','')}\n      → {d.get('result','')}")
            except Exception:
                out.append(ln)
        return "\n".join(out) if out else "Журнал пуст."
    except Exception as e:
        return f"Ошибка чтения журнала: {e}"


def _short(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit] + "…"


# ------------------------------------------------------------------ backups

@contextmanager
def backup_before_write(path: str, tag: str = "write"):
    """
    Кладёт копию существующего файла в .otter_backups перед перезаписью.
    Для новых файлов ничего не делает.
    """
    try:
        target = Path(path).expanduser().resolve()
        if target.is_file():
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", target.name)
            dest = BACKUP_DIR / f"{stamp}__{tag}__{safe_name}"
            shutil.copy2(target, dest)
    except Exception:
        pass
    yield


def list_backups(stem: str = "", limit: int = 15) -> str:
    """Список бэкапов (опционально — только для файла, содержащего подстроку stem)."""
    try:
        if not BACKUP_DIR.exists():
            return "Бэкапов пока нет."
        files = sorted(BACKUP_DIR.iterdir(), key=lambda p: p.name, reverse=True)
        if stem:
            files = [p for p in files if stem.lower() in p.name.lower()]
        files = files[:max(1, int(limit))]
        if not files:
            return "Бэкапов не найдено."
        return "\n".join(f"{p.name} ({p.stat().st_size} байт)" for p in files)
    except Exception as e:
        return f"Ошибка чтения бэкапов: {e}"
