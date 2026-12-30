import json
import subprocess
from pathlib import Path
from typing import Callable, Optional

import otter_state

ConfirmCallback = Optional[Callable[[str, str], bool]]

# Сколько секунд ждать команду в терминале, прежде чем прибить её.
COMMAND_TIMEOUT = 60

TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Создаёт новый файл или полностью перезаписывает существующий указанным содержимым.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Путь к файлу (например, 'calc.py' или 'C:/Projects/app.py')"
                    },
                    "content": {
                        "type": "string",
                        "description": "Полный текст или код для записи в файл"
                    }
                },
                "required": ["path", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Читает содержимое текстового файла или файла с кодом по указанному пути.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Путь к файлу для чтения"
                    }
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Точечно редактирует файл: заменяет фрагмент old_text на new_text. Перед редактированием сначала прочитай файл через read_file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Путь к редактируемому файлу"
                    },
                    "old_text": {
                        "type": "string",
                        "description": "Точный фрагмент существующего текста/кода, который нужно заменить"
                    },
                    "new_text": {
                        "type": "string",
                        "description": "Новый текст/код, который встанет на место old_text"
                    }
                },
                "required": ["path", "old_text", "new_text"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "Показывает список файлов и папок в указанной директории.",
            "parameters": {
                "type": "object",
                "properties": {
                    "directory": {
                        "type": "string",
                        "description": "Путь к папке (по умолчанию '.' — текущая папка)"
                    }
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "see_screen",
            "description": (
                "Делает ОДИН снимок рабочего стола и добавляет его к ответу модели. "
                "ВЫЗЫВАТЬ ТОЛЬКО когда пользователь ЯВНО попросил посмотреть на экран "
                "(«посмотри на экран», «что у меня на мониторе», «глянь, где я ошибся»). "
                "НИКОГДА не вызывай по собственному желанию и не вызывай повторно без новой просьбы."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": "Зачем нужен снимок — коротко, для журнала и подтверждения"
                    }
                },
                "required": ["reason"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "see_webcam",
            "description": (
                "Делает ОДИН кадр с веб-камеры и добавляет его к ответу модели. "
                "ВЫЗЫВАТЬ ТОЛЬКО когда пользователь ЯВНО разрешил посмотреть в камеру "
                "(«глянь в камеру», «посмотри на меня», «что я показываю»). "
                "НИКОГДА не вызывай по собственному желанию, для проверки присутствия "
                "или «на всякий случай»."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": "Зачем нужен кадр — коротко, для журнала и подтверждения"
                    },
                    "camera_index": {
                        "type": "integer",
                        "description": "Индекс камеры (по умолчанию 0 — основная)"
                    }
                },
                "required": ["reason"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_page",
            "description": (
                "Открывает веб-страницу через headless-браузер (Playwright), ждёт рендер JS "
                "и возвращает текст страницы. Используй, когда надо прочитать статью, "
                "документацию, страницу Steam и т.п. Ссылку даёт либо пользователь, либо search_web."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Адрес страницы (http/https)"},
                    "with_screenshot": {
                        "type": "boolean",
                        "description": "Сделать скриншот страницы и приложить к ответу (по умолчанию false)"
                    }
                },
                "required": ["url"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": (
                "Поиск в интернете (DuckDuckGo/Bing через headless-браузер). Возвращает список "
                "ссылок со сниппетами. Используй, когда нужен источник, а адреса ещё нет."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Поисковый запрос"}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Выполняет команду в терминале Windows (cmd/PowerShell) для запуска и тестирования скриптов. Возвращает stdout, stderr и код возврата.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "Команда для выполнения (например, 'python calc.py' или 'pytest')"
                    },
                    "cwd": {
                        "type": "string",
                        "description": "Рабочая папка, в которой запустить команду (по умолчанию '.')"
                    }
                },
                "required": ["command"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "state_update",
            "description": (
                "Обновляет файл памяти .otter_state.md: что сделано, что в работе, что осталось, "
                "договорённости. Вызывай в конце крупной задачи и когда закрыл пункт плана — "
                "это переживает сброс контекста и следующая сессия начнётся не с нуля."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "section": {
                        "type": "string",
                        "description": "Раздел: 'сделано' | 'в работе' | 'осталось' | 'договорённости'"
                    },
                    "items": {
                        "type": "string",
                        "description": "Текст пунктов, по одному на строку. Дефисы добавит сам."
                    },
                    "mode": {
                        "type": "string",
                        "description": "'replace' — заменить раздел целиком (по умолчанию), 'append' — дописать в конец"
                    }
                },
                "required": ["section", "items"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_log",
            "description": (
                "Показывает последние записи журнала действий (.otter.log): какие инструменты "
                "вызывались, с какими аргументами и чем это кончилось. Полезно, когда надо "
                "понять, что произошло в прошлой сессии, а контекст уже потерян."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "tail": {
                        "type": "integer",
                        "description": "Сколько последних записей показать (по умолчанию 30)"
                    }
                },
                "required": []
            }
        }
    }
]


def _ask_user(confirm_cb: ConfirmCallback, title: str, details: str, tool_name: str = "") -> bool:
    if confirm_cb is None:
        return True
    try:
        return confirm_cb(title, details, tool_name)
    except TypeError:
        # обратная совместимость: колбэк может принимать только (title, details)
        return confirm_cb(title, details)


def _write_file(path: str, content: str, confirm_cb: ConfirmCallback) -> str:
    target = Path(path).expanduser().resolve()
    if target.exists():
        allowed = _ask_user(
            confirm_cb,
            "Подтверждение перезаписи файла",
            f"ИИ хочет перезаписать существующий файл:\n\n{target}\n\nРазрешить?",
            "write_file",
        )
        if not allowed:
            return f"Отклонено пользователем: перезапись файла '{target}' запрещена."

    target.parent.mkdir(parents=True, exist_ok=True)
    with otter_state.backup_before_write(str(target), "write"):
        target.write_text(content, encoding="utf-8")
    return f"Успешно: файл '{target}' создан/обновлён ({len(content)} симв.)."


def _read_file(path: str) -> str:
    target = Path(path).expanduser().resolve()
    if not target.exists():
        return f"Ошибка: файл '{target}' не найден."
    if not target.is_file():
        return f"Ошибка: '{target}' не является файлом."

    raw = target.read_bytes().replace(b"\x00", b"")
    text = raw.decode("utf-8", errors="replace")
    if not text.strip():
        return f"Файл '{target}' пуст (0 байт)."

    # Если файл большой, отдаём построчно с номерами, чтобы модели было удобно править через edit_file
    lines = text.splitlines()
    numbered = [f"{i + 1}: {line}" for i, line in enumerate(lines)]
    result = "\n".join(numbered)

    if len(result) > 25000:
        return result[:25000] + f"\n\n... [обрезано: показано 25000 из {len(result)} симв., всего строк: {len(lines)}]"
    return result

def _edit_file(path: str, old_text: str, new_text: str, confirm_cb: ConfirmCallback) -> str:
    target = Path(path).expanduser().resolve()
    if not target.exists():
        return f"Ошибка: файл '{target}' не найден."
    content = target.read_text(encoding="utf-8", errors="replace")
    if old_text not in content:
        return "Ошибка: фрагмент old_text не найден в файле. Прочитай файл через read_file и передай точный фрагмент."

    preview_old = old_text[:200] + ("..." if len(old_text) > 200 else "")
    preview_new = new_text[:200] + ("..." if len(new_text) > 200 else "")
    allowed = _ask_user(
        confirm_cb,
        "Подтверждение редактирования файла",
        f"Файл: {target}\n\nЗаменить:\n{preview_old}\n\nНа:\n{preview_new}\n\nРазрешить правку?",
        "edit_file",
    )
    if not allowed:
        return f"Отклонено пользователем: редактирование файла '{target}' запрещено."

    updated = content.replace(old_text, new_text, 1)
    with otter_state.backup_before_write(str(target), "edit"):
        target.write_text(updated, encoding="utf-8")
    return f"Успешно: файл '{target}' отредактирован."


def _list_files(directory: str = ".") -> str:
    target = Path(directory).expanduser().resolve()
    if not target.exists():
        return f"Ошибка: папка '{target}' не найдена."
    items = [f"[ПАПКА] {p.name}" if p.is_dir() else p.name for p in target.iterdir()]
    return "\n".join(items) if items else "Папка пуста."


def _run_command(command: str, cwd: str = ".", confirm_cb: ConfirmCallback = None) -> str:
    work_dir = Path(cwd).expanduser().resolve()
    if not work_dir.exists():
        return f"Ошибка: рабочая папка '{work_dir}' не найдена."

    allowed = _ask_user(
        confirm_cb,
        "Подтверждение запуска команды",
        f"ИИ хочет выполнить команду в терминале:\n\n> {command}\n\nВ папке: {work_dir}\n\nРазрешить запуск?",
        "run_command",
    )
    if not allowed:
        return f"Отклонено пользователем: запуск команды '{command}' запрещён."

    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=str(work_dir),
            stdin=subprocess.DEVNULL,   # <-- мгновенно прерывает ожидание input()
            capture_output=True,
            timeout=COMMAND_TIMEOUT
        )
        # Пробуем декодировать UTF-8, при ошибке — системную кодировку консоли Windows (cp866 / cp1251)
        def _decode(raw: bytes) -> str:
            for enc in ("utf-8", "cp866", "cp1251"):
                try:
                    return raw.decode(enc)
                except UnicodeDecodeError:
                    continue
            return raw.decode("utf-8", errors="replace")

        stdout = _decode(proc.stdout).strip()
        stderr = _decode(proc.stderr).strip()

        parts = [f"Код возврата: {proc.returncode}"]
        if stdout:
            parts.append(f"STDOUT:\n{stdout}")
        if stderr:
            parts.append(f"STDERR:\n{stderr}")
        if not stdout and not stderr:
            parts.append("(Вывод пуст)")
        return "\n\n".join(parts)

    except subprocess.TimeoutExpired:
        return (f"Ошибка: превышен таймаут выполнения ({COMMAND_TIMEOUT} сек). "
                f"Возможно, скрипт ждёт ввод через input() или завис в бесконечном цикле.")
    except Exception as e:
        return f"Ошибка запуска команды: {e}"


def _see_screen(reason: str, confirm_cb: ConfirmCallback) -> tuple[str, str | None]:
    """Скриншот экрана. Возвращает (текст_для_модели, data_url_или_None)."""
    allowed = _ask_user(
        confirm_cb,
        "Разрешить посмотреть на экран?",
        f"OTTER хочет сделать снимок рабочего стола.\n\n"
        f"Причина: {reason or 'не указана'}\n\n"
        f"Кадр не сохраняется на диск и уходит только в текущий запрос. Разрешить?",
        "see_screen",
    )
    if not allowed:
        return "Отклонено пользователем: снимок экрана запрещён.", None

    import vision
    data_url, report = vision.capture_screen()
    if not data_url:
        return report, None
    return (f"Скриншот сделан ({report}). Изображение прикреплено к запросу — "
            f"опиши, что видишь, и отвечай по существу."), data_url


def _see_webcam(reason: str, camera_index: int, confirm_cb: ConfirmCallback) -> tuple[str, str | None]:
    """Кадр с веб-камеры. Возвращает (текст_для_модели, data_url_или_None)."""
    allowed = _ask_user(
        confirm_cb,
        "Разрешить посмотреть в веб-камеру?",
        f"OTTER хочет сделать кадр с веб-камеры (индекс {camera_index}).\n\n"
        f"Причина: {reason or 'не указана'}\n\n"
        f"Кадр не сохраняется на диск и уходит только в текущий запрос. Разрешить?",
        "see_webcam",
    )
    if not allowed:
        return "Отклонено пользователем: доступ к веб-камере запрещён.", None

    import vision
    data_url, report = vision.capture_webcam(index=camera_index)
    if not data_url:
        return report, None
    return (f"Кадр с камеры получен ({report}). Изображение прикреплено к запросу — "
            f"опиши, что видишь, и отвечай по существу."), data_url


def _fetch_page(url: str, with_screenshot: bool, confirm_cb: ConfirmCallback) -> tuple[str, str | None]:
    """Открывает страницу через Playwright. Возвращает (текст, data_url_скриншота или None)."""
    allowed = _ask_user(
        confirm_cb,
        "Разрешить выход в интернет?",
        f"OTTER хочет открыть страницу через браузер:\n\n{url}\n\n"
        f"Текст страницы уйдёт в текущий запрос. Разрешить?",
        "fetch_page",
    )
    if not allowed:
        return "Отклонено пользователем: запрос к сети запрещён.", None

    import web
    try:
        report, shot = web.fetch_page(url, want_shot=with_screenshot)
    except ImportError as e:
        return (f"Ошибка: Playwright не установлен ({e}). "
                f"Поставь: pip install playwright && playwright install chromium"), None
    except Exception as e:
        return f"Ошибка веб-запроса: {e}", None

    if shot:
        return (f"{report}\n\nСкриншот страницы прикреплён к запросу."), shot
    return report, None


def _search_web(query: str, confirm_cb: ConfirmCallback) -> str:
    """Поиск в интернете. Возвращает список ссылок со сниппетами."""
    allowed = _ask_user(
        confirm_cb,
        "Разрешить поиск в интернете?",
        f"OTTER хочет найти в сети:\n\n{query}\n\nРазрешить?",
        "search_web",
    )
    if not allowed:
        return "Отклонено пользователем: поиск в сети запрещён."

    import web
    try:
        return web.search(query)
    except ImportError as e:
        return f"Ошибка: Playwright не установлен ({e})."
    except Exception as e:
        return f"Ошибка поиска: {e}"


def _state_update(section: str, items: str, mode: str = "replace") -> str:
    """Правка файла памяти .otter_state.md."""
    return otter_state.update_state(section, items, mode or "replace")


def _read_log(tail: int = 30) -> str:
    """Хвост журнала действий."""
    return otter_state.read_log(tail if isinstance(tail, int) else 30)


def _summarize_args(arguments_json: str) -> str:
    """Короткая сводка аргументов для журнала (без гигантских content)."""
    try:
        args = json.loads(arguments_json or "{}")
    except Exception:
        return str(arguments_json)[:200]
    if not isinstance(args, dict):
        return str(args)[:200]
    parts = []
    for k, v in args.items():
        s = str(v)
        if len(s) > 80:
            s = s[:80] + f"…({len(str(v))} симв.)"
        parts.append(f"{k}={s}")
    return ", ".join(parts)


def execute_tool(name: str, arguments_json: str, confirm_cb: ConfirmCallback = None):
    """
    Вызывает нужную функцию по имени и JSON-аргументам от нейросети.

    Возвращает либо строку, либо кортеж (текст, data_url_картинки) —
    для инструментов зрения, чтобы картинка приклеилась к запросу.
    Каждый вызов пишется в .otter.log.
    """
    result = None
    try:
        args = json.loads(arguments_json) if arguments_json else {}
        if name == "write_file":
            result = _write_file(args["path"], args["content"], confirm_cb)
        elif name == "read_file":
            result = _read_file(args["path"])
        elif name == "edit_file":
            result = _edit_file(args["path"], args["old_text"], args["new_text"], confirm_cb)
        elif name == "list_files":
            result = _list_files(args.get("directory", "."))
        elif name == "run_command":
            result = _run_command(args["command"], args.get("cwd", "."), confirm_cb)
        elif name == "see_screen":
            result = _see_screen(args.get("reason", ""), confirm_cb)
        elif name == "see_webcam":
            result = _see_webcam(args.get("reason", ""), int(args.get("camera_index", 0)), confirm_cb)
        elif name == "fetch_page":
            result = _fetch_page(args["url"], bool(args.get("with_screenshot", False)), confirm_cb)
        elif name == "search_web":
            result = _search_web(args["query"], confirm_cb)
        elif name == "state_update":
            result = _state_update(args["section"], args["items"], args.get("mode", "replace"))
        elif name == "read_log":
            result = _read_log(args.get("tail", 30))
        else:
            result = f"Ошибка: неизвестный инструмент '{name}'."
    except Exception as e:
        result = f"Ошибка выполнения инструмента {name}: {e}"

    text_for_log = result[0] if isinstance(result, tuple) else result
    otter_state.log_action(
        name,
        _summarize_args(arguments_json),
        text_for_log,
        ok=not str(text_for_log).startswith(("Ошибка", "Отклонено")),
    )
    return result
