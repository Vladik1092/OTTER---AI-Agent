import base64
import io
import json
import re
import tempfile
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox
from PIL import Image, ImageGrab, ImageTk

from attachments import process_attachments
from chat import ChatHistory, request_ai
from config import AGENT_NAME, AGENT_TAGLINE
from autoconfirm import MODE_COLORS, MODE_LABELS, next_mode, should_ask
import voice

# Цвета кнопки микрофона
MIC_IDLE   = "#13131c"
MIC_IDLE_H = "#1e1e2c"
MIC_REC    = "#ef4444"
MIC_REC_H  = "#b91c1c"
MIC_BUSY   = "#3a3a4e"

# ---------- Палитра ----------
BG          = "#0a0a0f"
CARD        = "#13131c"
CARD_USER   = "#6d28d9"
CODE_BG     = "#0d0d14"
CODE_HEADER = "#1a1a26"
BORDER      = "#262638"
TEXT        = "#e4e4ef"
TEXT_DIM    = "#7a7a92"
ACCENT      = "#8b5cf6"
ACCENT_DIM  = "#4c3a8a"
INPUT_BG    = "#13131c"
FONT        = "Segoe UI"
MONO_FONT   = "Consolas"

BUBBLE_MAX_W = 620

# Сколько ждать, пока окно подтверждения реально откроется (сек).
# Бесконечное ожидание = залипший GUI без окна, это и было прошлой поломкой.
CONFIRM_TIMEOUT = 30.0

# ---------- Тема выдры ----------
# Палитра живёт в otter_theme.py; здесь только применение.
# Чтобы выбрать другую — поменяй значение THEME_NAME ("otter" | "daylight").
THEME_NAME = "otter"
def _apply_theme_at_runtime():
    """Применить палитру к модулю gui (вызывается перед запуском окна)."""
    try:
        import otter_theme
        import sys
        otter_theme.apply_palette(THEME_NAME, module=sys.modules[__name__])
    except Exception as _theme_err:  # тема — не повод падать
        print(f"[otter_theme] не применилось: {_theme_err}")


def round_rect(canvas: tk.Canvas, x1, y1, x2, y2, r=16, **kwargs):
    r = min(r, (x2 - x1) / 2, (y2 - y1) / 2)
    points = [
        x1 + r, y1, x2 - r, y1,
        x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2,
        x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r,
        x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


def parse_message_blocks(text: str) -> list[tuple[str, str, str]]:
    pattern = re.compile(r"```([a-zA-Z0-9_+-]*)\n?(.*?)```", re.DOTALL)
    blocks = []
    last_idx = 0

    for match in pattern.finditer(text):
        before = text[last_idx:match.start()].strip()
        if before:
            blocks.append(("text", "", before))
        lang = match.group(1).strip() or "code"
        code = match.group(2).rstrip("\n")
        blocks.append(("code", lang, code))
        last_idx = match.end()

    after = text[last_idx:].strip()
    if after:
        blocks.append(("text", "", after))

    if not blocks and text.strip():
        blocks.append(("text", "", text.strip()))
    return blocks


class RoundButton(tk.Canvas):
    def __init__(self, parent, text, command, width=110, height=36,
                 bg=ACCENT, hover=ACCENT_DIM, fg="#ffffff", radius=None, **kw):
        super().__init__(parent, width=width, height=height, bg=BG,
                         highlightthickness=0, bd=0, **kw)
        self._command = command
        self._bg = bg
        self._hover = hover
        self._fg = fg
        self._radius = radius if radius is not None else height // 2
        self._enabled = True

        self._rect = round_rect(self, 1, 1, width - 1, height - 1,
                                r=self._radius, fill=bg, outline="")
        self._text = self.create_text(width / 2, height / 2, text=text,
                                      fill=fg, font=(FONT, 10, "bold"))

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)

    def _on_enter(self, _):
        if self._enabled:
            self.itemconfig(self._rect, fill=self._hover)

    def _on_leave(self, _):
        if self._enabled:
            self.itemconfig(self._rect, fill=self._bg)

    def _on_click(self, _):
        if self._enabled and self._command:
            self._command()

    def set_enabled(self, enabled: bool):
        self._enabled = enabled
        if enabled:
            self.itemconfig(self._rect, fill=self._bg)
            self.itemconfig(self._text, fill=self._fg)
        else:
            self.itemconfig(self._rect, fill="#232334")
            self.itemconfig(self._text, fill="#4a4a5e")


class ChatApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{AGENT_NAME} — {AGENT_TAGLINE}")
        self.geometry("940x700")
        self.minsize(640, 460)
        self.configure(bg=BG)

        self.history = ChatHistory()
        self.is_waiting = False
        self.attached_files: list[str] = []
        self._bubble_images: list[ImageTk.PhotoImage] = []
        self._wrap_labels: list[tk.Label] = []
        self._temp_dir = tempfile.TemporaryDirectory()

        self.auto_confirm_mode = "off"
        self.auto_btn = None

        self.mic_btn = None
        self._recorder = None
        self._mic_state = "idle"
        self._mic_meter_job = None
        self.wake_btn = None
        self._wake = None
        self.mic_device: int | None = None
        self.mic_devices: list[tuple[int, str]] = []

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        voice.warmup()
        self.after(30, self._render_history)
        self.after(60, self._startup_selftest)

    def _startup_selftest(self):
        """Тихая проверка склеек при старте. Упало — пишем в лог и в чат, не роняем GUI."""
        try:
            import io
            import contextlib
            import selftest
            import otter_state

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = selftest.main()
            report = buf.getvalue().strip().splitlines()
            tail_line = report[-1] if report else ""
            if rc == 0:
                otter_state.log_action("selftest", "startup", tail_line or "ok", ok=True)
            else:
                fails = [l for l in report if l.startswith("[FAIL]")]
                msg = "Самопроверка при старте: " + "; ".join(fails)[:300]
                otter_state.log_action("selftest", "startup", msg, ok=False)
                try:
                    self._add_bubble("assistant", "⚠ " + msg,
                                     f"{datetime.now():%H:%M}")
                except Exception:
                    pass
        except Exception as e:
            try:
                import otter_state
                otter_state.log_action("selftest", "startup", f"ошибка запуска: {e}", ok=False)
            except Exception:
                pass

    def _build_ui(self):
        # Верхняя панель
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=20, pady=(16, 0))

        title_row = tk.Frame(top, bg=BG)
        title_row.pack(side="left")
        tk.Label(title_row, text="◈", bg=BG, fg=ACCENT,
                 font=(FONT, 16, "bold")).pack(side="left", padx=(0, 8))
        tk.Label(title_row, text=AGENT_NAME, bg=BG, fg=TEXT,
                 font=(FONT, 14, "bold")).pack(side="left")
        tk.Label(title_row, text=f"· {AGENT_TAGLINE}", bg=BG, fg=TEXT_DIM,
                 font=(FONT, 9)).pack(side="left", padx=(6, 0))

        btn_row = tk.Frame(top, bg=BG)
        btn_row.pack(side="right")
        RoundButton(btn_row, "Экспорт", self._export,
                    width=96, height=34, bg=CARD, hover="#1e1e2c",
                    fg=TEXT_DIM).pack(side="right", padx=(8, 0))
        RoundButton(btn_row, "Новый чат", self._new_chat,
                    width=110, height=34).pack(side="right", padx=(8, 0))

        bg0, hover0, fg0 = MODE_COLORS[self.auto_confirm_mode]
        self.auto_btn = RoundButton(
            btn_row, MODE_LABELS[self.auto_confirm_mode],
            self._toggle_auto_confirm,
            width=168, height=34, bg=bg0, hover=hover0, fg=fg0,
        )
        self.auto_btn.pack(side="right")
        self.auto_btn.bind("<Enter>", lambda e: self._show_auto_hint(True))
        self.auto_btn.bind("<Leave>", lambda e: self._show_auto_hint(False))

        tk.Frame(self, bg=BORDER, height=1).pack(fill="x", padx=20, pady=(14, 0))

        # Область чата
        chat_wrap = tk.Frame(self, bg=BG)
        chat_wrap.pack(fill="both", expand=True, padx=20, pady=(12, 0))

        self.chat_canvas = tk.Canvas(chat_wrap, bg=BG, highlightthickness=0, bd=0)
        scrollbar = tk.Scrollbar(chat_wrap, orient="vertical",
                                 command=self.chat_canvas.yview,
                                 bg=BG, troughcolor=BG, bd=0,
                                 activebackground=ACCENT_DIM,
                                 elementborderwidth=0)
        self.chat_canvas.configure(yscrollcommand=scrollbar.set)

        scrollbar.pack(side="right", fill="y")
        self.chat_canvas.pack(side="left", fill="both", expand=True)

        self.messages_frame = tk.Frame(self.chat_canvas, bg=BG)
        self.canvas_window = self.chat_canvas.create_window(
            (0, 0), window=self.messages_frame, anchor="nw"
        )

        self.messages_frame.bind("<Configure>", self._on_frame_configure)
        self.chat_canvas.bind("<Configure>", self._on_canvas_configure)

        self.chat_canvas.bind_all("<MouseWheel>", self._on_mousewheel)
        self.chat_canvas.bind_all("<Button-4>", lambda e: self.chat_canvas.yview_scroll(-3, "units"))
        self.chat_canvas.bind_all("<Button-5>", lambda e: self.chat_canvas.yview_scroll(3, "units"))

        # Плашка выбранных файлов
        self.attach_bar = tk.Frame(self, bg=BG)
        self.attach_label = tk.Label(self.attach_bar, text="", bg=CARD, fg=ACCENT,
                                     font=(FONT, 9), padx=10, pady=4)
        self.attach_label.pack(side="left")
        self.clear_attach_btn = tk.Label(self.attach_bar, text="✕", bg=CARD, fg=TEXT_DIM,
                                         font=(FONT, 9, "bold"), padx=8, pady=4, cursor="hand2")
        self.clear_attach_btn.pack(side="left")
        self.clear_attach_btn.bind("<Button-1>", lambda e: self._clear_attachments())

        # Нижняя панель ввода
        bottom = tk.Frame(self, bg=BG)
        bottom.pack(fill="x", padx=20, pady=16)

        self.attach_btn = RoundButton(bottom, "📎", self._attach_files,
                                      width=50, height=56, radius=16,
                                      bg=CARD, hover="#1e1e2c", fg=TEXT)
        self.attach_btn.pack(side="left", padx=(0, 10))

        self.mic_btn = RoundButton(bottom, "🎤", self._toggle_mic,
                                   width=50, height=56, radius=16,
                                   bg=MIC_IDLE, hover=MIC_IDLE_H, fg=TEXT)
        self.mic_btn.pack(side="left", padx=(0, 10))

        self.wake_btn = RoundButton(bottom, "👂", self._toggle_wake,
                                    width=50, height=56, radius=16,
                                    bg=CARD, hover="#1e1e2c", fg=TEXT_DIM)
        self.wake_btn.pack(side="left", padx=(0, 10))

        # Выбор микрофона: список устройств ввода (тихие MME-микрофоны иначе дают «тишину»)
        self.mic_devices = voice.input_devices()
        self._mic_dev_var = tk.StringVar(value="")
        self.mic_dev_box = tk.OptionMenu(bottom, self._mic_dev_var,
                                         *[f"{i}: {n}" for i, n in self.mic_devices] or ["—"],
                                         command=self._on_pick_mic_device)
        self.mic_dev_box.configure(bg=CARD, fg=TEXT_DIM, activebackground="#1e1e2c",
                                   activeforeground=TEXT, highlightthickness=0,
                                   relief="flat", bd=0, font=(FONT, 8),
                                   width=18)
        self.mic_dev_box["menu"].configure(bg=CARD, fg=TEXT, font=(FONT, 9))
        self.mic_dev_box.pack(side="left", padx=(0, 10))
        self.mic_device: int | None = None
        default_dev = voice.default_input_device()
        for i, n in self.mic_devices:
            if i == default_dev:
                self._mic_dev_var.set(f"{i}: {n}")
                self.mic_device = i
                break
        if self.mic_device is None and self.mic_devices:
            self.mic_device = self.mic_devices[0][0]
            self._mic_dev_var.set(f"{self.mic_devices[0][0]}: {self.mic_devices[0][1]}")

        self.input_wrap = tk.Canvas(bottom, bg=BG, height=56,
                                    highlightthickness=0, bd=0)
        self.input_wrap.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.input_wrap.bind("<Configure>", self._draw_input_bg)

        self.input_text = tk.Text(self.input_wrap, height=2, bg=INPUT_BG,
                                  fg=TEXT, insertbackground=ACCENT,
                                  relief="flat", bd=0,
                                  font=(FONT, 11), wrap="word",
                                  padx=14, pady=8)
        self.input_text.place(x=2, y=2, relwidth=1.0, width=-4, relheight=1.0, height=-4)
        self.input_text.bind("<Return>", self._on_enter)
        self.input_text.bind("<Shift-Return>", lambda e: None)
        self.input_text.bind("<Control-v>", self._on_paste)
        self.input_text.bind("<Control-V>", self._on_paste)
        self.input_text.bind("<Control-KeyPress>", self._on_ctrl_key)

        self.send_btn = RoundButton(bottom, "Отправить", self._send,
                                    width=120, height=56, radius=16)
        self.send_btn.pack(side="right", fill="y")

        self.status = tk.Label(self, text="", bg=BG, fg=TEXT_DIM,
                               font=(FONT, 9))
        self.status.pack(fill="x", padx=22, pady=(0, 6))
    def _on_frame_configure(self, _event=None):
        bbox = self.chat_canvas.bbox("all")
        if bbox:
            self.chat_canvas.configure(scrollregion=bbox)

    def _on_canvas_configure(self, event):
        self.chat_canvas.itemconfig(self.canvas_window, width=event.width)
        wrap_w = self._current_wrap_width(event.width)
        alive = []
        for lbl in self._wrap_labels:
            if lbl.winfo_exists():
                lbl.configure(wraplength=wrap_w)
                alive.append(lbl)
        self._wrap_labels = alive

    def _current_wrap_width(self, canvas_w: int = None) -> int:
        if canvas_w is None or canvas_w <= 1:
            canvas_w = self.chat_canvas.winfo_width()
        if canvas_w <= 1:
            canvas_w = 880
        return max(260, min(BUBBLE_MAX_W, int(canvas_w * 0.76)))

    def _draw_input_bg(self, event):
        w, h = event.width, event.height
        if (w, h) == getattr(self, "_last_input_size", None):
            return
        self._last_input_size = (w, h)

        self.input_wrap.delete("bg")
        round_rect(self.input_wrap, 1, 1, w - 1, h - 1, r=14,
                   fill=INPUT_BG, outline=BORDER, width=1, tags="bg")
        self.input_wrap.tag_lower("bg")
        self.input_text.lift()

    def _copy_to_clipboard(self, text: str, btn_widget: tk.Label = None):
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()
        if btn_widget and btn_widget.winfo_exists():
            orig_text = btn_widget.cget("text")
            orig_fg = btn_widget.cget("fg")
            btn_widget.config(text="✓ Скопировано", fg="#4ade80")
            self.after(1500, lambda: btn_widget.config(text=orig_text, fg=orig_fg) if btn_widget.winfo_exists() else None)

    def _decode_thumbnail(self, data_url: str, max_size=(260, 260)) -> ImageTk.PhotoImage | None:
        try:
            _, b64_str = data_url.split(",", 1)
            raw_bytes = base64.b64decode(b64_str)
            img = Image.open(io.BytesIO(raw_bytes))
            img.thumbnail(max_size, Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(img)
            self._bubble_images.append(photo)
            return photo
        except Exception:
            return None

    def _toggle_auto_confirm(self):
        self.auto_confirm_mode = next_mode(self.auto_confirm_mode)
        bg, hover, fg = MODE_COLORS[self.auto_confirm_mode]
        if self.auto_btn is not None:
            self.auto_btn._bg = bg
            self.auto_btn._hover = hover
            self.auto_btn._fg = fg
            self.auto_btn.itemconfig(
                self.auto_btn._text,
                text=MODE_LABELS[self.auto_confirm_mode],
                fill=fg,
            )
            self.auto_btn.itemconfig(self.auto_btn._rect, fill=bg)
        self._show_auto_hint(True)

    def _show_auto_hint(self, entering: bool):
        if not entering:
            self.status.config(text="")
            return
        hints = {
            "off": "ВЫКЛ — подтверждается каждый инструмент.",
            "read": "ЧТЕНИЕ — список/чтение/интернет/зрение без спроса; запись и команды спрашивают.",
            "all": "ВСЁ — без подтверждения: запись файлов, правки, run_command. Осторожно.",
        }
        self.status.config(text=hints.get(self.auto_confirm_mode, ""))

    def _confirm_action(self, *args, **kwargs) -> bool:
        title = str(args[0]) if len(args) > 0 else "Подтверждение действия"
        details = str(args[1]) if len(args) > 1 else ""
        tool_name = str(args[2]) if len(args) > 2 else ""

        # Если прилетело (tool_name, args_json), красиво оформляем заголовок
        if not tool_name and title in ("run_command", "write_file", "edit_file", "delete_file", "read_file"):
            tool_name = title
            title = f"Разрешить {tool_name}?"

        if self.auto_confirm_mode == "all":
            return True
        if self.auto_confirm_mode == "read" and tool_name:
            if not should_ask(self.auto_confirm_mode, tool_name):
                return True

        # ВАЖНО: сюда приходит рабочий поток (_process_and_request), а tk не потокобезопасен.
        # Раньше было self.after(0, _ask) + done_event.wait() без таймаута: если окно
        # не успевало подняться (или after молча падал), поток висел вечно и GUI
        # оставалось в is_waiting=True — «перестала давать окно с подтверждением».
        # Теперь: ждём _ask с таймаутом, а если окна так и нет — пишем в лог и
        # по умолчанию ОТКАЗЫВАЕМ (безопасная сторона), чтобы приложение не залипало.
        done_event = threading.Event()
        decision = [False]
        cancelled = [False]

        def _ask():
            try:
                if cancelled[0]:
                    decision[0] = False
                    return
                decision[0] = messagebox.askyesno(title, details or title, parent=self)
            except Exception as e:
                print(f"[CONFIRM ERROR] {e}", flush=True)
                self.status.config(text=f"Ошибка окна подтверждения: {e}")
                decision[0] = False
            finally:
                done_event.set()

        try:
            self.after(0, _ask)
        except Exception as e:
            print(f"[CONFIRM ERROR] after: {e}", flush=True)
            return False

        if not done_event.wait(timeout=CONFIRM_TIMEOUT):
            # Окно не появилось/зависло — не держим поток бесконечно.
            cancelled[0] = True
            print("[CONFIRM ERROR] таймаут окна подтверждения, отказ", flush=True)
            try:
                self.status.config(text="Окно подтверждения не отвечает — инструмент отклонён.")
            except Exception:
                pass
            return False
        return decision[0]
    # ---------- Отрисовка пузырей на чистых tk.Frame + tk.Label ----------
    def _add_bubble(self, role: str, message: str, time_str: str,
                    images: list[str] = None, raw_copy_text: str = None,
                    defer: bool = False):
        is_user = role == "user"
        fill = CARD_USER if is_user else CARD
        border_col = "#8b5cf6" if is_user else BORDER
        fg_body = "#ffffff" if is_user else TEXT
        fg_head = "#ffffff" if is_user else ACCENT
        fg_time = "#e0d7ff" if is_user else TEXT_DIM
        copy_payload = raw_copy_text if raw_copy_text is not None else message

        display_msg = message or ""
        if len(display_msg) > 6000:
            display_msg = display_msg[:6000] + "\n… [сообщение сокращено, полный текст доступен по кнопке «Копировать»]"

        thumbs = [self._decode_thumbnail(u) for u in (images or [])]
        thumbs = [t for t in thumbs if t is not None]

        wrapper = tk.Frame(self.messages_frame, bg=BG)
        wrapper.pack(fill="x", padx=6, pady=6)

        card = tk.Frame(
            wrapper,
            bg=fill,
            highlightbackground=border_col,
            highlightthickness=1,
            padx=14,
            pady=10,
        )
        card.pack(side="right" if is_user else "left", padx=2)

        header = tk.Frame(card, bg=fill)
        header.pack(fill="x")
        tk.Label(header, text="Вы" if is_user else "AI",
                 bg=fill, fg=fg_head, font=(FONT, 9, "bold")).pack(side="left")

        if copy_payload:
            copy_btn = tk.Label(
                header, text="Копировать", bg=fill,
                fg="#e0d7ff" if is_user else TEXT_DIM,
                font=(FONT, 8), cursor="hand2", padx=6
            )
            copy_btn.pack(side="right", padx=(12, 0))
            copy_btn.bind("<Button-1>", lambda e, t=copy_payload, b=copy_btn: self._copy_to_clipboard(t, b))

        for photo in thumbs:
            tk.Label(card, image=photo, bg=fill).pack(anchor="w", pady=(6, 4))

        wrap_w = self._current_wrap_width()

        if display_msg:
            blocks = parse_message_blocks(display_msg)
            for b_type, lang, content in blocks:
                if b_type == "code":
                    code_card = tk.Frame(card, bg=CODE_BG, highlightbackground=BORDER, highlightthickness=1)
                    code_card.pack(fill="x", anchor="w", pady=(6, 4))

                    code_top = tk.Frame(code_card, bg=CODE_HEADER)
                    code_top.pack(fill="x")
                    tk.Label(code_top, text=lang, bg=CODE_HEADER, fg=ACCENT,
                             font=(MONO_FONT, 9, "bold"), padx=10, pady=3).pack(side="left")

                    copy_code_btn = tk.Label(
                        code_top, text="Копировать код", bg=CODE_HEADER,
                        fg=TEXT_DIM, font=(FONT, 8, "bold"),
                        padx=10, pady=3, cursor="hand2"
                    )
                    copy_code_btn.pack(side="right")
                    copy_code_btn.bind("<Button-1>", lambda e, c=content, b=copy_code_btn: self._copy_to_clipboard(c, b))

                    code_lbl = tk.Label(
                        code_card,
                        text=content,
                        bg=CODE_BG,
                        fg="#a5f3fc",
                        font=(MONO_FONT, 10),
                        justify="left",
                        anchor="w",
                        wraplength=max(240, wrap_w - 30),
                        padx=10,
                        pady=8,
                    )
                    code_lbl.pack(fill="x", anchor="w")
                    self._wrap_labels.append(code_lbl)
                else:
                    msg_lbl = tk.Label(
                        card,
                        text=content,
                        bg=fill,
                        fg=fg_body,
                        font=(FONT, 11),
                        justify="left",
                        anchor="w",
                        wraplength=wrap_w,
                    )
                    msg_lbl.pack(fill="x", anchor="w", pady=(4, 2))
                    self._wrap_labels.append(msg_lbl)

        tk.Label(card, text=time_str, bg=fill, fg=fg_time,
                 font=(FONT, 8)).pack(anchor="e", pady=(4, 0))

        if not defer:
            self._scroll_to_bottom()
        return wrapper
    def _render_history(self, limit: int = 25):
        for w in self.messages_frame.winfo_children():
            w.destroy()
        self._bubble_images.clear()
        self._wrap_labels.clear()

        total = len(self.history.messages)
        if limit and total > limit:
            more_btn = tk.Label(
                self.messages_frame,
                text=f"↑ Показать более ранние сообщения (скрыто {total - limit})",
                bg=CARD, fg=ACCENT, font=(FONT, 9, "bold"),
                pady=8, padx=14, cursor="hand2"
            )
            more_btn.pack(pady=(4, 10))
            more_btn.bind("<Button-1>", lambda e: self._render_history(limit=limit + 30))

        msgs = self.history.messages[-limit:] if limit else self.history.messages
        for msg in msgs:
            raw_text = msg.get("message", "")
            display_text = raw_text
            if msg.get("attachment_names"):
                files_str = ", ".join(msg["attachment_names"])
                display_text = f"📎 [{files_str}]\n{display_text}".strip()
            self._add_bubble(
                msg.get("role", "AI"),
                display_text,
                msg.get("time", ""),
                images=msg.get("images"),
                raw_copy_text=raw_text,
                defer=True,
            )

        self._scroll_to_bottom()

    def _scroll_to_bottom(self):
        self.update_idletasks()
        bbox = self.chat_canvas.bbox("all")
        if bbox:
            self.chat_canvas.configure(scrollregion=bbox)
        self.chat_canvas.yview_moveto(1.0)
        self.after(40, lambda: self.chat_canvas.yview_moveto(1.0))

    def _on_mousewheel(self, event):
        self.chat_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    # ---------- Буфер обмена (Ctrl+V) ----------
    def _on_ctrl_key(self, event):
        if event.keycode == 86:
            return self._on_paste(event)
        return None

    def _on_paste(self, _event=None):
        if self.is_waiting:
            return "break"
        try:
            clip = ImageGrab.grabclipboard()
        except Exception:
            clip = None

        if isinstance(clip, Image.Image):
            ts = datetime.now().strftime("%H%M%S_%f")
            temp_path = Path(self._temp_dir.name) / f"clipboard_{ts}.png"
            clip.save(temp_path, format="PNG")
            self._add_attachment_paths([str(temp_path)])
            return "break"

        if isinstance(clip, list):
            valid_files = [p for p in clip if Path(p).is_file()]
            if valid_files:
                self._add_attachment_paths(valid_files)
                return "break"

        return None

    # ---------- Вложения ----------
    def _add_attachment_paths(self, paths: list[str]):
        self.attached_files.extend(paths)
        names = [Path(p).name for p in self.attached_files]
        self.attach_label.config(text="Прикреплено: " + ", ".join(names))
        self.attach_bar.pack(fill="x", padx=20, pady=(4, 0), before=self.status)

    def _attach_files(self):
        if self.is_waiting:
            return
        paths = filedialog.askopenfilenames(
            title="Выберите файлы или изображения",
            filetypes=[
                ("Все поддерживаемые", "*.txt *.md *.py *.js *.html *.css *.json *.docx *.png *.jpg *.jpeg *.webp"),
                ("Документы и текст", "*.txt *.md *.docx *.csv *.json"),
                ("Исходный код", "*.py *.js *.ts *.html *.css *.cpp *.c *.java *.go *.rs *.sql"),
                ("Изображения", "*.png *.jpg *.jpeg *.webp *.bmp"),
                ("Все файлы", "*.*"),
            ]
        )
        if not paths:
            return
        self._add_attachment_paths(list(paths))

    def _clear_attachments(self):
        self.attached_files.clear()
        self.attach_bar.pack_forget()

    # ---------- Голосовой ввод ----------
    def _set_mic_visual(self, state: str):
        self._mic_state = state
        if self.mic_btn is None:
            return
        if state == "recording":
            self.mic_btn._bg, self.mic_btn._hover = MIC_REC, MIC_REC_H
            label = "■"
        elif state == "transcribing":
            self.mic_btn._bg, self.mic_btn._hover = MIC_BUSY, MIC_BUSY
            label = "…"
        else:
            self.mic_btn._bg, self.mic_btn._hover = MIC_IDLE, MIC_IDLE_H
            label = "🎤"
        self.mic_btn._fg = "#ffffff" if state == "recording" else TEXT
        self.mic_btn.itemconfig(self.mic_btn._rect, fill=self.mic_btn._bg)
        self.mic_btn.itemconfig(self.mic_btn._text, text=label, fill=self.mic_btn._fg)

    def _toggle_mic(self):
        if self.is_waiting:
            return
        if self._mic_state == "recording":
            self._stop_mic()
        elif self._mic_state == "idle":
            self._start_mic()

    def _on_pick_mic_device(self, label: str):
        """Сменили устройство ввода в списке."""
        try:
            idx = int(label.split(":", 1)[0])
        except Exception:
            return
        self.mic_device = idx
        if self._wake is not None:
            was_on = self._wake.enabled
            self._wake.stop()
            self._wake = None
            self._set_wake_visual(False)
            if was_on:
                self._toggle_wake()
        self.status.config(text=f"Микрофон: {label}")

    def _start_mic(self):
        # ручная запись и wake-word не должны драться за микрофон
        if self._wake is not None and self._wake.enabled:
            self._wake.pause()
        try:
            self._recorder = voice.VoiceRecorder(device=self.mic_device)
            self._recorder.start()
        except Exception as e:
            self._recorder = None
            self._set_mic_visual("idle")
            messagebox.showerror(
                "Микрофон",
                f"Не удалось открыть микрофон.\n\nОшибка: {e}\n\n"
                "Проверь, что устройство ввода подключено и не занято другим приложением."
            )
            return

        self._mic_started_at = time.time()
        self._set_mic_visual("recording")
        self.status.config(text="Запись… кликни по кнопке ещё раз, чтобы остановить.")
        self._pump_mic_meter()

    def _pump_mic_meter(self):
        if self._mic_state != "recording" or self._recorder is None:
            return
        level = getattr(self._recorder, "level", 0.0)
        bars = min(12, int(level * 120))
        meter = "▮" * bars + "▯" * (12 - bars)
        secs = int(time.time() - getattr(self, "_mic_started_at", time.time()))
        self.status.config(text=f"● Запись {secs} с  {meter}   (клик по ■ — остановить)")
        self._mic_meter_job = self.after(100, self._pump_mic_meter)
    def _stop_mic(self):
        if self._mic_meter_job is not None:
            try:
                self.after_cancel(self._mic_meter_job)
            except Exception:
                pass
            self._mic_meter_job = None

        recorder, self._recorder = self._recorder, None
        self._set_mic_visual("transcribing")
        self.status.config(text="Распознаю речь…")

        threading.Thread(target=self._finish_mic, args=(recorder,), daemon=True).start()

    def _finish_mic(self, recorder):
        if self._wake is not None and self._wake.enabled:
            self._wake.resume()
        wav_path = None
        try:
            if recorder is not None:
                wav_path = recorder.stop()
        except Exception as e:
            self.after(0, lambda err=e: self._mic_failed(f"Не удалось сохранить запись: {err}"))
            return

        if wav_path is None:
            self.after(0, self._mic_nothing)
            return

        def _prog(msg: str):
            self.after(0, lambda m=msg: self.status.config(text=m) if self._mic_state == "transcribing" else None)

        try:
            text = voice.transcribe(wav_path, progress_cb=_prog)
        except Exception as e:
            self.after(0, lambda err=e: self._mic_failed(f"Ошибка распознавания: {err}"))
            return
        finally:
            try:
                Path(wav_path).unlink(missing_ok=True)
            except Exception:
                pass

        self.after(0, lambda t=text: self._mic_done(t))

    def _mic_done(self, text: str):
        self._set_mic_visual("idle")
        if not text.strip():
            self.status.config(text="Речь не распознана — попробуй ещё раз.")
            self.after(2500, lambda: self.status.config(text="") if self._mic_state == "idle" else None)
            return
        existing = self.input_text.get("1.0", "end").strip()
        self.input_text.delete("1.0", "end")
        self.input_text.insert("1.0", (existing + " " + text).strip() if existing else text)
        self.input_text.see("end")
        self.status.config(text="Распознано. Проверь текст и отправь.")
        self.after(3000, lambda: self.status.config(text="") if self._mic_state == "idle" and not self.is_waiting else None)

    def _mic_nothing(self):
        self._set_mic_visual("idle")
        self.status.config(text="Тишина в микрофоне — ничего не записал.")
        self.after(2500, lambda: self.status.config(text="") if self._mic_state == "idle" else None)

    def _wake_unrecognized(self):
        """Фраза записана, но распознать её не вышло — говорим об этом прямо."""
        self._set_mic_visual("idle")
        self.status.config(text="🎙 Запись есть, но разобрать не смог — скажи ещё раз громче.")
        self.after(4000, lambda: self.status.config(text="")
                   if self._mic_state in ("idle", "transcribing") else None)

    def _mic_failed(self, msg: str):
        self._set_mic_visual("idle")
        self.status.config(text="")
        messagebox.showerror("Микрофон", msg)

    # ---------- Wake-word («выдра») ----------
    def _toggle_wake(self):
        """Вкл/выкл фоновое прослушивание слова-триггера."""
        if self._wake is not None and self._wake.enabled:
            self._wake.stop()
            self._set_wake_visual(False)
            self.status.config(text="Wake-word выключен.")
            self.after(2000, lambda: self.status.config(text="")
                       if self._wake is None or not self._wake.enabled else None)
            return

        try:
            if self._wake is None:
                self._wake = voice.WakeWordListener(device=self.mic_device)
                self._wake.on_wake = lambda text: self.after(0, lambda: self._wake_triggered())
                self._wake.on_phrase = lambda path: self.after(0, lambda p=path: self._wake_phrase(p))
                self._wake.on_busy = lambda: self.after(0, self._wake_busy)
            else:
                self._wake.resume()
            self._wake.start()
        except Exception as e:
            self._wake = None
            self._set_wake_visual(False)
            messagebox.showerror("Wake-word", f"Не удалось запустить прослушивание.\n\nОшибка: {e}")
            return

        self._set_wake_visual(True)
        self.status.config(text="👂 Слушаю «выдру»…")

    def _set_wake_visual(self, on: bool):
        if self.wake_btn is None:
            return
        self.wake_btn._bg, self.wake_btn._hover = ("#2a3a2a", "#354a35") if on else ("#1e1e2c", "#1e1e2c")
        self.wake_btn._fg = ACCENT if on else TEXT_DIM
        self.wake_btn.itemconfig(self.wake_btn._rect, fill=self.wake_btn._bg)
        self.wake_btn.itemconfig(self.wake_btn._text, text="👂" if on else "👂", fill=self.wake_btn._fg)

    def _wake_triggered(self):
        """Услышали «выдру» — показываем, что пишем фразу."""
        if self._mic_state != "idle" or self.is_waiting:
            return
        self.status.config(text="🎙 Слушаю… (5 с тишины — и отправлю)")

    def _wake_phrase(self, wav_path):
        """Фраза записана до тишины: распознаём и отправляем."""
        if self._mic_state != "idle" or self.is_waiting:
            try:
                import os as _os
                _os.unlink(wav_path)
            except Exception:
                pass
            return
        self._set_mic_visual("transcribing")
        self.status.config(text="Распознаю…")
        threading.Thread(target=self._wake_finish, args=(wav_path,), daemon=True).start()

    def _wake_finish(self, wav_path):
        def _prog(msg: str):
            self.after(0, lambda m=msg: self.status.config(text=m)
                       if self._mic_state == "transcribing" else None)
        try:
            text = voice.transcribe(wav_path, progress_cb=_prog)
        except Exception as e:
            self.after(0, lambda err=e: self._mic_failed(f"Ошибка распознавания: {err}"))
            return
        finally:
            try:
                Path(wav_path).unlink(missing_ok=True)
            except Exception:
                pass

        if not text.strip():
            # звук был, но whisper ничего не разобрал — это НЕ «тишина в микрофоне»,
            # иначе пользователь не понимает, почему фраза пропала
            self.after(0, self._wake_unrecognized)
            return

        # «выдра» в начале фразы — это команда, а не текст сообщения: отрезаем
        cleaned = text.strip()
        low = cleaned.lower()
        root = voice.WAKE_ROOT
        if low.startswith(root):
            cleaned = cleaned[len(root):].lstrip(" ,.!?-—:").strip()
        if len(cleaned) < 2:
            self.after(0, self._mic_nothing)
            return

        self.after(0, lambda t=cleaned: self._wake_send(t))

    def _wake_send(self, text: str):
        """Кладём распознанное в поле ввода и отправляем — как будто набрал руками."""
        self._set_mic_visual("idle")
        existing = self.input_text.get("1.0", "end").strip()
        self.input_text.delete("1.0", "end")
        full = (existing + " " + text).strip() if existing else text
        self.input_text.insert("1.0", full)
        self.input_text.see("end")
        self.status.config(text=f"🎙 {text[:60]}")
        self._send()

    def _wake_busy(self):
        self.status.config(text="Микрофон занят — wake-word ждёт.")
        self.after(2500, lambda: self.status.config(text="")
                   if self._wake is not None and self._wake.enabled else None)

    # ---------- Отправка и ответ ----------
    def _on_enter(self, event):
        if event.state & 0x0001:
            return None
        self._send()
        return "break"

    def _send(self):
        if self.is_waiting:
            return
        text = self.input_text.get("1.0", "end").strip()
        files_to_process = list(self.attached_files)

        if not text and not files_to_process:
            return

        self.input_text.delete("1.0", "end")
        self._clear_attachments()

        file_names = [Path(p).name for p in files_to_process]
        display_text = text
        if file_names:
            display_text = f"📎 [{', '.join(file_names)}]\n{text}".strip()

        image_exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
        preview_urls = []
        for p in files_to_process:
            if Path(p).suffix.lower() in image_exts:
                try:
                    b64 = base64.b64encode(Path(p).read_bytes()).decode("utf-8")
                    preview_urls.append(f"data:image/png;base64,{b64}")
                except Exception:
                    pass

        now_str = datetime.now().strftime("%d/%m/%Y %H:%M")
        self._add_bubble("user", display_text, now_str,
                         images=preview_urls, raw_copy_text=text)

        self.is_waiting = True
        self.send_btn.set_enabled(False)
        self.attach_btn.set_enabled(False)
        self.status.config(text="Чтение файлов и отправка запроса…" if files_to_process else "AI печатает…")

        threading.Thread(
            target=self._process_and_request,
            args=(text, files_to_process, file_names),
            daemon=True
        ).start()

    def _process_and_request(self, text: str, file_paths: list[str], file_names: list[str]):
        try:
            attachment_text, image_urls = process_attachments(file_paths)

            self.history.add(
                "user",
                text,
                attachment_text=attachment_text,
                attachment_names=file_names,
                images=image_urls,
            )
            api_messages = self.history.to_api_messages()

            self.after(0, lambda: self.status.config(text="AI печатает…"))
            answer = request_ai(
                api_messages,
                confirm_cb=self._confirm_action,
                status_cb=lambda s: self.after(0, lambda txt=s: self.status.config(text=txt))
            )
        except Exception as e:
            self.after(0, lambda err=e: self._on_error(err))
            return
        self.after(0, lambda ans=answer: self._on_answer(ans))

    def _on_answer(self, answer: str):
        entry = self.history.add("AI", answer)
        self._add_bubble("AI", entry["message"], entry["time"],
                         raw_copy_text=entry["message"])
        self.is_waiting = False
        self.send_btn.set_enabled(True)
        self.attach_btn.set_enabled(True)
        self.status.config(text="")

    def _on_error(self, err: Exception):
        self.is_waiting = False
        self.send_btn.set_enabled(True)
        self.attach_btn.set_enabled(True)
        self.status.config(text="")
        messagebox.showerror("Ошибка", f"Не удалось получить ответ:\n{err}")

    def _new_chat(self):
        if self.is_waiting:
            return
        if self.history.messages and not messagebox.askyesno(
            "Новый чат", "Очистить историю текущего чата?"
        ):
            return
        self.history.clear()
        self._render_history()

    def _export(self):
        if not self.history.messages:
            messagebox.showinfo("Экспорт", "История пуста.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".json",
            filetypes=[("JSON", "*.json")],
            initialfile=f"chat_{datetime.now():%Y%m%d_%H%M%S}.json",
        )
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.history.messages, f, ensure_ascii=False, indent=2)
        messagebox.showinfo("Экспорт", f"Сохранено в:\n{path}")

    def _on_close(self):
        # Напоминание: state-файл давно не обновлялся — следующая сессия начнётся вслепую
        try:
            if self._wake is not None:
                self._wake.stop()
        except Exception:
            pass
        try:
            import otter_state
            if self.history.messages and not otter_state.is_fresh(10):
                if messagebox.askyesno(
                    "Состояние сессии",
                    "OTTER не обновлял .otter_state.md больше 10 минут.\n\n"
                    "Если сессия была содержательной — в следующий раз я начну\n"
                    "без контекста. Всё равно закрыть?",
                    parent=self,
                ) is False:
                    return
        except Exception:
            pass

        if self._mic_meter_job is not None:
            try:
                self.after_cancel(self._mic_meter_job)
            except Exception:
                pass
            self._mic_meter_job = None
        if self._recorder is not None:
            try:
                self._recorder.cancel()
            except Exception:
                pass
            self._recorder = None
        self.history.save()
        try:
            self._temp_dir.cleanup()
        except Exception:
            pass
        self.destroy()
