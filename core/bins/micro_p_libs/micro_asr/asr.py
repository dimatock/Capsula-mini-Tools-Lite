"""Объект ASR: сценарии распознавания.

Библиотека не решает, когда слушать: `listen()` и `capture()` -
блокирующие вызовы, которые запускает оркестратор. Для файлов и
памяти есть кооперативный режим `submit` + `pump`.
"""

import time

from micro_asr import audio
from micro_asr.config import Config
from micro_asr.engines.base import check_format
from micro_asr.engines.registry import get_engine
from micro_asr.errors import AsrCancelled, AsrError
from micro_asr.job import (
    STATE_CAPTURING, STATE_DONE, STATE_PREPARING, STATE_RECOGNIZING,
    RecognitionJob)
from micro_asr.sources.base import Source
from micro_asr.sources.file import FileSource
from micro_asr.sources.memory import MemorySource
from micro_asr.vad import SpeechDetector, rms

DEFAULT_SILENCE = 0.8
DEFAULT_START_TIMEOUT = 5.0
DEFAULT_MAX_SECONDS = 25.0
DEFAULT_MIN_SPEECH = 0.3
MIC_CHUNK_BYTES = 640
# Движку без времени слов - только хвост `lead`: чужой разговор от команды
# не отделить, а движок может быть облачным.
SHORT_LEAD_SECONDS = 1.0
# Через столько тишины подать сигнал и столько не считать его речью.
PROMPT_SECONDS = 0.7
PROMPT_SKIP_SECONDS = 0.2
# Через столько тишины начать разбор, не дожидаясь конца записи. Щелчок
# короче `EARLY_SLACK` секунд готовый разбор не отменяет.
EARLY_SECONDS = 0.3
EARLY_SLACK = 0.07
# Звук до имени разбирается отдельно, пока человек говорит. Режем в самом
# тихом месте из этих секунд до ключевой фразы: имя должно остаться целым.
CUT_FROM_SECONDS = 1.3
CUT_TO_SECONDS = 0.85
CUT_FRAME_SECONDS = 0.02
# Короче отдельно разбирать незачем.
CUT_LEAST_SECONDS = 0.5


def _now_ms():
    ticks = getattr(time, "ticks_ms", None)
    return ticks() if ticks is not None else int(time.monotonic() * 1000)


def _positive_number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AsrError("{} должен быть числом".format(name))
    value = float(value)
    if value <= 0:
        raise AsrError("{} должен быть больше нуля".format(name))
    return value


def _quiet_cut(lead, rate):
    """Где разрезать `lead`; 0 - не резать."""
    first = len(lead) - 2 * int(CUT_FROM_SECONDS * rate)
    last = len(lead) - 2 * int(CUT_TO_SECONDS * rate)
    if len(lead) % 2 or first < 2 * int(CUT_LEAST_SECONDS * rate):
        return 0
    frame = 2 * int(CUT_FRAME_SECONDS * rate)
    cut, best = 0, None
    while first < last:
        level = rms(lead[first:first + frame])
        if best is None or level < best:
            cut, best = first, level
        first += frame
    return cut


class _Early:
    """Разбор уже сказанного, пока запись ещё идёт.

    Человек замолчал ненадолго - движок начинает работать. Если речь
    продолжилась, этот разбор не годится, и он начнётся заново.

    `cut` - сколько байт в начале записи разобрать отдельно и сразу.
    """

    def __init__(self, engine, quick, finished, trim, cut=0):
        self._engine = engine
        self._quick = quick
        self._finished = finished
        self._trim = trim
        self._cut = cut
        self._before = []       # слова из первых `cut` байт
        self._skipped = 0.0     # с какой секунды начат этот разбор
        self._heard = 0.0       # сколько речи было в отданной записи
        self._running = False
        self._opening = False   # разбираются первые `cut` байт
        self._done = None       # ответ `finished` для этого текста
        self.error = None
        self.text = None

    def _fail(self, exc):
        """Вся запись пойдёт обычным путём: запасному движку или снова
        этому."""
        self.error = exc
        self._running = self._opening = False
        self.text = None

    def start(self, data):
        """Отдать движку первые `cut` байт."""
        if not self._cut:
            return
        try:
            self._engine.begin(data[:self._cut])
            self._opening = True
        except AsrCancelled:
            raise
        except Exception as exc:
            self._fail(exc)

    def _join(self, text):
        """Добавить к разобранному слова из начала записи."""
        if not self._cut:
            return text
        words = list(self._before)
        for start, end, word in self._engine.words:
            words.append((start + self._skipped, end + self._skipped, word))
        self._engine.words = words
        return " ".join([word[2] for word in words])

    def busy(self, detector):
        """Замолчали, а ответа движка ещё нет."""
        return (self.error is None and self.text is None
                and detector.speech and detector.state == "silence"
                and (self._running or self._opening))

    def nothing(self):
        """Это была не речь: разобранное не считается."""
        self.text = None
        self._heard = 0.0
        try:
            self._engine.prepare()
        except AsrCancelled:
            raise
        except Exception as exc:
            self._fail(exc)

    def _same(self, detector):
        return detector.speech_seconds - self._heard <= EARLY_SLACK

    def step(self, detector, data):
        """`True` - фраза закончена и разобрана, запись не нужна.

        `None` - вопроса в ней нет, это был посторонний звук.
        """
        if self.error is not None:
            return False
        try:
            if self._opening:
                if self._engine.poll() is not None:
                    self._opening = False
                    self._before = list(self._engine.words)
                    self._engine.prepare()
            elif self._running:
                text = self._engine.poll()
                if text is not None:
                    self._running = False
                    if self._same(detector):
                        self.text = self._join(text)
                        self._done = None
                    else:
                        self._engine.prepare()
            if self.text is not None and not self._same(detector):
                self.text = None
                self._engine.prepare()
            if (self.text is None and not self._running
                    and not self._opening and detector.speech
                    and detector.quiet >= EARLY_SECONDS):
                pcm, _, self._skipped = self._trim(
                    bytes(data[self._cut:]), self._cut)
                self._engine.begin(pcm)
                self._running = True
                self._heard = detector.speech_seconds
        except AsrCancelled:
            raise
        except Exception as exc:
            self._fail(exc)
            return False
        if self.text is None or detector.quiet < self._quick:
            return False
        if self._done is None:
            done = self._finished(self.text) if self.text else None
            if done is None:
                return None
            self._done = bool(done)
        return self._done

    def finish(self, detector):
        """Текст всей записи или `None`, если её нужно разобрать."""
        if self.error is not None or not self._same(detector):
            return None
        if self._running:
            self._running = False
            try:
                self.text = self._join(self._engine.wait())
            except AsrCancelled:
                raise
            except Exception as exc:
                self.error = exc
        return self.text


class ASR:
    """Распознавание речи: микрофон, память, файл."""

    def __init__(self, engine=None, language=None, sample_rate=None,
                 engine_options=None, mic=None, fallback=None,
                 fallback_options=None):
        self.config = Config(
            engine=engine, language=language,
            sample_rate=sample_rate, engine_options=engine_options)
        self._mic = mic
        self._fallback = fallback
        self._fallback_options = dict(fallback_options or {})
        self._fallback_engine = None
        # Почему последний вопрос разбирал запасной движок; None - не он.
        self.fallback_error = None
        # Сколько секунд `lead` вошло в последнее распознавание.
        self.lead_seconds = 0.0
        # Сколько секунд молчали к концу последней записи.
        self.quiet_seconds = 0.0
        # Когда закончилась последняя запись, по часам `_now_ms()`.
        self.ended_ms = 0
        self._early = None
        self._early_text = None
        self._engine = None
        self._rate = self.config.sample_rate
        self._pending = None
        self._last_job = None
        self._counter = 0
        self._closed = False

    # --- служебное -------------------------------------------------

    def _check(self):
        if self._closed:
            raise AsrError("ASR уже закрыт")

    def _new_job(self, source):
        self._counter += 1
        return RecognitionJob(self._counter, source)

    def _idle_status(self):
        return {
            "state": "idle",
            "job_id": None,
            "source": None,
            "text": "",
            "speech": False,
            "bytes": 0,
            "duration": 0.0,
            "sample_rate": 0,
            "engine": None,
            "error": None,
        }

    def status(self):
        """Снимок последней или текущей задачи."""
        self._check()
        job = self._pending[0] if self._pending else self._last_job
        if job is None:
            return self._idle_status()
        return job.status()

    def _ensure_engine(self):
        if self._engine is not None:
            return
        engine = get_engine(self.config.engine)
        try:
            engine.open(
                language=self.config.language,
                sample_rate=self.config.sample_rate,
                **self.config.engine_options)
            value = check_format(engine.format())
        except AsrError:
            engine.close()
            raise
        except Exception as exc:
            engine.close()
            raise AsrError("движок: {}".format(exc))
        self._engine = engine
        self._rate = value.rate

    def _make_source(self, value, rate=None, channels=None):
        if isinstance(value, Source):
            return value
        if isinstance(value, (bytes, bytearray)):
            return MemorySource(
                value,
                self.config.sample_rate if rate is None else rate,
                1 if channels is None else channels)
        if isinstance(value, str):
            return FileSource(value)
        raise AsrError("источник должен быть Source, bytes или путём")

    # --- файл и память --------------------------------------------

    def submit(self, source, rate=None, channels=None):
        """Принять источник и сразу вернуть задачу."""
        self._check()
        value = self._make_source(source, rate, channels)
        job = self._new_job(value.name)
        job.mark_preparing()
        self._pending = [job, value, None]
        self._last_job = job
        return job

    def pump(self):
        """Один шаг обработки; `True`, если была работа."""
        self._check()
        if self._pending is None:
            return False
        job, source, pcm = self._pending
        if job.state == STATE_PREPARING:
            try:
                self._ensure_engine()
                info = source.info()
                prepared = audio.prepare(
                    source.read(), info["rate"], info["channels"],
                    info["width"], self._rate)
                job.set_audio(prepared, self._rate)
                job.engine = self._engine.name
                job.mark_recognizing()
            except AsrError as exc:
                job.fail(str(exc))
                self._pending = None
                raise
            except Exception as exc:
                message = "источник: {}".format(exc)
                job.fail(message)
                self._pending = None
                raise AsrError(message)
            self._pending = [job, source, prepared]
            return True
        if job.state == STATE_RECOGNIZING:
            try:
                text = self._engine.recognize(pcm)
            except AsrError as exc:
                job.fail(str(exc))
                self._pending = None
                raise
            except Exception as exc:
                message = "движок: {}".format(exc)
                job.fail(message)
                self._pending = None
                raise AsrError(message)
            job.mark_done(text, speech=True)
            self._pending = None
            return True
        self._pending = None
        return False

    def _run(self, job):
        while not job.finished():
            if not self.pump():
                break
        if job.state != STATE_DONE:
            raise AsrError(
                "не удалось распознать: {}".format(
                    job.error or job.state))
        return job.text

    def recognize_pcm(self, pcm, rate=None, channels=None):
        """Распознать буфер PCM."""
        return self._run(self.submit(pcm, rate, channels))

    def recognize_file(self, path):
        """Распознать файл PCM, WAV или MP3."""
        return self._run(self.submit(path))

    # --- микрофон --------------------------------------------------

    def _open_mic(self):
        factory = self._mic
        if factory is None:
            from micro_asr.sources.mic import MicroHalMic
            factory = MicroHalMic
        mic = factory() if callable(factory) else factory
        try:
            mic.open(rate=self.config.sample_rate, channels=1)
        except AsrError:
            raise
        except Exception as exc:
            raise AsrError("микрофон: {}".format(exc))
        return mic

    @staticmethod
    def _check_cancel(cancel):
        if cancel is None:
            return
        if not callable(cancel):
            raise AsrError("cancel должен быть вызываемым")
        try:
            cancelled = bool(cancel())
        except AsrCancelled:
            raise
        except Exception as exc:
            raise AsrError("проверка отмены: {}".format(exc))
        if cancelled:
            raise AsrCancelled("захват отменён")

    def _read_seconds(self, mic, seconds, cancel=None):
        rate = self.config.sample_rate
        need = int(round(seconds * rate)) * 2
        data = bytearray()
        while len(data) < need:
            self._check_cancel(cancel)
            chunk = mic.read(need - len(data))
            if not chunk:
                break
            data.extend(chunk)
            self._check_cancel(cancel)
        if len(data) > need:
            data = data[:need]
        return bytes(data)

    def _read_until_silence(self, mic, silence, max_seconds,
                            start_timeout, min_speech, threshold_db,
                            cancel=None, lead=b"", prompt=None,
                            drop_db=None):
        detector = SpeechDetector(
            rate=self.config.sample_rate,
            silence=silence,
            start_timeout=start_timeout,
            max_seconds=max_seconds,
            min_speech=min_speech,
            threshold_db=threshold_db, drop_db=drop_db)
        data = bytearray(lead)
        ended = None
        second = self.config.sample_rate * 2
        skip = 0
        while True:
            self._check_cancel(cancel)
            if (prompt is not None and not detector.speech
                    and (detector.finished or detector.silent
                         and detector.elapsed >= PROMPT_SECONDS)):
                # Был только отзвук имени: ждём вопрос заново.
                prompt()
                prompt = None
                skip = int(PROMPT_SKIP_SECONDS * second)
                detector.reset()
            if detector.finished:
                if ended is None:
                    ended = _now_ms()
                # Ответ движка может оказаться пустым: тогда вопрос ещё
                # впереди, и микрофон закрывать рано.
                if self._early is None or not self._early.busy(detector):
                    break
            chunk = mic.read(MIC_CHUNK_BYTES)
            if not chunk:
                detector.finish()
                break
            data.extend(chunk)
            if skip > 0:
                skip -= len(chunk)
            else:
                detector.feed(chunk)
            if self._early is not None:
                done = self._early.step(detector, data)
                if done:
                    break
                if done is None:
                    self._early.nothing()
                    detector.forget()
                    ended = None
            self._check_cancel(cancel)
        self.quiet_seconds = detector.quiet
        self.ended_ms = _now_ms() if ended is None else ended
        if self._early is not None and detector.speech:
            self._early_text = self._early.finish(detector)
        return bytes(data), detector.speech

    def _capture(self, seconds, until_silence, max_seconds,
                 start_timeout, min_speech, threshold_db,
                 cancel=None, lead=b"", prompt=None, drop_db=None):
        self._check()
        if cancel is not None and not callable(cancel):
            raise AsrError("cancel должен быть вызываемым")
        if seconds is not None:
            seconds = _positive_number(seconds, "seconds")
        job = self._new_job("microphone")
        self._last_job = job
        job.mark_capturing()
        mic = None
        try:
            mic = self._open_mic()
            if seconds is not None:
                pcm = self._read_seconds(mic, seconds, cancel=cancel)
                speech = bool(pcm)
            else:
                silence = (DEFAULT_SILENCE if until_silence is None
                           else _positive_number(until_silence,
                                                 "until_silence"))
                pcm, speech = self._read_until_silence(
                    mic, silence, max_seconds, start_timeout,
                    min_speech, threshold_db, cancel=cancel, lead=lead,
                    prompt=prompt, drop_db=drop_db)
        except AsrCancelled:
            if not job.finished():
                job.mark_stopped()
            raise
        except AsrError as exc:
            if not job.finished():
                job.fail(str(exc))
            raise
        except Exception as exc:
            message = "микрофон: {}".format(exc)
            if not job.finished():
                job.fail(message)
            raise AsrError(message)
        finally:
            if mic is not None:
                try:
                    mic.close()
                except Exception:
                    pass
        job.set_audio(pcm, self.config.sample_rate)
        job.speech = speech
        job.engine = self._engine.name if self._engine else None
        return job, pcm

    def capture(self, seconds=None, until_silence=None,
                max_seconds=DEFAULT_MAX_SECONDS,
                start_timeout=DEFAULT_START_TIMEOUT,
                min_speech=DEFAULT_MIN_SPEECH, threshold_db=None,
                cancel=None):
        """Записать звук и вернуть PCM; без распознавания."""
        self._early = None      # остался от прошлого `listen()`
        job, pcm = self._capture(
            seconds, until_silence, max_seconds, start_timeout,
            min_speech, threshold_db, cancel=cancel)
        if job.state == STATE_CAPTURING:
            job.mark_done("", speech=job.speech)
        return pcm

    def listen(self, seconds=None, until_silence=None,
               max_seconds=DEFAULT_MAX_SECONDS,
               start_timeout=DEFAULT_START_TIMEOUT,
               min_speech=DEFAULT_MIN_SPEECH, threshold_db=None,
               cancel=None, lead=b"", prompt=None, drop_db=None,
               quick=None, finished=None):
        """Записать с микрофона и распознать; пустая строка - тишина.

        `finished(text)` решает по уже разобранным словам, закончена ли
        мысль: тогда хватает `quick` секунд тишины вместо
        `until_silence`. Ответ `None` - вопроса в словах нет: запись
        ждёт его дальше, пока не выйдет `start_timeout`. Работает с движком, который умеет разбирать в
        фоне. В этот момент `words()` и `lead_seconds` уже относятся к
        этим словам.

        `lead` - звук прямо перед записью: он войдёт в распознавание, но
        не считается началом речи. `prompt()` вызывается один раз, если
        человек молчит.
        """
        self.fallback_error = None
        self._prepare_engine()
        second = self.config.sample_rate * 2
        short = int(SHORT_LEAD_SECONDS * second)
        engine = self._engine
        if getattr(engine, "took", ""):
            engine.took = ""  # иначе в журнале останется прошлый вопрос
        if engine is None or not engine.capabilities().get("words"):
            lead = lead[-short:]
        limit = engine.max_seconds() if engine is not None else max_seconds
        early = (engine is not None and quick and finished is not None
                 and seconds is None
                 and engine.capabilities().get("background"))
        cut = 0
        if early and engine.capabilities().get("keep"):
            # Без `keep` второй разбор стоил бы ещё одной загрузки модели.
            cut = _quiet_cut(lead, self.config.sample_rate)
        if self._fallback is None:
            least = max(len(lead) - cut, short) if cut else min(
                len(lead), short)
            max_seconds = min(max_seconds, limit - least / float(second))

        def trim(pcm, start=0):
            """Длинному вопросу - меньше звука до него.

            `pcm` начинается с байта `start` всей записи. Ответ: звук,
            сколько в нём байт `lead` и сколько секунд пропущено.
            """
            ahead = len(lead) - start
            extra = min(len(pcm) - int(limit * second), ahead - short)
            extra = max(0, extra + extra % 2)
            kept = ahead - extra
            self.lead_seconds = (
                len(lead) if start else kept) / float(second)
            return (pcm[extra:] if extra else pcm, kept,
                    (start + extra) / float(second))

        self.quiet_seconds = 0.0
        self._early_text = None
        self._early = None
        if engine is not None:
            engine.cancel = cancel
            if early:
                self._early = _Early(engine, quick, finished, trim, cut)
                self._early.start(lead)
        try:
            job, pcm = self._capture(
                seconds, until_silence, max_seconds, start_timeout,
                min_speech, threshold_db, cancel=cancel, lead=lead,
                prompt=prompt, drop_db=drop_db)
        except Exception:
            self._abort_engine()
            raise
        if not job.speech or not pcm:
            self._abort_engine()
            job.mark_done("", speech=False)
            return ""
        if self._early_text is not None:
            job.engine = self._engine.name
            job.mark_done(self._early_text, speech=True)
            return self._early_text
        pcm, kept, _ = trim(pcm)
        if self._engine is not None:
            self._engine.cancel = cancel
        try:
            if self._fallback is not None:
                return self._listen_fallback(job, pcm, kept)
            self._ensure_engine()
            prepared = audio.prepare(
                pcm, self.config.sample_rate, 1, 2, self._rate)
            job.set_audio(prepared, self._rate)
            job.engine = self._engine.name
            job.mark_preparing()
            job.mark_recognizing()
            text = self._engine.recognize(prepared)
        except AsrCancelled:
            if not job.finished():
                job.mark_stopped()
            raise
        except AsrError as exc:
            if not job.finished():
                job.fail(str(exc))
            raise
        except Exception as exc:
            message = "движок: {}".format(exc)
            if not job.finished():
                job.fail(message)
            raise AsrError(message)
        job.mark_done(text, speech=True)
        return text

    def words(self):
        """Слова последнего вопроса со временем; None - движок не умеет."""
        if self.fallback_error is not None or self._engine is None:
            return None
        return getattr(self._engine, "words", None)

    def took(self):
        """Сколько работал движок, для журнала."""
        return getattr(self._engine, "took", "") if self._engine else ""

    def prepare(self):
        """Заранее запустить движок, чтобы первый вопрос не ждал."""
        self._check()
        self._prepare_engine()

    def _prepare_engine(self):
        """Пусть движок грузит модель, пока человек говорит."""
        try:
            self._ensure_engine()
            prepare = getattr(self._engine, "prepare", None)
            if callable(prepare):
                prepare()
        except Exception:
            # Причина повторится при распознавании, там её и обработают.
            pass

    def _abort_engine(self):
        abort = getattr(self._engine, "abort", None)
        if callable(abort):
            abort()

    def _listen_fallback(self, job, pcm, lead):
        """Распознать; при сбое отдать запись запасному движку."""
        job.mark_preparing()
        job.mark_recognizing()
        try:
            self._ensure_engine()
            job.engine = self._engine.name
            if self._early is not None and self._early.error is not None:
                raise self._early.error     # второй раз ждать сбоя незачем
            text = self._engine.recognize(pcm)
        except AsrCancelled:
            job.mark_stopped()
            raise
        except Exception as exc:
            self.fallback_error = str(exc)
            if self._fallback_engine is None:
                engine = get_engine(self._fallback)
                engine.open(language=self.config.language,
                            sample_rate=self.config.sample_rate,
                            **self._fallback_options)
                self._fallback_engine = engine
            job.engine = self._fallback_engine.name
            tail = int(SHORT_LEAD_SECONDS * self.config.sample_rate) * 2
            text = self._fallback_engine.recognize(
                pcm[max(0, lead - tail):])
        job.mark_done(text, speech=True)
        return text

    # --- управление ------------------------------------------------

    def stop(self):
        """Отменить текущую задачу; `True`, если что-то остановлено."""
        self._check()
        job = self._pending[0] if self._pending else None
        if job is not None and not job.finished():
            job.mark_stopped()
            self._pending = None
            return True
        job = self._last_job
        if job is not None and not job.finished():
            job.mark_stopped()
            return True
        return False

    def close(self):
        """Закрыть движок и освободить ресурсы."""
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
            if self._fallback_engine is not None:
                try:
                    self._fallback_engine.close()
                except Exception:
                    pass
            self._fallback_engine = None
            self._engine = None
            self._pending = None
            self._closed = True
        return True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
