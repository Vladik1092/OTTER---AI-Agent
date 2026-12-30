# -*- coding: utf-8 -*-
"""
Режимы авто-подтверждения для OTTER.

Три состояния:
    off  — подтверждать каждый инструмент (по умолчанию, безопасно)
    read — авто-подтверждать только чтение (безопасные инструменты),
           запись/команды/зрение/сеть спрашивают как раньше
    all  — авто-подтверждать ВСЁ (включая запись файлов и запуск команд)

Контракт:
    * Режим хранится в памяти GUI (self.auto_confirm_mode) и НЕ сохраняется
      на диск — после перезапуска всегда off.
    * «all» — красная кнопка и явная надпись, чтобы нельзя было забыть.
"""

# Инструменты, которые НИЧЕГО не меняют на диске и не запускают код.
SAFE_TOOLS = {
    "list_files",
    "read_file",
    "web_search",
    "search_web",
    "fetch_url",
    "fetch_page",
    "browse_url",
    "read_youtube",
    "see_screen",
    "see_webcam",
}

# Инструменты, которые меняют мир — их в режиме "read" всё равно спрашиваем.
DANGEROUS_TOOLS = {
    "write_file",
    "edit_file",
    "run_command",
}

MODES = ("off", "read", "all")

MODE_LABELS = {
    "off": "Авто: ВЫКЛ",
    "read": "Авто: ЧТЕНИЕ",
    "all": "Авто: ВСЁ ⚠",
}

MODE_COLORS = {
    # (фон, фон при наведении, цвет текста)
    "off": ("#13131c", "#1e1e2c", "#6b6b80"),
    "read": ("#1d3b2a", "#265038", "#7ee2a8"),
    "all": ("#5a1f1f", "#7a2a2a", "#ffb4b4"),
}


def next_mode(current: str) -> str:
    """Циклически переключает режим: off -> read -> all -> off."""
    if current not in MODES:
        return "off"
    idx = MODES.index(current)
    return MODES[(idx + 1) % len(MODES)]


def should_ask(mode: str, tool_name: str) -> bool:
    """
    Возвращает True, если для данного инструмента в данном режиме
    НУЖНО спрашивать пользователя.
    """
    if mode == "all":
        return False
    if mode == "off":
        return True
    # mode == "read"
    if tool_name in SAFE_TOOLS:
        return False
    return True
