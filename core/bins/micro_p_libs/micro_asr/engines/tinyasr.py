"""TinyASR: распознавание на самой колонке, без сети.

Работу делает отдельная программа `bins/tinyasr`: она загружает модель,
ждёт готовую запись и пишет слова со временем. Её сбой или нехватка
памяти не роняют агента.

С `keep` программа остаётся в памяти (около 64 МБ) и отвечает без
загрузки. Без него она завершается после каждого вопроса, а `prepare()`
запускает её заранее, пока человек ещё говорит.
"""

import os
import time

from micro_asr.engines.base import AudioFormat, Engine
from micro_asr.errors import AsrCancelled, AsrError

ROOT = "/home/microp/micro_asr"
PROGRAM = ROOT + "/bins/tinyasr"
MODEL = ROOT + "/models/en-ru-uk.tzf"
VAD = ROOT + "/models/silero_vad.onnx"
WORK = "/tmp"
RATE = 16000
DEFAULT_THREADS = 4
# 1 - самый быстрый разбор; на коротких командах он не хуже остальных.
DEFAULT_BEAM = 1
# Длиннее колонка разбирает слишком долго.
MAX_SECONDS = 15.0
# Загрузка модели и разбор: столько ждать ответа после конца записи.
WAIT_SECONDS = 6.0
WAIT_PER_SECOND = 0.7
POLL_MS = 20

_counter = 0


def _now_ms():
    ticks = getattr(time, "ticks_ms", None)
    if ticks is not None:
        return int(ticks())
    return int(time.monotonic() * 1000)


def _elapsed(now, before):
    diff = getattr(time, "ticks_diff", None)
    return int(diff(now, before)) if diff is not None else now - before


def _sleep_ms(value):
    sleep = getattr(time, "sleep_ms", None)
    if sleep is not None:
        sleep(value)
    else:
        time.sleep(value / 1000.0)


def _exists(path):
    try:
        os.stat(path)
    except OSError:
        return False
    return True


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _read(path):
    with open(path, "r") as handle:
        return handle.read()


def _self_pid():
    """PID процесса: в MicroPython нет `os.getpid`."""
    try:
        return int(_read("/proc/self/stat").split(" ", 1)[0])
    except (OSError, ValueError):
        return 1


def parse_words(text):
    """Строки `начало конец слово` → список `(начало, конец, слово)`."""
    words = []
    for line in text.split("\n"):
        parts = line.strip().split(" ", 2)
        if len(parts) != 3 or parts[0] == "#":
            continue
        try:
            words.append((float(parts[0]), float(parts[1]), parts[2]))
        except ValueError:
            raise AsrError("TinyASR: непонятный ответ")
    return words


class TinyAsrEngine(Engine):
    name = "tinyasr"

    def __init__(self):
        Engine.__init__(self)
        self.words = []
        self.took = ""
        self.cancel = None
        self._task = None

    def open(self, language=None, sample_rate=RATE, program=PROGRAM,
             model=MODEL, vad=VAD, threads=DEFAULT_THREADS,
             beam=DEFAULT_BEAM, work=WORK, max_seconds=MAX_SECONDS,
             keep=True):
        if (language or "ru-RU").split("-")[0].lower() != "ru":
            raise AsrError("TinyASR: поддерживается только русский")
        if sample_rate != RATE:
            raise AsrError("TinyASR: нужна частота 16000")
        for path in (program, model, vad):
            if "'" in path or not _exists(path):
                raise AsrError("TinyASR: нет файла {}".format(path))
        self._program = program
        self._model = model
        self._vad = vad
        self._threads = int(threads)
        self._beam = int(beam)
        self._work = work
        self._max_seconds = float(max_seconds)
        self._keep = bool(keep)
        self._opened = True

    def capabilities(self):
        return {"stream": False, "languages": False, "words": True}

    def format(self):
        return AudioFormat(RATE)

    def max_seconds(self):
        return self._max_seconds

    def prepare(self):
        """Запустить программу, если она ещё не ждёт запись."""
        self._require_opened()
        if self._task is not None and self._alive():
            return
        self._kill()
        global _counter
        _counter += 1
        base = "{}/micro_asr.{}.{}".format(
            self._work, _now_ms() % 1000000, _counter)
        self._task = base
        # При нехватке памяти первой должна погибнуть эта программа. Без
        # файла с PID её потом не остановить, тогда она не нужна.
        command = (
            "(echo 1000 > /proc/self/oom_score_adj; exec '{}' '{}' '{}' "
            "'{}.pcm' '{}.out' {} {} {} {}) >/dev/null 2>'{}.err' "
            "</dev/null & echo $! > '{}.pid' || kill -9 $!".format(
                self._program, self._model, self._vad, base, base,
                self._threads, self._beam, _self_pid(),
                1 if self._keep else 0, base, base))
        try:
            os.system(command)
        except OSError as exc:
            self._kill()
            raise AsrError("TinyASR не запустился: {}".format(exc))
        if self._pid() is None:
            self._kill()
            raise AsrError("TinyASR не запустился: нет места в {}".format(
                self._work))

    def _pid(self):
        try:
            return int(_read(self._task + ".pid").strip())
        except (OSError, ValueError):
            return None

    def _alive(self):
        """Жива ли наша программа, а не другая с тем же PID."""
        pid = self._pid()
        if pid is None:
            return False
        try:
            line = _read("/proc/{}/cmdline".format(pid))
            if line:
                return self._task + ".pcm" in line
            # Пусто у завершённой программы и на миг при запуске.
            state = _read("/proc/{}/stat".format(pid)).rsplit(")", 1)[-1]
            return state.split()[0] != "Z"
        except (OSError, ValueError):
            return False

    def abort(self):
        """Вопроса не будет; с `keep` программа ждёт следующий."""
        if not self._keep:
            self._kill()

    def _kill(self):
        """Остановить программу и убрать её файлы."""
        if self._task is None:
            return
        if self._alive():
            try:
                os.system("kill -9 {} 2>/dev/null".format(self._pid()))
            except OSError:
                pass
        for tail in (".pcm.part", ".pcm", ".out.part", ".out", ".err",
                     ".pid"):
            _remove(self._task + tail)
        self._task = None

    def recognize(self, pcm):
        self._require_opened()
        self.words = []
        seconds = len(pcm) / (2.0 * RATE)
        if seconds > self._max_seconds + 0.1:
            self.abort()
            raise AsrError("TinyASR: запись длиннее {:.0f} с".format(
                self._max_seconds))
        try:
            # Погибшую во время записи не перезапускаем: погибнет снова.
            if self._task is None:
                self.prepare()
            self.words = parse_words(self._run(pcm, seconds))
        except AsrCancelled:
            # Разбор ещё идёт: быстрее начать заново, чем ждать его.
            self._kill()
            if self._keep:
                self.prepare()
            raise
        except Exception:
            self._kill()
            raise
        if self._keep:
            _remove(self._task + ".out")
        else:
            self._kill()
        return " ".join(word[2] for word in self.words)

    def _run(self, pcm, seconds):
        base = self._task
        with open(base + ".pcm.part", "wb") as handle:
            handle.write(pcm)
        os.rename(base + ".pcm.part", base + ".pcm")
        started = _now_ms()
        limit = int(1000 * (WAIT_SECONDS + WAIT_PER_SECOND * seconds))
        while not _exists(base + ".out"):
            if self.cancel is not None and self.cancel():
                raise AsrCancelled("распознавание отменено")
            if not self._alive() and not _exists(base + ".out"):
                try:
                    error = _read(base + ".err").strip()
                except OSError:
                    error = ""
                raise AsrError("TinyASR завершился: {}".format(
                    error or "без сообщения"))
            if _elapsed(_now_ms(), started) > limit:
                raise AsrError("TinyASR: нет ответа {} мс".format(limit))
            _sleep_ms(POLL_MS)
        text = _read(base + ".out")
        self.took = "{} wait {}".format(
            text.split("\n", 1)[0].strip("# "),
            _elapsed(_now_ms(), started))
        return text

    def close(self):
        self._kill()
        self._opened = False
