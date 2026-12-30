"""Otter theme: палитра и перекраска GUI.

Сейчас в gui.py цвета заданы константами уровня модуля (BG, CARD, ACCENT...).
Этот модуль хранит палитру в одном месте и даёт function apply_palette(),
которая перезаписывает константы gui.py до создания окна.

Использование в gui.py (в самом низу, перед main()):

    import otter_theme
    otter_theme.apply_palette()

или для другой палитры:

    otter_theme.apply_palette("daylight")

Перекрашивать существующее окно на лету нельзя: tk-виджеты создаются
с уже подставленными цветами, поэтому тема применяется ДО ChatApp().
"""

from __future__ import annotations

# --- Палитры ---------------------------------------------------------------
# Ключи должны совпадать с именами констант в gui.py

PALETTES: dict[str, dict[str, str]] = {
    # «Выдра на закате» — тёплый тёмный, латунно-оранжевый акцент
    "otter": {
        "BG":          "#1c1712",
        "CARD":        "#28201a",
        "CARD_USER":   "#3a5a73",
        "CODE_BG":     "#15110d",
        "CODE_HEADER": "#2e251c",
        "BORDER":      "#3d3128",
        "TEXT":        "#eadfd0",
        "TEXT_DIM":    "#9c8c7a",
        "ACCENT":      "#d98c3f",
        "ACCENT_DIM":  "#8a5a26",
        "INPUT_BG":    "#332921",
        # Кнопка микрофона
        "MIC_IDLE":    "#2a2119",
        "MIC_IDLE_H":  "#3d3025",
        "MIC_REC":     "#c0584a",
        "MIC_REC_H":   "#9a4438",
        "MIC_BUSY":    "#4a3d30",
    },
    # Дневная — если надоест тёмная
    "daylight": {
        "BG":          "#f4efe7",
        "CARD":        "#ffffff",
        "CARD_USER":   "#2f6f8f",
        "CODE_BG":     "#ece5da",
        "CODE_HEADER": "#ddd3c4",
        "BORDER":      "#d0c4b2",
        "TEXT":        "#2b241c",
        "TEXT_DIM":    "#7d6f5e",
        "ACCENT":      "#c9762a",
        "ACCENT_DIM":  "#a35e1e",
        "INPUT_BG":    "#ffffff",
        "MIC_IDLE":    "#e6ddd0",
        "MIC_IDLE_H":  "#d8ccbb",
        "MIC_REC":     "#d9483b",
        "MIC_REC_H":   "#b03a2f",
        "MIC_BUSY":    "#c9beb0",
    },
}

CURRENT = "otter"


def mode_colors(name: str | None = None) -> dict[str, tuple[str, str, str]]:
    """Цвета кнопки «Авто» (off / read / all) под текущую палитру.

    Раньше они были зашиты в autoconfirm.MODE_COLORS фиолетовыми,
    из-за чего кнопка выбивалась из темы.
    """
    c = PALETTES[name or CURRENT]
    dark = is_dark(name)
    if dark:
        return {
            # (фон, фон при наведении, цвет текста)
            "off":  (c["CARD"], c["BORDER"], c["TEXT_DIM"]),
            "read": ("#1d3b2a", "#265038", "#7ee2a8"),
            "all":  ("#5a1f1f", "#7a2a2a", "#ffb4b4"),
        }
    return {
        "off":  (c["CARD"], c["CODE_BG"], c["TEXT_DIM"]),
        "read": ("#d7f0e1", "#c3e7d3", "#1f6b45"),
        "all":  ("#f6d9d6", "#eec3bf", "#8f2a22"),
    }


def theme_colors(name: str | None = None) -> dict[str, str]:
    """Вернуть словарь цветов палитры (по умолчанию — текущей)."""
    return dict(PALETTES[name or CURRENT])


def apply_palette(name: str | None = None, module=None) -> dict[str, str]:
    """Подменить цветовые константы в модуле gui.

    module можно передать явно (обычно это сам `gui`), иначе импортируется.
    Возвращает словарь применённых цветов.
    """
    global CURRENT
    palette_name = name or CURRENT
    if palette_name not in PALETTES:
        raise KeyError(f"Неизвестная палитра: {palette_name!r}. Доступны: {sorted(PALETTES)}")
    colors = PALETTES[palette_name]
    CURRENT = palette_name

    if module is None:
        import gui as module  # noqa: F401  (поздний импорт — избегаем цикла)

    for key, value in colors.items():
        if hasattr(module, key):
            setattr(module, key, value)

    # Кнопка «Авто» тоже перекрашивается — иначе она выглядит чужеродно.
    # Важно: gui.py держит СВОЮ ссылку на словарь (from autoconfirm import MODE_COLORS),
    # поэтому мутируем его на месте, а не переназначаем.
    try:
        import autoconfirm
        fresh = mode_colors(palette_name)
        autoconfirm.MODE_COLORS.clear()
        autoconfirm.MODE_COLORS.update(fresh)
    except Exception:
        pass

    return dict(colors)


def apply_theme(root=None) -> dict[str, str]:
    """Совместимость: раньше функция называлась apply_theme и принимала root.

    Сейчас просто применяет текущую палитру к gui. root не используется —
    цвета подставляются в константы до создания виджетов.
    """
    return apply_palette()


def is_dark(name: str | None = None) -> bool:
    """Грубая оценка: тёмная ли палитра (по яркости BG)."""
    bg = PALETTES[name or CURRENT]["BG"].lstrip("#")
    r, g, b = (int(bg[i:i + 2], 16) for i in (0, 2, 4))
    return (0.299 * r + 0.587 * g + 0.114 * b) < 128
