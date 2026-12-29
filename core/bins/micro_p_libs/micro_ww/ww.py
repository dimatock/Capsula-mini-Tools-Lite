"""Координатор `WakeWord`: источник, движок, окно и события.

Библиотека не решает, когда слушать. Оркестратор вызывает `start()` и
`poll()`/`listen()`, а после срабатывания сам останавливает прослушивание
и запускает ASR.
"""

from micro_ww.config import Config
from micro_ww.engines.registry import get_engine
from micro_ww.errors import WwError
from micro_ww.window import (
    DEFAULT_CUTOFF, DEFAULT_WINDOW, ProbabilityWindow)

STATE_IDLE = "idle"
STATE_LISTENING = "listening"
STATE_DETECTED = "detected"
STATE_STOPPED = "stopped"
STATE_ERROR = "error"

DEFAULT_STEP_MS = 10

# `libc_mic.so` держит в очереди 4 окна, остальное Pulse молча теряет.
QUEUE_WINDOWS = 4
# Чтение дольше этого - очередь была пуста, отставания нет.
BLOCKED_MS = 4
# Дольше не читали - слушать и не собирались (ответ, пауза), это не потеря.
PAUSE_MS = 2000
# За сколько последних мс считать громкость сработавшей фразы.
WORD_MS = 1000
# Потери считаются по отрезкам такой длины, чтобы неровная подача звука
# порциями не сходила за потерю.
LOSS_BLOCK_MS = 1000


def _now_ms():
    try:
        import time
    except ImportError:
        return 0
    ticks = getattr(time, "ticks_ms", None)
    if ticks is not None:
        return int(ticks())
    monotonic = getattr(time, "monotonic", None)
    if monotonic is not None:
        return int(monotonic() * 1000)
    return 0


def _timeout_ms(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WwError("timeout должен быть числом или None")
    value = float(value)
    if value < 0:
        raise WwError("timeout не может быть отрицательным")
    return int(value * 1000)


class WakeWord:
    """Прослушивание микрофона и событие ключевого слова."""

    def __init__(self, engine=None, model=None, sample_rate=None,
                 threshold=None, window=None, cooldown_ms=None,
                 engine_options=None, mic=None):
        self.config = Config(
            engine=engine, model=model, sample_rate=sample_rate,
            threshold=threshold, window=window, cooldown_ms=cooldown_ms,
            engine_options=engine_options)
        self._mic = mic
        self._engine = None
        self._source = None
        self._manifest = None
        self._window = None
        self._state = STATE_IDLE
        self._closed = False
        self._started = False
        self._frames = 0
        self._step_ms = DEFAULT_STEP_MS
        self._last_event = None
        self._error = None
        self._start_ms = None
        self._last_ms = 0
        self._read_ms = 0
        self._base_ms = None
        self._block_ms = None
        self._behind_ms = 0
        self._caught_up = True
        self._recent = []
        self._clear_stats()

    # --- служебное -------------------------------------------------

    def _check(self):
        if self._closed:
            raise WwError("WakeWord уже закрыт")

    def _ensure_engine(self):
        if self._engine is not None:
            return
        engine = get_engine(self.config.engine)
        try:
            engine.open(
                model=self.config.model,
                sample_rate=self.config.sample_rate,
                **self.config.engine_options)
        except WwError:
            engine.close()
            raise
        except Exception as exc:
            engine.close()
            raise WwError("движок: {}".format(exc))
        self._engine = engine
        self._manifest = getattr(engine, "manifest", None)
        info = engine.info() if hasattr(engine, "info") else {}
        self._step_ms = int(info.get("step_ms", DEFAULT_STEP_MS) or
                            DEFAULT_STEP_MS)
        self._make_window()

    def _make_window(self):
        cutoff = self.config.threshold
        if cutoff is None:
            if self._manifest is not None:
                cutoff = self._manifest.probability_cutoff
            else:
                cutoff = DEFAULT_CUTOFF
        size = self.config.window
        if size is None:
            if self._manifest is not None:
                size = self._manifest.sliding_window_size
            else:
                size = DEFAULT_WINDOW
        self._window = ProbabilityWindow(
            size=size, cutoff=cutoff, cooldown_ms=self.config.cooldown_ms)

    def _ensure_source(self):
        if self._source is not None:
            return
        if self._mic is None:
            raise WwError("нет источника звука; передайте mic=")
        source = self._mic() if callable(self._mic) else self._mic
        if source is None:
            raise WwError("фабрика mic вернула None")
        for name in ("open", "read", "close"):
            if not hasattr(source, name):
                raise WwError("источник не похож на Source")
        source.open()
        self._source = source

    def _process(self, pcm):
        if not isinstance(pcm, (bytes, bytearray)):
            raise WwError("PCM должен быть bytes или bytearray")
        if len(pcm) % 2:
            raise WwError("PCM должен содержать целые 16-битные сэмплы")
        if self._state == STATE_DETECTED:
            return None
        values = self._engine.push(bytes(pcm))
        for value in values:
            self._frames += 1
            now_ms = self._frames * self._step_ms
            result = self._window.push(value, now_ms=now_ms)
            if value > self._peak:
                self._peak = value
            if result["full"] and result["average"] > self._best:
                self._best = result["average"]
            if not result["detected"]:
                continue
            word = (self._manifest.wake_word
                    if self._manifest is not None else "wake")
            event = {
                "detected": True,
                "word": word,
                "probability": value,
                "average": result["average"],
                "frames": self._frames,
                "time_ms": now_ms,
                "level": max(self._recent) if self._recent else None,
            }
            self._last_event = event
            self._state = STATE_DETECTED
            return event
        return None

    # --- потери и статистика ---------------------------------------

    def _clear_stats(self):
        self._best = 0.0
        self._peak = 0.0
        self._level = None
        self._lost_ms = 0
        self._away_ms = 0
        self._wait_ms = 0

    def _account(self, before, after, size):
        """Сколько звука пропало: прошедшее время против прочитанного.

        Отставание внутри отрезка скачет из-за очереди и порций, поэтому
        сравниваются наименьшие значения соседних отрезков.
        """
        window = size * 1000 // (2 * self.config.sample_rate)
        self._caught_up = after - before >= BLOCKED_MS
        away = before - self._last_ms
        pause = away > PAUSE_MS
        self._last_ms = after
        if self._start_ms is None or pause:
            self._start_ms = after
            self._read_ms = 0
            self._base_ms = None
            self._block_ms = after
            self._behind_ms = 0
            return
        if away > self._away_ms:
            self._away_ms = away
        if after - before > self._wait_ms:
            self._wait_ms = after - before
        self._read_ms += window
        behind = after - self._start_ms - self._read_ms
        if behind < self._behind_ms or self._block_ms is None:
            self._behind_ms = behind
        if self._block_ms is None:
            self._block_ms = after
        if after - self._block_ms < LOSS_BLOCK_MS:
            return
        if self._base_ms is not None:
            lost = self._behind_ms - self._base_ms
            if lost >= window:
                self._lost_ms += lost
            elif lost > 0:
                # Мелкие потери копятся, пока не наберётся окно.
                self._behind_ms = self._base_ms
        self._base_ms = self._behind_ms
        self._block_ms = None

    def _read(self):
        before = _now_ms()
        pcm = self._source.read()
        self._account(before, _now_ms(), len(pcm))
        getter = getattr(self._source, "level", None)
        level = getter() if callable(getter) else None
        if level is not None and (self._level is None
                                  or level > self._level):
            self._level = level
        if level is not None:
            window = len(pcm) * 1000 // (2 * self.config.sample_rate)
            self._recent.append(level)
            if len(self._recent) * window > WORD_MS:
                self._recent.pop(0)
        return pcm

    def take_stats(self):
        """С прошлого вызова: лучшие оценки, громкость, потери и паузы.

        `away_ms` - дольше всего не читали, `read_ms` - дольше всего
        ждали звук.
        """
        result = {"best": self._best, "peak": self._peak,
                  "level": self._level, "lost_ms": self._lost_ms,
                  "away_ms": self._away_ms, "read_ms": self._wait_ms}
        self._clear_stats()
        return result

    def tune(self, threshold=None, window=None):
        """Сменить порог и окно; None - из манифеста модели."""
        config = self.config
        self.config = Config(
            engine=config.engine, model=config.model,
            sample_rate=config.sample_rate, threshold=threshold,
            window=window, cooldown_ms=config.cooldown_ms,
            engine_options=config.engine_options)
        if self._engine is not None:
            self._make_window()

    # --- запуск и прослушивание ------------------------------------

    def start(self):
        """Открыть движок и микрофон, начать слушать."""
        self._check()
        if self._started:
            return self
        self._ensure_engine()
        self._ensure_source()
        self._engine.reset()
        self._window.reset()
        self._frames = 0
        self._last_event = None
        self._error = None
        self._start_ms = None
        self._read_ms = 0
        self._caught_up = True
        self._recent = []
        self._clear_stats()
        self._started = True
        self._state = STATE_LISTENING
        return self

    def poll(self):
        """Один шаг: прочитать окно микрофона и обработать его."""
        self._check()
        if not self._started:
            raise WwError("WakeWord не запущен")
        if self._source is None:
            raise WwError("нет источника звука")
        if self._state == STATE_DETECTED:
            return None
        return self._process(self._read())

    def listen(self, timeout=None):
        """Блокирующий цикл до события или таймаута.

        После таймаута дочитывается накопившаяся очередь микрофона:
        иначе одна задержка вызывающего кода теряла бы звук.
        """
        self._check()
        if not self._started:
            self.start()
        deadline = None
        if timeout is not None:
            limit = _timeout_ms(timeout)
            deadline = _now_ms() + limit
        extra = QUEUE_WINDOWS - 1
        while True:
            event = self.poll()
            if event is not None:
                return event
            if deadline is not None and _now_ms() >= deadline:
                if self._caught_up or extra <= 0:
                    return None
                extra -= 1

    def feed(self, pcm):
        """Офлайн: обработать готовый PCM без источника."""
        self._check()
        self._ensure_engine()
        return self._process(pcm)

    def reset(self):
        """Сбросить модель и окно, не закрывая источник."""
        self._check()
        if self._engine is None:
            raise WwError("движок не открыт")
        self._engine.reset()
        self._window.reset()
        self._frames = 0
        self._last_event = None
        self._error = None
        self._state = STATE_LISTENING if self._started else STATE_IDLE
        return True

    def stop(self):
        """Остановить прослушивание; движок остаётся открытым."""
        self._check()
        was_started = self._started
        if self._source is not None:
            try:
                self._source.close()
            finally:
                self._source = None
        self._started = False
        if self._state != STATE_ERROR:
            self._state = STATE_STOPPED
        return was_started

    def close(self):
        """Остановить всё и закрыть движок."""
        if self._closed:
            return True
        try:
            self.stop()
        finally:
            if self._engine is not None:
                try:
                    self._engine.close()
                except Exception:
                    pass
            self._engine = None
            self._window = None
            self._closed = True
        return True

    # --- состояние -------------------------------------------------

    def status(self):
        self._check()
        source = None
        if self._source is not None:
            try:
                source = self._source.info()
            except Exception:
                source = None
        return {
            "state": self._state,
            "started": self._started,
            "closed": self._closed,
            "engine": self._engine.name if self._engine else None,
            "model": self.config.model,
            "wake_word": (self._manifest.wake_word
                          if self._manifest is not None else None),
            "threshold": (self._window.cutoff
                          if self._window is not None else None),
            "window": (self._window.size
                       if self._window is not None else None),
            "cooldown_ms": self.config.cooldown_ms,
            "frames": self._frames,
            "last_event": dict(self._last_event)
            if self._last_event is not None else None,
            "source": source,
            "error": self._error,
        }

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
