# OTTER — карта кодовой базы

> Файл для агента, а не для человека. Читается в начале сессии вместе с `.otter_state.md`.
> Смысл: не вспоминать, что где лежит, а читать. Обновляется после каждой правки кода.
> Последнее обновление: 2026-12-29

## Точка входа и цикл

- `main.py` → `main()` — запуск приложения (GUI).
- `gui.py` → `ChatApp` — окно, чат, кнопки, микрофон. В конце `__init__` вешается `_startup_selftest()` через `after(60)`.
- `chat.py` → `request_ai()` — запрос к DeepSeek; `ChatHistory` — история; `_system_prompt_with_memory()` — сборка промпта (**prompt = config.SYSTEM_PROMPT + state_for_prompt()**).
- `tools.py` → `execute_tool()` — диспетчер инструментов, вызываемых моделью.

## Инструменты модели (tools.py)

Имена в описании для модели: `write_file`, `read_file`, `edit_file`, `list_files`,
`see_screen`, `see_webcam`, `fetch_page`, `search_web`, `run_command`,
`state_update`, `read_log`.
Реализации: `_write_file`, `_read_file`, `_edit_file`, `_list_files`, `_see_screen`,
`_see_webcam`, `_fetch_page`, `_search_web`, `_run_command`, `_state_update`, `_read_log`.
Плюс вспомогательные: `_ask_user`, `_summarize_args`.
Список описаний лежит в `tools.py` как список словарей с полем `name` — при добавлении
инструмента править и описание, и `execute_tool`.

## Память и логи — otter_state.py

- `read_state` / `write_state` / `update_state` — `.otter_state.md` (разделы:
  «Сделано», «В работе», «Осталось», «Договорённости»; `_normalize_section` понимает русские и английские имена).
- `state_for_prompt()` — блок памяти, который вклеивается в системный промпт. **Источник правды для промпта.**
- `is_fresh`, `state_exists` — проверки для selftest.
- `log_action()` — запись в `.otter.log` (**ротация уже есть**: `LOG_MAX_BYTES = 512 КБ` → `.otter.log.1`, старый `.1` удаляется).
- `read_log()` — хвост лога.
- `backup_before_write` / `list_backups` — бэкапы в `.otter_backups`.

## Конфиг — config.py

Верхний регистр, всё в одном месте: `AGENT_NAME`, `AGENT_MOTTO`, `AGENT_TAGLINE`,
`BASE_DIR`, `HISTORY_FILE`, `KEY`, `MODEL`, `URL`, `REQUEST_TIMEOUT`, `HEADERS`,
`SYSTEM_PROMPT`.
**Важно:** формат ответа («5-10 предложений») и прочие правила поведения живут в `SYSTEM_PROMPT`
в `config.py`, а НЕ в `.otter_state.md`. Правка `.otter_state.md` не меняет промпт, если строки
не в state — проверять `selftest.py`.
Ключ API в `.env` (читается `config.py`), не в коде.

## Восприятие

- `vision.py` → `capture_screen()`, `capture_webcam()`, `_resize()`, `save_frame_temp()` — кадры.
- `voice.py` → `get_model()`, `warmup()`, `VoiceRecorder`, `transcribe()`, `input_devices()`, `backend_info()` — STT (whisper, выбор backend CPU/CUDA, `_pick_backend`, `_fail_to_cpu`).
  **Порог тишины:** `SILENCE_RMS = 0.0001` (был 0.005 — тихие MME-микрофоны вроде RS323 отдают RMS 0.0002-0.0006, и любая их запись считалась тишиной → «Тишина в микрофоне» в GUI). `VoiceRecorder.last_rms` хранит RMS последней записи — по нему диагностировать «микрофон слишком тихий».
  **Выбор устройства:** `VoiceRecorder(device=N)` и `WakeWordListener(device=N)`; в `gui.py` есть `OptionMenu` (`_mic_dev_box`) со списком `voice.input_devices()`, выбор → `_on_pick_mic_device` (пересоздаёт wake-листенер), выбранный индекс в `self.mic_device`.
- `voice.py` → `WakeWordListener` — фоновое прослушивание слова «выдра» (`WAKE_ROOT="выдр"`, окно 2 с через tiny-модель, VAD по RMS), затем запись фразы до `SILENCE_SEC=5` с тишины и колбэк `on_phrase(wav)`. Методы: `start/stop/pause/resume`, колбэки `on_wake/on_phrase/on_busy`.
  **Важно:** `pause()` вызывается в `gui._start_mic` и `resume()` в `gui._finish_mic` — иначе ручная запись и wake-word дерутся за микрофон. Кнопка «👂» в `gui.py` → `_toggle_wake`, отправка фразы → `_wake_send` (кладёт текст в поле и жмёт `_send`).
- `web.py` → `fetch_page()`, `search()` — Playwright headless, `_run`, `_fetch_async`, `_search_async`, `_clean`.

## Прочее

- `attachments.py` → `process_attachments()` — вложения.
- `autoconfirm.py` → `should_ask()`, `next_mode()` — режимы подтверждения инструментов.
- `otter_theme.py` → `mode_colors()`, `theme_colors()`, `apply_theme()`, `apply_palette()`, `is_dark()`.
- `install_autostart.py` → `create_shortcut()`, `read_shortcut()`, `remove_shortcut()`, `main()`.
- `selftest.py` → `main()`, `check()` — самопроверка, **8 проверок**: state→промпт, roundtrip update_state, маркер памяти, отсутствие старой формулировки «2-4 предложения», новый формат, лог, бэкапы, наличие `.otter_state.md`. Запуск: `python selftest.py`, код 0 = ок.
- `calc.py`, `test_wrap.py` — артефакты обучения/тестов, в рантайме не участвуют.
- `.otter_state.md` — память сессий (правит агент через `state_update`).
- `otter.md` — записка для будущих агентов.
- `.otter.log` — журнал действий.
- `.otter_backups` — бэкапы state.

## Сборка в .exe (PyInstaller)

- `otter.spec` — spec для `--onedir`: `console=False`, `collect_all` для
  `faster_whisper`, `ctranslate2`, `playwright`, `sounddevice`, `soundfile`;
  исключены `torch`, `scipy`, `matplotlib` (не используются).
- **Собирать ТОЛЬКО из `.venv`**: глобальный Python 3.11 без зависимостей даёт
  пустую оболочку на 27 МБ, exe падает на первом импорте.
  Команда: `.venv\Scripts\python.exe -m PyInstaller --noconfirm otter.spec`
- `postbuild_otter.ps1` — кладёт рядом с exe `.env`, `ARCHITECTURE.md`,
  `.otter_state.md`, `VPN_README.md`, `vpn_on.ps1`, `vpn_off.ps1`, `xray\`,
  создаёт пустую `.otter_backups` и ярлык `OTTER.lnk` на рабочем столе.
  **ASCII-only**: PowerShell 5.1 без BOM ломает UTF-8 кириллицу.
- Результат: `dist\OTTER\` (~541 МБ). Запуск: `dist\OTTER\OTTER.exe`.
- Почему файлы рядом, а не в `_internal`: `config.py` ищет `.env` в
  `sys.executable.parent`, `chat.py` читает `BASE_DIR/ARCHITECTURE.md`,
  `vpn_on.ps1` запускает `$PSScriptRoot\xray\xray.exe`. Бандлить их внутрь
  нельзя — пути поедут.
- `voice.py:app_dir()` и `config.py:BASE_DIR` уже учитывают `sys.frozen`,
  `otter_state.py` берёт `BASE_DIR` из конфига. `install_autostart.py:SCRIPT_DIR`
  по-прежнему от `__file__` — в exe-режиме это `_internal`, не критично, но
  при работе с автозапуском из exe — проверять.
- **Грабли сборки:** `PYTHONUTF8=1` в cmd через `set VAR=1 &&` даёт пробел в
  значении → `Fatal Python error: invalid PYTHONUTF8`. Использовать `chcp 65001`.
  Докстринг `.spec` — обязательно `r"""..."""` (в комментариях встречается
  `\x` из путей вида `\xray`, обычная строка падает на SyntaxError).

## Правила при правках

1. Сначала `read_file`, потом `edit_file` — точечно, не перезаписывать целиком.
2. Числа в отчёте пользователю (размеры, число проверок, код возврата) брать из вывода инструмента, а не из памяти.
3. `edit_file` возвращает «успешно» без подробностей — если нужна уверенность, смотреть через grep/python, а не полным `read_file`.
4. После изменения кода — `python selftest.py` и обновить этот файл, если поменялись имена/файлы.
5. Любая новая функция/модуль — дописать в соответствующую секцию здесь, одной строкой.
