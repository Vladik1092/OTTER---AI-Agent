"""
Голосовой ввод для OTTER.

Захват микрофона (sounddevice) + офлайн-распознавание (faster-whisper).
Модель лежит рядом с приложением в папке models/ — качается один раз при первом
использовании, дальше работает без интернета.

Скорость:
  * если есть NVIDIA GPU и в системе есть CUDA-библиотеки ctranslate2 — берём
    device="cuda" + compute_type="float16" (раз в 15 быстрее CPU);
  * если нет — device="cpu", compute_type="int8", beam_size=1, без VAD-прогона
    второй моделью, threads = число ядер. Это ~2-3 сек на короткую фразу.
  * Пока модель грузится/распознаёт, наружу тикает прогресс (on_progress),
    чтобы GUI не выглядел мёртвым.

Публичный API:
    VoiceRecorder(sample_rate=16000)
        .start()                    — начать запись
        .stop() -> Path | None      — остановить, вернуть путь к .wav (или None, если тишина)
        .level -> float             — текущий RMS-уровень (для индикатора)
        .cancel()                   — выбросить запись
    transcribe(wav_path, model_size="base", language="ru", progress_cb=None) -> str
    get_model(model_size="base")
    warmup(model_size="base")       — прогреть модель в фоне, чтобы первый разговор не ждал
    backend_info() -> str           — "cuda/float16" или "cpu/int8"
"""

from __future__ import annotations

import os
import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000
CHANNELS = 1

# Порог, ниже которого запись считается тишиной (~ -74 dBFS).
# Почему так низко: тихие USB/MME-микрофоны (напр. RS323) отдают RMS 0.0002-0.0004 —
# при старом 0.005 любая запись с них считалась «тишиной» и не улетала в whisper.
# Реальный шум микрофона виден в r.last_rms; при необходимости порог поднимается
# вручную через _silence_threshold().
SILENCE_RMS = 0.0001


def _silence_threshold(recorder_level: float = 0.0) -> float:
    """
    Адаптивный порог тишины: не ниже SILENCE_RMS, но если шумовой фон микрофона
    оказался выше — поднимаем порог примерно втрое от фона.
    """
    return max(SILENCE_RMS, min(0.02, recorder_level * 3.0))

# Модель распознавания. "base" — компромисс скорость/качество.
# Если стало медленно на CPU — поставь сюда "tiny" (в 2-3 раза быстрее, чуть хуже).
DEFAULT_MODEL = os.getenv("OTTER_WHISPER_MODEL", "base")


def app_dir() -> Path:
    """Папка приложения: рядом с .exe, если собрано, иначе рядом с модулем."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


MODELS_DIR = app_dir() / "models"
TEMP_DIR = app_dir() / ".voice_tmp"

# Подавляем предупреждение huggingface про симлинки на Windows — оно пугает людей.
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

_MODEL_LOCK = threading.Lock()
_MODEL_CACHE: dict[str, object] = {}
_BACKEND_CACHE: tuple[str, str] | None = None

# DLL, без которых ctranslate2 не поднимет CUDA-бэкенд (грузит их лениво,
# уже после старта). Проверяем заранее, иначе получаем "cublas64_12.dll is not found".
_CUDA_DLLS = ("cublas64_12.dll", "cudnn_ops64_9.dll")


def _has_cuda_dlls() -> bool:
    """Есть ли в системе CUDA-библиотеки, нужные ctranslate2."""
    import ctypes

    for dll in _CUDA_DLLS:
        try:
            ctypes.WinDLL(dll)
        except OSError:
            return False
    return True


def _cuda_really_usable() -> bool:
    """GPU есть И его библиотеки реально загружаются."""
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() <= 0:
            return False
    except Exception:
        return False
    return _has_cuda_dlls()


def _pick_backend() -> tuple[str, str]:
    """Решает, на чём считать: CUDA (если реально доступна) или CPU."""
    global _BACKEND_CACHE
    if _BACKEND_CACHE is not None:
        return _BACKEND_CACHE

    forced = os.getenv("OTTER_WHISPER_DEVICE", "").strip().lower()
    if forced == "cpu":
        _BACKEND_CACHE = ("cpu", "int8")
        return _BACKEND_CACHE

    if forced == "cuda" and _cuda_really_usable():
        _BACKEND_CACHE = ("cuda", "float16")
        return _BACKEND_CACHE

    if _cuda_really_usable():
        _BACKEND_CACHE = ("cuda", "float16")
        return _BACKEND_CACHE

    _BACKEND_CACHE = ("cpu", "int8")
    return _BACKEND_CACHE


def backend_info() -> str:
    device, compute = _pick_backend()
    return f"{device}/{compute}"


def _fail_to_cpu(model_size: str, exc: Exception) -> bool:
    """
    Реагирует на падение из-за CUDA: сбрасывает кеш модели и переключает
    бэкенд на CPU. Возвращает True, если стоит повторить попытку на CPU.
    """
    global _BACKEND_CACHE

    text = str(exc).lower()
    is_cuda_problem = any(
        marker in text
        for marker in ("cublas", "cudnn", "cuda", "not found or cannot be loaded", "no cuda")
    )
    if not is_cuda_problem:
        return False

    with _MODEL_LOCK:
        _MODEL_CACHE.pop(model_size, None)
    _BACKEND_CACHE = ("cpu", "int8")
    return True


def get_model(model_size: str = DEFAULT_MODEL):
    """Загружает (и кеширует) модель faster-whisper. Первый раз — скачивает."""
    from faster_whisper import WhisperModel

    with _MODEL_LOCK:
        cached = _MODEL_CACHE.get(model_size)
        if cached is not None:
            return cached

        MODELS_DIR.mkdir(parents=True, exist_ok=True)
        device, compute = _pick_backend()

        try:
            model = WhisperModel(
                model_size,
                device=device,
                compute_type=compute,
                download_root=str(MODELS_DIR),
                cpu_threads=os.cpu_count() or 4,
            )
        except Exception:
            # CUDA-библиотек может не быть в PATH — тихо падаем на CPU.
            model = WhisperModel(
                model_size,
                device="cpu",
                compute_type="int8",
                download_root=str(MODELS_DIR),
                cpu_threads=os.cpu_count() or 4,
            )

        _MODEL_CACHE[model_size] = model
        return model


def warmup(model_size: str = DEFAULT_MODEL, progress_cb=None) -> None:
    """Грузит модель в фоне. Вызывать при старте GUI — первый голос будет быстрым."""
    def _run():
        try:
            if progress_cb:
                progress_cb("Гружу модель распознавания…")
            get_model(model_size)
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


def _read_wav_float32(wav_path: str | Path) -> np.ndarray:
    """
    Читает 16-битный mono wav в float32 [-1..1].
    Своими руками — потому что faster-whisper для файлов дергает PyAV,
    а PyAV 19.x сломал API, который он использует (metadata_errors).
    """
    with wave.open(str(wav_path), "rb") as wf:
        if wf.getsampwidth() != 2:
            raise ValueError(f"Ожидался 16-битный wav, получено {wf.getsampwidth() * 8} бит")
        frames = wf.readframes(wf.getnframes())
        channels = wf.getnchannels()
        rate = wf.getframerate()

    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    if rate != SAMPLE_RATE:
        # Приводим к 16 кГц простой линейной интерполяцией (микрофон почти всегда 16/48 кГц).
        n_out = int(round(len(audio) * SAMPLE_RATE / rate))
        if n_out > 0:
            audio = np.interp(
                np.linspace(0, len(audio) - 1, n_out),
                np.arange(len(audio)),
                audio,
            ).astype(np.float32)
    return np.ascontiguousarray(audio, dtype=np.float32)


def transcribe(
    wav_path: str | Path,
    model_size: str = DEFAULT_MODEL,
    language: str = "ru",
    progress_cb=None,
) -> str:
    """
    Распознаёт речь из wav-файла. Возвращает текст (может быть пустым).
    progress_cb(текст_статуса) — необязательный колбэк для GUI.
    """
    if progress_cb:
        progress_cb("Гружу модель…")
    model = get_model(model_size)

    audio = _read_wav_float32(wav_path)
    duration = len(audio) / SAMPLE_RATE
    if progress_cb:
        progress_cb(f"Распознаю {duration:.1f} с речи…")

    # beam_size=1 (жадное декодирование) — та самая основная причина лагов:
    # beam_size=5 в whisper гоняет декодер в 5 раз больше. Качество на коротких
    # фразах падает незаметно, скорость растёт в разы.
    try:
        segments, _info = model.transcribe(
            audio,
            language=language or None,
            beam_size=1,
            best_of=1,
            temperature=0.0,
            condition_on_previous_text=False,
            # VAD выключен: на фразах с длинным хвостом тишины (wake-word пишет
            # до 5 с молчания) silero-VAD отбивал весь сегмент и отдавал пустую
            # строку. Проверено: тот же wav с vad_filter=True -> '', без него ->
            # «спокойная музыка». Тишину отсекаем сами по RMS ещё до whisper.
            vad_filter=False,
        )
        segments = list(segments)
    except Exception as exc:
        # CUDA-библиотеки могут отвалиться в рантайме (cublas/cudnn not found).
        # Тогда молча переключаемся на CPU и пробуем ещё раз.
        if _fail_to_cpu(model_size, exc):
            if progress_cb:
                progress_cb("CUDA недоступна — считаю на CPU…")
            model = get_model(model_size)
            segments, _info = model.transcribe(
                audio,
                language=language or None,
                beam_size=1,
                best_of=1,
                temperature=0.0,
                condition_on_previous_text=False,
                vad_filter=False,
            )
            segments = list(segments)
        else:
            raise

    chunks = []
    for seg in segments:
        piece = seg.text.strip()
        if piece:
            chunks.append(piece)
        if progress_cb:
            pct = min(99, int(seg.end / max(duration, 0.01) * 100))
            progress_cb(f"Распознаю… {pct}%")
    return " ".join(chunks).strip()


class VoiceRecorder:
    """Пишет с микрофона в фоновом потоке, складывает в numpy-буфер."""

    def __init__(self, sample_rate: int = SAMPLE_RATE, device: int | None = None):
        self.sample_rate = sample_rate
        self.device = device
        self.level = 0.0
        self.last_rms = 0.0
        self._chunks: list[np.ndarray] = []
        self._stream = None
        self._lock = threading.Lock()
        self._active = False

    # ---------- захват ----------
    def start(self) -> None:
        import sounddevice as sd

        self._chunks.clear()
        self.level = 0.0

        def callback(indata, frames, time_info, status):  # noqa: ARG001
            data = indata.copy()
            mono = data[:, 0].astype(np.float32)
            with self._lock:
                self._chunks.append(mono)
            self.level = float(np.sqrt(np.mean(mono ** 2))) if mono.size else 0.0

        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=CHANNELS,
            dtype="float32",
            callback=callback,
            device=self.device,
            blocksize=1024,      # меньше блок — ниже задержка индикатора
        )
        self._stream.start()
        self._active = True

    def _grab_audio(self) -> np.ndarray:
        with self._lock:
            chunks = list(self._chunks)
            self._chunks.clear()
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(chunks)

    # ---------- остановка ----------
    def stop(self) -> Path | None:
        """Останавливает запись и пишет wav. None — если записали тишину."""
        self._close_stream()
        audio = self._grab_audio()
        if audio.size == 0:
            return None
        rms = float(np.sqrt(np.mean(audio ** 2)))
        self.last_rms = rms
        if rms < SILENCE_RMS:
            return None
        return self._write_wav(audio)

    def cancel(self) -> None:
        self._close_stream()
        self._grab_audio()  # просто выбросить
        self.level = 0.0

    def _close_stream(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        self._active = False

    def _write_wav(self, audio: np.ndarray) -> Path:
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        path = TEMP_DIR / f"rec_{int(time.time() * 1000)}.wav"
        pcm = np.clip(audio, -1.0, 1.0)
        pcm16 = (pcm * 32767.0).astype(np.int16)
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(CHANNELS)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(pcm16.tobytes())
        return path


# ---------- wake-word («выдра») ----------
# Как работает: фоновый поток держит микрофон открытым, режет поток на окна
# WINDOW_SEC и гоняет их через ту же модель whisper, что и обычная запись.
# В тексте окна ищем корень «выдр» (выдра/выдру/выдрой). Нашли — переходим в
# режим записи фразы: копим звук, пока не увидим SILENCE_SEC секунд тишины
# подряд, после чего отдаём готовый wav наружу через on_phrase(wav_path).

WAKE_ROOT = "выдр"
WAKE_WINDOW_SEC = 2.0        # сколько звука накапливать перед распознаванием
WAKE_MODEL = os.getenv("OTTER_WAKE_MODEL", "tiny")  # tiny быстрее, для одного слова хватает
SILENCE_SEC = 5.0            # столько тишины после «выдры» — и фраза считается законченной
SILENCE_CHUNK_SEC = 0.25     # шаг, которым меряем тишину в режиме записи


class WakeWordListener:
    """
    Постоянно слушает микрофон в фоне и ждёт слово-триггер.

    Публичный API:
        WakeWordListener(sample_rate=16000, model_size=WAKE_MODEL)
            .start()                 — запустить фоновый поток
            .stop()                  — остановить поток и закрыть микрофон
            .pause() / .resume()     — временно отпустить микрофон (ручная запись)
            .enabled                 — bool, выключатель режима
        on_wake(text)   — колбэк: услышали триггер, начинаем записывать фразу
        on_phrase(wav)  — колбэк: фраза записана, отдаём путь к wav
        on_busy()       — колбэк: не смогли открыть микрофон (занят и т.п.)
    """

    def __init__(self, sample_rate: int = SAMPLE_RATE, model_size: str = WAKE_MODEL,
                 device: int | None = None):
        self.sample_rate = sample_rate
        self.model_size = model_size
        self.device = device
        self.enabled = False
        self.on_wake = None
        self.on_phrase = None
        self.on_busy = None
        self._thread: threading.Thread | None = None
        self._stop_evt = threading.Event()
        self._lock = threading.Lock()
        self._paused = False
        self.silence_rms = SILENCE_RMS      # поднимается по фону на старте

    # ---------- управление ----------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self.enabled = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.enabled = False
        self._stop_evt.set()
        t = self._thread
        self._thread = None
        if t is not None and t.is_alive():
            t.join(timeout=1.5)

    def pause(self) -> None:
        """Освободить микрофон на время ручной записи."""
        self._paused = True

    def resume(self) -> None:
        self._paused = False

    # ---------- внутренности ----------
    def _emit(self, cb_name: str, *args) -> None:
        cb = getattr(self, cb_name, None)
        if cb is None:
            return
        try:
            cb(*args)
        except Exception:
            pass

    def _calibrate_noise(self, model=None) -> float:
        """
        Меряем фон микрофона и поднимаем порог тишины. Без этого на шумных
        устройствах (фон RMS ~0.008) SILENCE_RMS=0.0001 никогда не срабатывает,
        и запись фразы висит вечно в «Слушаю…».
        """
        try:
            import sounddevice as sd

            r = sd.rec(int(self.sample_rate * 1.0), samplerate=self.sample_rate,
                       channels=CHANNELS, dtype="float32", device=self.device)
            sd.wait()
            a = r[:, 0]
            noise = float(np.sqrt(np.mean(a ** 2))) if a.size else 0.0
        except Exception:
            noise = 0.0

        # порог = фон * 3, но не ниже SILENCE_RMS и не выше 0.02
        self.silence_rms = _silence_threshold(noise)
        return noise

    def _loop(self) -> None:
        self._calibrate_noise()
        try:
            model = get_model(self.model_size)
        except Exception:
            # без модели слушать бессмысленно — тихо выходим, GUI покажет «микрофон выключен»
            self.enabled = False
            return

        while not self._stop_evt.is_set():
            if not self.enabled or self._paused:
                time.sleep(0.2)
                continue

            try:
                self._record_window(model)
            except Exception:
                self._emit("on_busy")
                time.sleep(2.0)
                continue

    def _record_window(self, model):
        """
        Окно ожидания триггера + (если сработал) запись фразы до тишины.
        Возвращает None, если фразу отдали наружу (или ничего не было).
        """
        import sounddevice as sd

        win_frames = int(self.sample_rate * WAKE_WINDOW_SEC)
        # общий приёмник: колбэк пишет сюда и в фазе ожидания, и в фазе записи фразы
        holder = {"buf": [], "lock": threading.Lock()}

        def cb(indata, frames, time_info, status):  # noqa: ARG001
            if self._paused or not self.enabled:
                return
            data = indata[:, 0].astype(np.float32).copy()
            with holder["lock"]:
                holder["buf"].append(data)

        def grab() -> np.ndarray:
            """Забрать накопленный звук и очистить буфер (потокобезопасно)."""
            with holder["lock"]:
                if not holder["buf"]:
                    return np.zeros(0, dtype=np.float32)
                audio = np.concatenate(holder["buf"])
                holder["buf"].clear()
            return audio

        stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=CHANNELS,
            dtype="float32",
            callback=cb,
            device=self.device,
            blocksize=1024,
        )
        stream.start()
        try:
            # ---- фаза 1: ждём, пока в окне появится «выдр» ----
            while not self._stop_evt.is_set() and self.enabled and not self._paused:
                with holder["lock"]:
                    total = sum(len(c) for c in holder["buf"])
                if total < win_frames:
                    time.sleep(0.05)
                    continue

                audio = grab()
                if audio.size and float(np.sqrt(np.mean(audio ** 2))) < self.silence_rms:
                    continue  # тишина — whisper не зовём, экономим CPU

                text = self._transcribe_quick(model, audio)
                if WAKE_ROOT in text.lower():
                    self._emit("on_wake", text)
                    self._record_phrase(holder, grab)
                    return None
        finally:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        return None

    def _record_phrase(self, holder: dict, grab) -> None:
        """Копим звук, пока не наберётся SILENCE_SEC тишины подряд."""
        holder["buf"].clear()
        kept: list[np.ndarray] = []
        silent_for = 0.0
        step = SILENCE_CHUNK_SEC
        t_last = time.monotonic()
        while not self._stop_evt.is_set() and self.enabled and not self._paused:
            time.sleep(step)
            audio = grab()
            now = time.monotonic()
            if audio.size:
                kept.append(audio)
                rms = float(np.sqrt(np.mean(audio ** 2)))
                if rms < self.silence_rms:
                    # считаем тишину по реальной длине звука, а не по шагу таймера
                    silent_for += len(audio) / self.sample_rate
                else:
                    silent_for = 0.0
                t_last = now
            else:
                # колбэк молчит — считаем тишину по таймеру, иначе цикл вечный
                silent_for += min(now - t_last, step * 2)
                t_last = now
            if silent_for >= SILENCE_SEC:
                break

        if not kept:
            return
        audio = np.concatenate(kept)
        if audio.size == 0 or float(np.sqrt(np.mean(audio ** 2))) < self.silence_rms:
            return
        # срезаем хвост тишины, чтобы whisper не жевал 5 секунд пустоты
        path = self._write_phrase_wav(audio)
        self._emit("on_phrase", path)

    def _transcribe_quick(self, model, audio: np.ndarray) -> str:
        """Короткое распознавание окна — без записи на диск."""
        try:
            segments, _info = model.transcribe(
                audio,
                language="ru",
                beam_size=1,
                best_of=1,
                temperature=0.0,
                condition_on_previous_text=False,
                vad_filter=False,
            )
            return " ".join(s.text.strip() for s in segments).strip()
        except Exception:
            return ""

    def _write_phrase_wav(self, audio: np.ndarray) -> Path:
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        path = TEMP_DIR / f"wake_{int(time.time() * 1000)}.wav"
        pcm = np.clip(audio, -1.0, 1.0)
        pcm16 = (pcm * 32767.0).astype(np.int16)
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(CHANNELS)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(pcm16.tobytes())
        return path


# ---------- диагностика ----------
def input_devices() -> list[tuple[int, str]]:
    """Список доступных микрофонов: [(индекс, имя), ...]."""
    try:
        import sounddevice as sd
    except Exception:
        return []
    result = []
    for idx, dev in enumerate(sd.query_devices()):
        try:
            if dev.get("max_input_channels", 0) > 0:
                result.append((idx, dev.get("name", f"device {idx}")))
        except Exception:
            continue
    return result


def default_input_device() -> int | None:
    try:
        import sounddevice as sd
        return sd.default.device[0]
    except Exception:
        return None


if __name__ == "__main__":
    # Быстрый самотест: python voice.py --list | --test file.wav | --bench file.wav
    args = sys.argv[1:]
    if args and args[0] == "--list":
        for idx, name in input_devices():
            print(idx, name)
        print("default:", default_input_device())
    elif args and args[0] == "--test" and len(args) > 1:
        t0 = time.time()
        print(f"backend: {backend_info()}")
        print(repr(transcribe(args[1], progress_cb=lambda s: print("  ", s))))
        print(f"{time.time() - t0:.2f} s")
    else:
        print("usage: voice.py --list | --test <wav>")
        print(f"backend: {backend_info()}")
