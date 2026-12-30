import json
from datetime import datetime
from pathlib import Path
import requests
from config import AGENT_NAME, HEADERS, HISTORY_FILE, MODEL, REQUEST_TIMEOUT, SYSTEM_PROMPT, URL
from tools import TOOLS_SCHEMA, execute_tool

def _system_prompt_with_memory() -> str:
    """Системный промпт + напоминание из .otter_state.md (если файл не пуст)."""
    try:
        import otter_state
        extra = otter_state.state_for_prompt()
        arch = ""
        try:
            from config import BASE_DIR
            p = BASE_DIR / "ARCHITECTURE.md"
            if p.exists():
                arch = "\n\nКАРТА КОДОВОЙ БАЗЫ (файл ARCHITECTURE.md, читай вместо воспоминаний):\n" + p.read_text(encoding="utf-8")
        except Exception:
            arch = ""
        return SYSTEM_PROMPT + extra + arch
    except Exception:
        return SYSTEM_PROMPT


class ChatHistory:
    """Хранит сообщения и синхронизирует их с JSON-файлом."""

    def __init__(self, path: Path = HISTORY_FILE):
        self.path = path
        self.messages: list[dict] = []
        self._load()

    def _load(self):
        if self.path.exists():
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        self.messages = data
            except (json.JSONDecodeError, OSError):
                self.messages = []

    def save(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.messages, f, ensure_ascii=False, indent=2)

    def add(
        self,
        role: str,
        message: str,
        attachment_text: str = "",
        attachment_names: list[str] = None,
        images: list[str] = None,
    ) -> dict:
        entry = {
            "role": role,
            "message": message,
            "attachment_text": attachment_text,
            "attachment_names": attachment_names or [],
            "images": images or [],
            "time": datetime.now().strftime("%d/%m/%Y %H:%M"),
        }
        self.messages.append(entry)
        self.save()
        return entry

    def clear(self):
        self.messages.clear()
        self.save()

    def to_api_messages(self) -> list[dict]:
        """Формирует сообщения для API. Картинки отправляются только в последнем запросе."""
        api_msgs = [{"role": "system", "content": _system_prompt_with_memory()}]
        last_idx = len(self.messages) - 1

        for idx, m in enumerate(self.messages):
            api_role = "assistant" if m["role"] == "AI" else "user"
            full_text = m["message"]
            if m.get("attachment_text"):
                full_text = f"{full_text}\n{m['attachment_text']}".strip()

            imgs = m.get("images", [])
            # Прикрепляем Base64-картинки только к самому свежему сообщению
            if imgs and api_role == "user" and idx == last_idx:
                content_parts = []
                if full_text:
                    content_parts.append({"type": "text", "text": full_text})
                for img_url in imgs:
                    content_parts.append({
                        "type": "image_url",
                        "image_url": {"url": img_url}
                    })
                api_msgs.append({"role": api_role, "content": content_parts})
            else:
                if imgs and api_role == "user":
                    full_text = f"[Пользователь ранее прикреплял изображение]\n{full_text}".strip()
                api_msgs.append({"role": api_role, "content": full_text})
        return api_msgs


def _describe_http_error(resp: requests.Response) -> str:
    """Превращает ответ с ошибкой в человеческую фразу, а не в стектрейс."""
    code = resp.status_code
    try:
        body = resp.json().get("error", {})
        detail = body.get("message") or resp.text[:300]
    except Exception:
        detail = resp.text[:300]

    hints = {
        400: "Некорректный запрос. Проверь имя модели и размер контекста.",
        401: "Ключ не принят. Проверь KEY в .env — возможно, он отозван или скопирован с лишними символами.",
        402: "На аккаунте закончились средства. Нужно пополнить баланс.",
        403: "Доступ запрещён. Ключ без нужных прав, либо IP/регион заблокирован, либо ключ не от этого провайдера.",
        404: "URL модели не найден. Проверь URL и MODEL в config.py.",
        422: "API не понял параметры запроса. Обычно это слишком большой контекст или битая структура messages.",
        429: "Слишком много запросов. Подожди немного и повтори.",
    }
    hint = hints.get(code, "Сервер вернул ошибку." if code < 500 else "Проблема на стороне API — повтори позже.")
    return f"API вернул HTTP {code}. {hint}\n\nОтвет сервера: {detail}"


def _attach_images_to_last_user(messages: list[dict], image_urls: list[str]) -> None:
    """
    DeepSeek принимает изображения ТОЛЬКО в user-сообщении. Tool-ответы —
    это role=tool, картинку туда не приклеить. Поэтому найденный кадр
    добавляем в контент последнего сообщения пользователя.
    """
    if not image_urls:
        return
    for idx in range(len(messages) - 1, -1, -1):
        m = messages[idx]
        if m.get("role") != "user":
            continue
        content = m.get("content")
        if isinstance(content, list):
            parts = list(content)
        else:
            parts = []
            if content:
                parts.append({"type": "text", "text": str(content)})
        for url in image_urls:
            parts.append({"type": "image_url", "image_url": {"url": url}})
        messages[idx] = {**m, "content": parts}
        return


def request_ai(api_messages: list[dict], max_steps: int = 999, confirm_cb=None, status_cb=None) -> str:
    messages = list(api_messages)
    actions_log = []
    pending_images: list[str] = []   # кадры от see_screen / see_webcam

    for step in range(max_steps):
        if status_cb:
            status_cb(f"{AGENT_NAME} думает (шаг {step + 1})…")

        # Картинку от зрения приклеиваем только к текущему запросу
        request_messages = list(messages)
        if pending_images:
            _attach_images_to_last_user(request_messages, pending_images)
            pending_images = []

        payload = {
            "model": MODEL,
            "messages": request_messages,
            "tools": TOOLS_SCHEMA,
            "tool_choice": "auto",
        }
        try:
            response = requests.post(URL, headers=HEADERS, json=payload, timeout=REQUEST_TIMEOUT)
        except requests.exceptions.Timeout:
            return f"Не дождался ответа от API за {REQUEST_TIMEOUT} сек. Сеть медленная или запрос слишком тяжёлый — попробуй ещё раз."
        except requests.exceptions.ConnectionError as e:
            return ("Не достучался до api.deepseek.com. Проверь интернет, VPN/прокси и что домен не блокируется.\n\n"
                    f"Технически: {type(e).__name__}")
        except requests.RequestException as e:
            return f"Сетевой сбой при запросе к API: {type(e).__name__}: {e}"

        if response.status_code >= 400:
            return _describe_http_error(response)

        try:
            msg = response.json()["choices"][0]["message"]
        except (ValueError, KeyError, IndexError):
            return f"API ответил, но структура неожиданная:\n{response.text[:400]}"


        tool_calls = msg.get("tool_calls")
        if not tool_calls:
            final_text = msg.get("content") or ""
            if actions_log:
                log_str = "\n".join(actions_log)
                return f"🛠 Выполненные действия:\n{log_str}\n\n{final_text}".strip()
            return final_text

        messages.append(msg)

        for tc in tool_calls:
            func_name = tc["function"]["name"]
            func_args = tc["function"]["arguments"]
            if status_cb:
                status_cb(f"Выполняю инструмент: {func_name}…")
            result = execute_tool(func_name, func_args, confirm_cb=confirm_cb)

            # Инструменты зрения возвращают (текст, картинку)
            if isinstance(result, tuple):
                text_part, image_url = result
                result = text_part
                if image_url:
                    pending_images.append(image_url)

            short_res = result.splitlines()[0] if result else "OK"
            actions_log.append(f"• {func_name} → {short_res}")

            messages.append({
                "role": "tool",
                "tool_call_id": tc["id"],
                "content": result,
            })

    done = "\n".join(actions_log) if actions_log else "• ничего не успел"
    return (f"Упёрся в лимит шагов ({max_steps}) — задача не докручена до конца.\n"
            f"Вот что успел:\n{done}\n\n"
            f"Скажи «продолжай», и я пойду дальше с этого места.")