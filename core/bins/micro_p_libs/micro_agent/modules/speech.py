"""Речь: `micro_ww` ждёт фразу, `micro_asr` распознаёт вопрос.

Микрофон один на процесс, поэтому владение переключается явно:
`ww` слушает → на фразе останавливается → `asr` пишет вопрос →
следующий `wait_keyword()` снова запускает `ww`. Библиотеки импортируются
лениво.
"""

import time

from micro_agent.address import cut_name, split_words
from micro_agent.errors import AgentError
from micro_agent.phrase import is_finished

DEFAULT_MODEL = "/home/microp/micro_ww/models/hey_jarvis.json"
DEFAULT_MIC_SOURCE = "mics"
# Как слушать ключевую фразу поверх своего радио.
MUSIC_FRONT_REAR = "front_rear"   # передние микрофоны минус задние
MUSIC_SPEEX = "speex"             # заводское эхоподавление
MUSIC_MONO = "mono"               # как без музыки
# speex отдаёт звук рывками, а очередь - 4 окна: на стенде 80 мс не
# хватало, 240 мс хватило.
SPEEX_WINDOW_MS = 60
# Как часто писать в журнал, что слышит модель.
STATS_MS = 10000
# Без радио пишем, только если есть потери или модель почти сработала.
STATS_BEST = 0.5
DEFAULT_ASR_ENGINE = "yandexv1"
DEFAULT_MAX_SECONDS = 25.0
DEFAULT_ASR_THRESHOLD_DB = -48.0
DEFAULT_ASR_MIN_SPEECH = 0.15
DEFAULT_ASR_SILENCE = 0.8
# Под радио звук идёт через автоусиление, и тишина бывает громче порога:
# концом фразы считается и то, что на столько тише речи.
MUSIC_DROP_DB = 25.0


def _max_seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AgentError("max_seconds должен быть числом")
    value = float(value)
    if value <= 0:
        raise AgentError("max_seconds должен быть больше нуля")
    return value


def _now_ms():
    ticks = getattr(time, "ticks_ms", None)
    if ticks is not None:
        return int(ticks())
    return int(time.monotonic() * 1000)


def _number(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AgentError("{} должен быть числом".format(name))
    value = float(value)
    if value != value or value < low or value > high:
        raise AgentError("{} вне допустимого диапазона".format(name))
    return value


class HeldMic:
    """Уже открытый микрофон ключевой фразы как источник для `ASR`."""

    def __init__(self, source):
        self._source = source

    def open(self, rate=16000, channels=1):
        return self

    def read(self, size=None):
        return self._source.read()

    def close(self):
        return self._source.close()


class Speech:
    """Ключевая фраза и запись вопроса.

    С `preroll` микрофон между фразой и вопросом не закрывается, а
    последние `preroll` секунд тоже распознаются: команду можно говорить
    сразу после имени. Слова до имени остаются в `heard`.
    """

    def __init__(self, ww=None, asr=None, model=DEFAULT_MODEL,
                 mic_source=DEFAULT_MIC_SOURCE,
                 asr_engine=DEFAULT_ASR_ENGINE,
                 max_seconds=DEFAULT_MAX_SECONDS,
                 asr_threshold_db=DEFAULT_ASR_THRESHOLD_DB,
                 asr_min_speech=DEFAULT_ASR_MIN_SPEECH,
                 asr_silence=DEFAULT_ASR_SILENCE, asr_quick=0.0,
                 threshold=None, window=None, cooldown_ms=None,
                 music_mic=MUSIC_MONO,
                 music_threshold=None, music_window=None,
                 confirm_model=None, confirm_threshold=None,
                 confirm_mode=None, confirm_floor=None,
                 preroll=0.0, names=(), asr_fallback=None,
                 asr_options=None,
                 ww_factory=None, asr_factory=None):
        self._ww = ww
        self._asr = asr
        self.model = str(model)
        self.mic_source = str(mic_source)
        self.asr_engine = str(asr_engine)
        self.max_seconds = _max_seconds(max_seconds)
        self.asr_threshold_db = _number(
            asr_threshold_db, "asr_threshold_db", -120.0, 0.0)
        self.asr_min_speech = _number(
            asr_min_speech, "asr_min_speech", 0.01, 10.0)
        self.asr_silence = _number(
            asr_silence, "asr_silence", 0.1, 10.0)
        # Столько тишины хватает, если фраза звучит законченной; 0 - всегда
        # ждать `asr_silence`.
        self.asr_quick = _number(asr_quick, "asr_quick", 0.0, 10.0)
        self.threshold = threshold
        self.window = window
        self.cooldown_ms = cooldown_ms
        self.music_mic = str(music_mic)
        # Под радио - свои порог и окно; None - как обычно.
        self.music_threshold = (
            threshold if music_threshold is None else music_threshold)
        self.music_window = window if music_window is None else music_window
        # Вторая модель: `both` - без её согласия фраза не засчитывается,
        # `any` - хватает любой из двух, но вторая будит, только если
        # основная тоже дала хотя бы `confirm_floor`.
        self.confirm_model = str(confirm_model or "").strip() or None
        self.confirm_threshold = confirm_threshold
        self.confirm_mode = confirm_mode
        self.confirm_floor = confirm_floor
        self._confirm_error = None
        self.preroll = _number(preroll, "preroll", 0.0, 10.0)
        self.names = list(names)
        self.asr_fallback = str(asr_fallback or "").strip() or None
        self.asr_options = dict(asr_options or {})
        self.heard = ""
        # Последний вопрос: когда замолчали, сколько после этого писали
        # тишину и сколько ещё ждали разбора.
        self.silent_ms = 0
        self.quiet_ms = 0
        self.wait_ms = 0
        self._held = None
        self._held_ms = 0
        self._held_music = False
        self._lead = b""
        self._stats_ms = None
        self._music = False
        self._music_failed = False
        self._ww_factory = ww_factory
        self._asr_factory = asr_factory
        self._paused = False
        self._opened = False

    def _make_ww(self):
        from micro_ww import WakeWord
        from micro_ww.sources.mic import MicroHalMic
        options = {
            "engine": "microwakeword",
            "model": self.model,
            "mic": lambda: MicroHalMic(**self._ww_mic()),
        }
        if self.threshold is not None:
            options["threshold"] = self.threshold
        if self.window is not None:
            options["window"] = self.window
        if self.cooldown_ms is not None:
            options["cooldown_ms"] = self.cooldown_ms
        if self.confirm_model is not None:
            options["confirm_model"] = self.confirm_model
            options["confirm_threshold"] = self.confirm_threshold
            options["confirm_mode"] = self.confirm_mode
            options["confirm_floor"] = self.confirm_floor
        if self.preroll:
            options["preroll_ms"] = int(self.preroll * 1000)
        return WakeWord(**options)

    def _ww_mic(self):
        """Откуда брать звук для ключевой фразы сейчас."""
        if not self._music:
            return {"source": self.mic_source}
        if self.music_mic == MUSIC_SPEEX:
            return {"source": MUSIC_SPEEX, "window_ms": SPEEX_WINDOW_MS}
        return {"source": self.mic_source, "spatial": True}

    def _make_asr(self):
        from micro_asr import ASR
        from micro_asr.sources.mic import MicroHalMic
        options = {}
        if self.asr_fallback is not None:
            options["fallback"] = self.asr_fallback
        if self.asr_options:
            options["engine_options"] = self.asr_options

        def mic():
            source, self._held = self._held, None
            if source is not None:
                return HeldMic(source)
            return MicroHalMic(source=self.mic_source, settle_ms=0)

        return ASR(engine=self.asr_engine, mic=mic, **options)

    def open(self):
        if self._opened:
            return self
        if self._ww is None:
            try:
                self._ww = (self._ww_factory() if self._ww_factory
                            else self._make_ww())
            except Exception as exc:
                raise AgentError("micro_ww: {}".format(exc))
        if self._asr is None:
            try:
                self._asr = (self._asr_factory() if self._asr_factory
                             else self._make_asr())
            except Exception as exc:
                raise AgentError("micro_asr: {}".format(exc))
        prepare = getattr(self._asr, "prepare", None)
        if callable(prepare) and self.asr_options.get("keep"):
            prepare()
        self._opened = True
        return self

    def _require(self):
        if not self._opened:
            raise AgentError("речь не открыта")

    def set_music(self, playing):
        """Играет ли своё радио: тогда слушать через `music_mic`."""
        self._require()
        if not playing:
            self._music_failed = False
        music = bool(playing and not self._music_failed
                     and self.music_mic != MUSIC_MONO
                     and self.mic_source == DEFAULT_MIC_SOURCE)
        if music == self._music:
            return music
        self._music = music
        try:
            # Источник откроется заново в следующем wait_keyword().
            self._ww.stop()
            self._ww.tune(
                self.music_threshold if music else self.threshold,
                self.music_window if music else self.window)
        except Exception as exc:
            raise AgentError("ключевое слово: {}".format(exc))
        self._stats_ms = None
        print("WW mic", self.music_mic if music else MUSIC_MONO)
        return music

    def _log_stats(self):
        """Раз в `STATS_MS`: лучшая оценка модели, громкость, потери."""
        now = _now_ms()
        if self._stats_ms is None:
            self._stats_ms = now
            self._ww.take_stats()
            return
        if 0 <= now - self._stats_ms < STATS_MS:
            return
        self._stats_ms = now
        stats = self._ww.take_stats()
        if (not self._music and not stats["lost_ms"]
                and stats["best"] < STATS_BEST):
            return
        level = stats["level"]
        print("WW stats", self.music_mic if self._music else MUSIC_MONO,
              "best {:.2f}".format(stats["best"]),
              "peak {:.2f}".format(stats["peak"]),
              "level", "-" if level is None else int(level),
              "lost", stats["lost_ms"],
              "away", stats["away_ms"],
              "read", stats["read_ms"])

    def _log_confirm(self):
        """Слова, на которых модели разошлись, и сбой второй модели."""
        if self.confirm_model is None:
            return
        for item in self._ww.take_rejects():
            level = item["level"]
            print("WW blocked {:.2f}".format(item["average"]),
                  "level", "-" if level is None else int(level),
                  "confirm {:.2f}".format(item["confirm"]))
        error = self._ww.confirm_error
        if error is not None and error != self._confirm_error:
            print("WW confirm failed:", error)
        self._confirm_error = error

    def wait_keyword(self, timeout=None):
        """Ждать ключевую фразу; вернуть событие или None."""
        self._require()
        try:
            event = self._ww.listen(timeout=timeout)
        except Exception as exc:
            if self._music:
                # Не прерывать радио: до его остановки слушать как обычно.
                print("WW mic", self.music_mic, "failed:", str(exc))
                self.set_music(False)
                self._music_failed = True
                return None
            raise AgentError("ключевое слово: {}".format(exc))
        self._log_confirm()
        if event is not None:
            if self.preroll:
                self._held, self._lead = self._ww.detach()
                self._held_ms = _now_ms()
                self._held_music = self._music
            else:
                self._ww.stop()
            self._stats_ms = None
            return event
        self._log_stats()
        return None

    def holding(self):
        """Микрофон открыт и ждёт продолжения фразы."""
        return self._held is not None

    def _drop_held(self):
        source, self._held = self._held, None
        self._lead = b""
        if source is not None:
            try:
                source.close()
            except Exception:
                pass

    def _split(self, text):
        """`(разговор до имени, вопрос)`."""
        words = getattr(self._asr, "words", None)
        words = words() if callable(words) else None
        if words is None:
            return "", cut_name(text, self.names)
        return split_words(words, self._asr.lead_seconds, self.names)

    def _finished(self, text):
        """Закончена ли фраза; `None` - слов нет, это был шум."""
        return is_finished(text, self.names) if text else None

    def _log_asr(self):
        error = getattr(self._asr, "fallback_error", None)
        if error is not None:
            print("ASR fallback", self.asr_fallback + ":", error)
            return
        took = getattr(self._asr, "took", None)
        took = took() if callable(took) else ""
        if took:
            print("ASR took", took)

    def _measure(self):
        """Запомнить, из чего сложилась пауза после вопроса."""
        ended = getattr(self._asr, "ended_ms", 0)
        if not ended:
            return
        self.quiet_ms = int(self._asr.quiet_seconds * 1000)
        self.silent_ms = ended - self.quiet_ms
        self.wait_ms = _now_ms() - ended

    def capture(self, max_seconds=None, cancel=None, prompt=None):
        """Записать и распознать вопрос.

        Ключевую фразу после этого слушает следующий `wait_keyword()`:
        открывать её микрофон до ответа - терять 0,3 с.

        `prompt()` - сигнал «говорите»: он нужен, только если после имени
        замолчали, иначе заглушил бы команду.
        """
        self._require()
        self.heard = ""
        seconds = self.max_seconds if max_seconds is None else _max_seconds(
            max_seconds)
        options = {
            "max_seconds": seconds,
            "threshold_db": self.asr_threshold_db,
            "min_speech": self.asr_min_speech,
            "until_silence": self.asr_silence,
        }
        if cancel is not None:
            options["cancel"] = cancel
        if self.asr_quick:
            options["quick"] = min(self.asr_quick, self.asr_silence)
            options["finished"] = self._finished
        lead = b""
        try:
            if self._held is not None:
                lead, self._lead = self._lead, b""
                prompted = []

                def signal():
                    prompted.append(True)
                    if prompt is not None:
                        prompt()

                print("ASR lead", len(lead) // 32, "gap",
                      _now_ms() - self._held_ms)
                extra = {"lead": lead, "prompt": signal}
                if self._held_music:
                    extra["drop_db"] = MUSIC_DROP_DB
                extra.update(options)

                def finished(text):
                    # Имя могли исказить, поэтому ищем его по времени.
                    text = self._split(text)[1]
                    if not text and not prompted:
                        return False    # после имени ещё подадим сигнал
                    return self._finished(text)

                if self.asr_quick:
                    extra["finished"] = finished
                text = self._asr.listen(**extra)
                self._log_asr()
                if text:
                    self.heard, text = self._split(text)
                if not text and not prompted:
                    # Сказали только имя: вопрос ещё впереди.
                    signal()
                    text = self._asr.listen(**options)
                    self._log_asr()
            else:
                text = self._asr.listen(**options)
                self._log_asr()
            if not text:
                status_getter = getattr(self._asr, "status", None)
                if callable(status_getter):
                    try:
                        status = status_getter()
                        print("ASR empty: speech", status.get("speech"),
                              "bytes", status.get("bytes"),
                              "duration", status.get("duration"))
                    except Exception:
                        pass
            self._measure()
            return text
        except Exception as exc:
            try:
                from micro_asr.errors import AsrCancelled
            except Exception:
                AsrCancelled = ()
            if isinstance(exc, AsrCancelled):
                raise
            raise AgentError("распознавание: {}".format(exc))
        finally:
            self._drop_held()

    def stop(self):
        """Остановить ожидание/захват, не закрывая модули."""
        self._require()
        self._drop_held()
        try:
            self._ww.stop()
        except Exception:
            pass
        try:
            self._asr.stop()
        except Exception:
            pass
        return True

    def pause(self):
        """Не слушать ключевую фразу (mute)."""
        self._require()
        self._drop_held()
        try:
            self._ww.stop()
        except Exception as exc:
            raise AgentError("ключевое слово: {}".format(exc))
        self._paused = True
        return True

    def resume(self):
        """Снова слушать ключевую фразу."""
        self._require()
        try:
            self._ww.start()
        except Exception as exc:
            raise AgentError("ключевое слово: {}".format(exc))
        self._paused = False
        return True

    def close(self):
        if not self._opened:
            return True
        self._drop_held()
        try:
            self._ww.close()
        except Exception:
            pass
        try:
            self._asr.close()
        except Exception:
            pass
        self._opened = False
        return True

    def info(self):
        return {
            "opened": self._opened,
            "model": self.model,
            "mic_source": self.mic_source,
            "asr_engine": self.asr_engine,
            "max_seconds": self.max_seconds,
            "asr_threshold_db": self.asr_threshold_db,
            "asr_min_speech": self.asr_min_speech,
            "asr_silence": self.asr_silence,
            "asr_quick": self.asr_quick,
            "threshold": self.threshold,
            "window": self.window,
            "cooldown_ms": self.cooldown_ms,
            "music_mic": self.music_mic,
            "music_threshold": self.music_threshold,
            "music_window": self.music_window,
            "music": self._music,
            "confirm_model": self.confirm_model,
            "confirm_threshold": self.confirm_threshold,
            "confirm_mode": self.confirm_mode,
            "confirm_floor": self.confirm_floor,
            "preroll": self.preroll,
            "asr_fallback": self.asr_fallback,
        }
