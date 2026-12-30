"""
Зрение OTTER: скриншоты рабочего стола и снимки веб-камеры.

ЖЁСТКОЕ ПРАВИЛО (контракт с пользователем):
  * Никаких фоновых снимков. Захват происходит ТОЛЬКО по явному запросу
    пользователя («посмотри на экран», «глянь в камеру») и ТОЛЬКО после
    подтверждения в диалоговом окне.
  * Ни один кадр не сохраняется на диск навсегда: файлы лежат во временной
    папке, которая удаляется при закрытии приложения.
"""

import base64
import io
from pathlib import Path

SCREEN_MAX_WIDTH = 1600   # ширина после ресайза, чтобы не жрать токены
WEBCAM_MAX_WIDTH = 1280


def _to_data_url(img) -> tuple[str, str]:
    """PIL.Image -> (data_url, краткая сводка)."""
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=70, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
    kb = len(buf.getvalue()) // 1024
    return f"data:image/jpeg;base64,{b64}", f"{img.width}x{img.height}, ~{kb} КБ"


def _resize(img, max_width: int):
    from PIL import Image

    if img.width <= max_width:
        return img
    ratio = max_width / img.width
    return img.resize(
        (max_width, int(img.height * ratio)),
        Image.Resampling.LANCZOS,
    )


def capture_screen(monitor: int = 0) -> tuple[str | None, str]:
    """
    Делает ОДИН снимок экрана. Возвращает (data_url | None, человекочитаемый отчёт).
    Ничего не пишет на диск.
    """
    try:
        from PIL import ImageGrab
    except ImportError:
        return None, "Ошибка: Pillow не установлен — скриншот невозможен."

    try:
        img = ImageGrab.grab(all_screens=True)
    except Exception as e:
        try:
            img = ImageGrab.grab()  # fallback: только основной монитор
        except Exception as e2:
            return None, f"Ошибка захвата экрана: {e2}"

    img = _resize(img.convert("RGB"), SCREEN_MAX_WIDTH)
    data_url, info = _to_data_url(img)
    return data_url, f"Снимок экрана {info}"


def capture_webcam(index: int = 0, warmup_frames: int = 12) -> tuple[str | None, str]:
    """
    Делает ОДИН кадр с веб-камеры. Возвращает (data_url | None, отчёт).

    warmup_frames — сколько первых кадров выбросить: камера после открытия
    несколько секунд выдаёт тёмные/шумные изображения, пока выставляет экспозицию.
    """
    try:
        import cv2
    except ImportError:
        return None, ("Ошибка: opencv-python не установлен. "
                      "Поставь: pip install opencv-python — без неё камера недоступна.")

    cap = None
    try:
        cap = cv2.VideoCapture(index, cv2.CAP_DSHOW if hasattr(cv2, "CAP_DSHOW") else 0)
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(index)  # второй шанс без DSHOW
        if not cap.isOpened():
            return None, f"Ошибка: не удалось открыть веб-камеру (индекс {index})."

        frame = None
        read_ok = False
        for _ in range(warmup_frames):
            read_ok, frame = cap.read()
            if not read_ok:
                break

        if not read_ok or frame is None:
            return None, "Ошибка: камера открылась, но кадр не прочитался."

        frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        from PIL import Image

        img = Image.fromarray(frame_rgb)
        img = _resize(img, WEBCAM_MAX_WIDTH)
        data_url, info = _to_data_url(img)
        return data_url, f"Кадр с веб-камеры {info}"
    except Exception as e:
        return None, f"Ошибка захвата веб-камеры: {e}"
    finally:
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass


def save_frame_temp(data_url: str, folder: Path, name: str) -> str | None:
    """Складывает data_url во временный файл — чтобы GUI мог показать превью."""
    try:
        _, b64 = data_url.split(",", 1)
        path = Path(folder) / name
        path.write_bytes(base64.b64decode(b64))
        return str(path)
    except Exception:
        return None
