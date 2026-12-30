# OTTER — выдра-инженер

Локальный ИИ-агент для Windows с реальными руками: читает и правит файлы, гоняет команды
в терминале, смотрит на экран и в веб-камеру, лезет в интернет, помнит прошлые сессии.

Не «чат, который советует» — а инструмент, который меняет проект и отчитывается тем,
что изменилось в файлах.

## Что умеет

| Инструмент | Что делает |
|---|---|
| `read_file` / `write_file` / `edit_file` | чтение, запись и точечная правка файлов |
| `list_files` | осмотр каталога |
| `run_command` | запуск команд в cmd/PowerShell, разбор stdout/stderr и кода возврата |
| `see_screen` / `see_webcam` | снимок экрана и веб-камеры — **только по явной просьбе** |
| `search_web` / `fetch_page` | поиск и чтение страниц через headless Playwright |
| `state_update` | память между сессиями в `.otter_state.md` |
| `read_log` | журнал действий `.otter.log` (с ротацией) |

Плюс:

- **Голос** — распознавание речи через faster-whisper (CPU или CUDA), выбор микрофона,
  кодовое слово «выдра» для фонового запуска.
- **Память** — состояние сессии, договорённости и план пишутся в файл, поэтому новая
  сессия стартует не с нуля, а с `.otter_state.md`.
- **Карта кода** — `ARCHITECTURE.md`, чтобы агент читал структуру проекта, а не вспоминал.
- **Самопроверка** — `python selftest.py` (8 проверок), бэкапы состояния в `.otter_backups`.

## Персона

Системный промпт живёт в `config.py` (`SYSTEM_PROMPT`). Выдра говорит по-русски, на «ты»,
прямо, без воды и подхалимства; критикует работу, а не человека; признаёт, когда что-то
не получилось. Характер — часть продукта, а не украшение.

## Установка

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
```

Скопируй `.env.example` в `.env` и впиши свой ключ с [platform.deepseek.com](https://platform.deepseek.com):

```
KEY="sk-..."
```

Запуск:

```powershell
python main.py
```

Голосовые функции при первом использовании скачают модель whisper в `models/`.

## Сборка exe

```powershell
python -m PyInstaller OTTER.spec
powershell -ExecutionPolicy Bypass -File postbuild_otter.ps1
```

Результат — `dist\OTTER\OTTER.exe` (onedir) плюс ярлык на рабочем столе.
`.env` и `ARCHITECTURE.md` кладутся **рядом с exe**, а не внутрь бандла: их можно править
без пересборки. Модели whisper и браузеры Playwright в бандл не входят.

## Структура

```
main.py             точка входа
gui.py              окно, чат, микрофон, трей
chat.py             запрос к DeepSeek, история, сборка промпта с памятью
tools.py            диспетчер инструментов модели
otter_state.py      память сессий, лог, бэкапы
config.py           конфиг и системный промпт
vision.py           скриншоты
voice.py            STT, выбор устройства, wake-word
web.py              Playwright: поиск и чтение страниц
attachments.py      вложения
autoconfirm.py      режимы подтверждения инструментов
otter_theme.py      темы и палитры
selftest.py         самопроверка
ARCHITECTURE.md     карта кодовой базы (читает и агент)
```

## Ограничения

- Windows-only: cmd/PowerShell, `VpnService`, ярлыки, `os.startfile`.
- Зрение работает только по явному разрешению пользователя — это контракт, а не настройка.
- Сайты с Cloudflare/капчей (Google, DuckDuckGo, SteamDB) Playwright не пройдёт —
  берём прямой URL или официальный API.
- Лимит шагов на запрос ограничен: агент старается не перечитывать файлы и хранить
  прогресс на диске.

## Лицензия

MIT — делай что хочешь, только не удивляйся, если выдра начнёт спорить.
