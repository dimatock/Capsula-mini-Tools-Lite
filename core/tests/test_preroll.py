import contextlib
import io
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from array import array
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))

from micro_agent.address import cut_name, split_words
from micro_agent.agent import Agent, build_speech
from micro_agent.adapters.assistant import LlmAssistant
from micro_agent.core import events as ev
from micro_agent.core.events import Event
from micro_agent.core.state import STATE_BASE, STATE_BT_MODE, STATE_MEDIA
from micro_agent.modules.speech import Speech
from micro_agent.settings import Settings
from micro_asr import ASR, AsrCancelled, AsrError, Engine, register_engine
from micro_asr.engines.base import AudioFormat
from micro_asr.engines.tinyasr import TinyAsrEngine, parse_words
from micro_llm import LlmClient
from micro_ww import ww

NAMES = ["морти"]


def sound(ms, level=3000):
    return array("h", [level, -level] * (ms * 8)).tobytes()


class Mic:
    def __init__(self, *chunks):
        data = b"".join(chunks)
        self.data = [data[i:i + 640] for i in range(0, len(data), 640)]
        self.closed = False

    def open(self, rate=16000, channels=1):
        return self

    def read(self, size=None):
        return self.data.pop(0) if self.data else sound(20, 0)

    def close(self):
        self.closed = True


class FakeEngine(Engine):
    def __init__(self, name, text="", error=None, words=None):
        Engine.__init__(self)
        self.name = name
        self.text = text
        self.error = error
        self.got = []
        self.calls = []
        if words is not None:
            self.words = words

    def open(self, language=None, sample_rate=16000, **options):
        self._opened = True

    def format(self):
        return AudioFormat(16000)

    def capabilities(self):
        return {"words": True}

    def prepare(self):
        self.calls.append("prepare")

    def abort(self):
        self.calls.append("abort")

    def recognize(self, pcm):
        self.got.append(pcm)
        if self.error is not None:
            raise self.error
        return self.text


class SplitTest(unittest.TestCase):
    def words(self, text):
        return parse_words("\n".join(
            "{} {} {}".format(item.split("@")[1], item.split("@")[1],
                              item.split("@")[0])
            for item in text.split()))

    def check(self, text, wake, before, after):
        self.assertEqual(split_words(self.words(text), wake, NAMES),
                         (before, after))

    def test_name_in_the_middle(self):
        text = ("были@0.36 в@0.52 Таиланде.@0.60 Морти,@1.40 а@1.92 "
                "что@2.08 с@2.24 погодой?@2.40")
        # Модели откликаются через 0,33-0,84 с после начала имени.
        for wake in (1.75, 1.95, 2.2, 2.4):
            self.check(text, wake, "были в Таиланде.", "а что с погодой?")

    def test_misheard_name_is_found_by_time(self):
        for wake in (1.8, 1.95, 2.1):
            self.check("хлеб.@0.88 Можете@1.40 включи@1.68 радио.@2.12",
                       wake, "хлеб.", "включи радио.")
        self.check("Локти@1.44 а@1.9 что@2.0", 2.1, "", "а что")

    def test_earlier_mention_is_a_talk(self):
        self.check("Морти@0.2 глухой.@0.6 Морти@3.0 стоп@3.5", 3.7,
                   "Морти глухой.", "стоп")

    def test_name_glued_to_command(self):
        self.check("сказал.@0.92 Мортистоп.@1.40", 2.1, "сказал.", "стоп")
        self.check("Мортия,@1.40 включи@2.5", 2.1, "", "включи")

    def test_missing_name(self):
        self.check("хлеб@0.2 погода@2.04 в@2.4", 2.1, "хлеб", "погода в")
        self.check("", 2.1, "", "")

    def test_lone_dash_is_not_a_word(self):
        self.check("Морти@1.4 —@1.9 стоп.@2.0", 2.1, "", "стоп.")
        self.check("Морти@1.4 —@1.9", 2.1, "", "")

    def test_strip_takes_only_ascii(self):
        # MicroPython отрезает байты: слово на «р» после `strip("—")`
        # становится битой строкой, и вопрос пропадает.
        for path in (ROOT / "bins" / "micro_p_libs").rglob("*.py"):
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip().startswith("#"):
                    continue
                for found in re.findall(r"strip\(([^)]*)", line):
                    self.assertTrue(found.isascii(),
                                    "{}: {}".format(path, line))

    def test_name_of_two_words(self):
        for text, before in (("Окей,@1.0 Валера,@1.4 погода?@2.0", ""),
                             ("Ну@0.5 окей@1.0 Валера@1.4 погода?@2.0", "Ну")):
            self.assertEqual(
                split_words(self.words(text), 2.1, ["окей валера", "валера"]),
                (before, "погода?"))

    def test_only_name(self):
        self.check("в@0.5 Таиланде.@0.6 Морти.@1.4", 2.1,
                   "в Таиланде.", "")

    def test_text_without_time(self):
        self.assertEqual(cut_name("хлеб Марти, включи радио", NAMES),
                         "включи радио")
        self.assertEqual(cut_name("можете включить радио", NAMES),
                         "можете включить радио")


class DetachTest(unittest.TestCase):
    def test_source_stays_open_with_last_sound(self):
        chunks = [sound(20, level) for level in range(1, 31)]
        mic = Mic(*chunks)
        word = ww.WakeWord(engine="fake", mic=mic, threshold=0.5, window=1,
                           preroll_ms=100, engine_options={
                               "probabilities": [0.0] * 9 + [1.0]})
        event = None
        while event is None:
            event = word.listen(timeout=0)
        left = len(mic.data)
        source, pcm = word.detach()
        self.assertIs(source, mic)
        self.assertFalse(mic.closed)
        used = 30 - left
        self.assertEqual(pcm, b"".join(chunks[used - 5:used]))
        word.start()
        self.assertEqual(word.detach()[1], b"")

    def test_no_preroll_keeps_nothing(self):
        word = ww.WakeWord(engine="fake", mic=Mic(sound(200)),
                           engine_options={"probabilities": [0.0]})
        word.listen(timeout=0)
        self.assertEqual(word.detach()[1], b"")


class ListenTest(unittest.TestCase):
    def asr(self, mic, engine, fallback=None):
        return ASR(engine=engine, mic=mic, fallback=fallback)

    def listen(self, asr, **options):
        values = {"until_silence": 0.3, "min_speech": 0.1,
                  "start_timeout": 2.0, "max_seconds": 5.0}
        values.update(options)
        return asr.listen(**values)

    def test_lead_goes_first(self):
        engine = FakeEngine("one", "да")
        mic = Mic(sound(300, 200))
        prompts = []
        text = self.listen(self.asr(mic, engine), lead=sound(1000, 5000),
                           prompt=lambda: prompts.append(1))
        self.assertEqual(text, "да")
        self.assertTrue(engine.got[0].startswith(
            sound(1000, 5000) + sound(300, 200)))
        self.assertEqual(engine.calls, ["prepare"])
        self.assertEqual(prompts, [])

    def test_question_after_a_pause(self):
        # Отзвук имени после срабатывания - ещё не вопрос.
        for echo in (0, 40, 100):
            engine = FakeEngine("one", "да")
            mic = Mic(sound(echo), sound(2000, 0), sound(300))
            prompts = []
            self.assertEqual(self.listen(
                self.asr(mic, engine), lead=sound(1000), min_speech=0.13,
                prompt=lambda: prompts.append(1)), "да")
            self.assertEqual(len(prompts), 1)

    def test_silence_does_not_repeat_the_last_timing(self):
        engine = FakeEngine("tinyasr", "стоп")
        engine.took = "load 5 decode 7 wait 9"
        asr = self.asr(Mic(sound(1000, 0)), engine)
        self.assertEqual(self.listen(asr, start_timeout=0.3), "")
        self.assertEqual(engine.got, [])
        self.assertEqual(asr.took(), "")

    def test_engine_without_word_times_gets_a_short_lead(self):
        engine = FakeEngine("one", "да")
        engine.capabilities = lambda: {}
        asr = self.asr(Mic(sound(300)), engine)
        self.listen(asr, lead=sound(5000, 7))
        self.assertAlmostEqual(len(engine.got[0]) / 32000.0, 1.6, delta=0.1)
        self.assertEqual(asr.lead_seconds, 1.0)

    def test_long_question_shortens_the_lead(self):
        for speech, spare, lead in ((11000, None, 3.0), (20000, None, 1.0),
                                    (20000, FakeEngine("two", "да"), 1.0)):
            engine = FakeEngine("one", "да")
            engine.max_seconds = lambda: 15.0
            asr = self.asr(Mic(sound(speech)), engine, fallback=spare)
            self.listen(asr, lead=sound(5000, 7), max_seconds=25.0,
                        until_silence=1.0)
            self.assertAlmostEqual(asr.lead_seconds, lead, delta=0.1)
            if spare is None:
                self.assertLessEqual(len(engine.got[0]), 15.1 * 32000)

    def test_cancel_reaches_the_engine_without_fallback(self):
        engine = FakeEngine("one", error=AsrCancelled("стоп"))
        asr = self.asr(Mic(sound(300)), engine)
        cancel = lambda: False
        with self.assertRaises(AsrCancelled):
            self.listen(asr, cancel=cancel)
        self.assertIs(engine.cancel, cancel)
        self.assertEqual(asr.status()["state"], "stopped")

    def test_start_failure_goes_to_fallback(self):
        main = FakeEngine("one", error=AsrError("нет памяти"))
        main.prepare = mock.Mock(side_effect=OSError(11))
        asr = self.asr(Mic(sound(300)), main, fallback=FakeEngine("two", "да"))
        self.assertEqual(self.listen(asr), "да")

    def test_signal_once_and_not_taken_for_speech(self):
        engine = FakeEngine("one", "да")
        mic = Mic(sound(700, 0))
        prompts = []

        def prompt():
            prompts.append(len(mic.data))
            mic.data = [sound(20)] * 8 + mic.data

        text = self.listen(self.asr(mic, engine), lead=sound(1000, 0),
                           prompt=prompt)
        self.assertEqual(len(prompts), 1)
        self.assertEqual(text, "")
        self.assertEqual(engine.calls, ["prepare", "abort"])

    def test_fallback_gets_a_short_lead(self):
        main = FakeEngine("one", error=AsrError("упал"))
        spare = FakeEngine("two", "включи радио")
        asr = self.asr(Mic(sound(300)), main, fallback=spare)
        self.assertEqual(self.listen(asr, lead=sound(4000, 7)),
                         "включи радио")
        self.assertEqual(len(main.got[0]) - len(spare.got[0]), 3 * 32000)
        self.assertEqual(asr.fallback_error, "упал")
        self.assertIsNone(asr.words())

    def test_cancel_stops_the_program(self):
        engine = FakeEngine("one")
        asr = self.asr(Mic(), engine)
        with self.assertRaises(AsrCancelled):
            self.listen(asr, cancel=lambda: True)
        self.assertEqual(engine.calls, ["prepare", "abort"])

    def test_noise_far_below_speech_is_silence(self):
        for drop, seconds in ((25.0, 0.8), (None, 5.0)):
            engine = FakeEngine("one", "да")
            mic = Mic(sound(400, 10000), sound(9000, 200))
            self.listen(self.asr(mic, engine), threshold_db=-55.0,
                        drop_db=drop)
            self.assertAlmostEqual(len(engine.got[0]) / 32000.0, seconds,
                                   delta=0.15)


PROGRAM = """
while :; do
    while [ ! -f "$3" ]; do sleep 0.01; done
    S=$(wc -c < "$3"); rm "$3"
    printf "# load 5 decode 7\\n0.10 0.50 Морти,\\n0.60 0.90 $S\\n" > "$4.part"
    mv "$4.part" "$4"
    [ "$8" = 1 ] || exit 0
done
"""


class ProgramTest(unittest.TestCase):
    """Движок с подставной программой вместо настоящей."""

    def engine(self, script, **options):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        program = self.folder / "program"
        program.write_text("#!/bin/sh\n" + script)
        program.chmod(program.stat().st_mode | stat.S_IXUSR)
        for name in ("model", "vad"):
            (self.folder / name).write_text("x")
        (self.folder / "work").mkdir()
        engine = TinyAsrEngine()
        engine.open(program=str(program), model=str(self.folder / "model"),
                    vad=str(self.folder / "vad"),
                    work=str(self.folder / "work"), **options)
        self.addCleanup(engine.close)
        return engine

    def left(self):
        return os.listdir(self.folder / "work")

    def test_words(self):
        for keep in (False, True):
            engine = self.engine(PROGRAM, keep=keep)
            pids = set()
            for size in (3200, 6400):
                engine.prepare()
                pids.add(engine._pid())
                self.assertEqual(engine.recognize(bytes(size)),
                                 "Морти, {}".format(size))
                self.assertEqual(engine.words[0], (0.1, 0.5, "Морти,"))
                self.assertIn("load 5 decode 7 wait", engine.took)
                engine.abort()
                if not keep:
                    self.assertEqual(self.left(), [])
            self.assertEqual(len(pids), 1 if keep else 2)
            self.assertEqual(engine._task is not None, keep)
            engine.close()
            self.assertEqual(self.left(), [])

    def test_dead_program_is_started_again(self):
        engine = self.engine(PROGRAM)
        engine.prepare()
        os.kill(engine._pid(), 9)
        while engine._alive():
            time.sleep(0.01)
        engine.prepare()
        self.assertEqual(engine.recognize(bytes(320)), "Морти, 320")

    def test_program_that_dies_while_loading_is_started_once(self):
        engine = self.engine('echo x >> "${0%/*}/starts"; exit 1\n')
        engine.prepare()
        while engine._alive():
            time.sleep(0.01)
        with self.assertRaises(AsrError):
            engine.recognize(bytes(320))
        self.assertEqual((self.folder / "starts").read_text(), "x\n")

    def test_foreign_process_with_our_pid_survives(self):
        engine = self.engine(PROGRAM)
        engine.prepare()
        os.kill(engine._pid(), 9)
        other = subprocess.Popen(["sleep", "30"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        Path(engine._task + ".pid").write_text(str(other.pid))
        self.assertFalse(engine._alive())
        engine.close()
        self.assertIsNone(other.poll())

    def test_no_pid_file_no_program(self):
        engine = self.engine(PROGRAM)
        engine._work = str(self.folder / "нет такой папки")
        with self.assertRaisesRegex(AsrError, "не запустился"):
            engine.prepare()
        self.assertIsNone(engine._task)

    def test_cancel_keeps_a_fresh_program(self):
        engine = self.engine("while :; do sleep 0.05; done\n")
        engine.prepare()
        first = engine._pid()
        engine.cancel = lambda: True
        with self.assertRaises(AsrCancelled):
            engine.recognize(bytes(3200))
        self.assertTrue(engine._alive())
        self.assertNotEqual(engine._pid(), first)

    def test_crash_is_reported(self):
        engine = self.engine("echo 'мало памяти' >&2; exit 1\n")
        with self.assertRaisesRegex(AsrError, "мало памяти"):
            engine.recognize(bytes(3200))
        self.assertEqual(self.left(), [])

    def test_hang_and_cancel(self):
        engine = self.engine("while :; do sleep 0.05; done\n", keep=False)
        with mock.patch("micro_asr.engines.tinyasr.WAIT_SECONDS", 0.1):
            with self.assertRaisesRegex(AsrError, "нет ответа"):
                engine.recognize(bytes(3200))
        engine.cancel = lambda: True
        with self.assertRaises(AsrCancelled):
            engine.recognize(bytes(3200))
        self.assertEqual(self.left(), [])

    def test_long_recording_and_missing_model(self):
        engine = self.engine(PROGRAM, max_seconds=1.0)
        engine.prepare()
        with self.assertRaisesRegex(AsrError, "длиннее"):
            engine.recognize(bytes(64000))
        self.assertTrue(engine._alive())
        with self.assertRaisesRegex(AsrError, "нет файла"):
            TinyAsrEngine().open(program="/нет")


class Word:
    """Ключевая фраза: сработала и отдала микрофон."""

    def __init__(self, mic, lead):
        self.mic = mic
        self.lead = lead
        self.started = 0
        self.stopped = 0

    def listen(self, timeout=None):
        return {"average": 1.0}

    def detach(self):
        return self.mic, self.lead

    def take_stats(self):
        return {}

    def stop(self):
        self.stopped += 1

    def start(self):
        self.started += 1


def quiet(function, *args, **options):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = function(*args, **options)
    return result, out.getvalue()


class SpeechTest(unittest.TestCase):
    def speech(self, words, error=None, spare=None):
        self.engine = FakeEngine("one", " ".join(w[2] for w in words),
                                 error=error, words=words)
        self.spare = FakeEngine("two", spare)
        register_engine("test_one", lambda: self.engine, replace=True)
        register_engine("test_two", lambda: self.spare, replace=True)
        self.mic = Mic(sound(300))
        speech = Speech(ww=Word(self.mic, sound(2100)), preroll=5.0,
                        names=NAMES, asr_engine="test_one", asr_silence=0.3,
                        max_seconds=5.0,
                        asr_fallback=None if spare is None else "test_two")
        return speech.open()

    def test_question_and_talk_before_it(self):
        speech = self.speech([(0.5, 0.9, "Таиланд."), (1.4, 1.8, "Морти,"),
                              (1.9, 2.4, "погода?")])
        speech.wait_keyword()
        self.assertTrue(speech.holding())
        text, log = quiet(speech.capture)
        self.assertEqual((text, speech.heard), ("погода?", "Таиланд."))
        self.assertNotIn("Таиланд", log)
        self.assertTrue(self.mic.closed)
        self.assertFalse(speech.holding())
        # Микрофон фразы до ответа не открываем: это 0,3 с.
        self.assertEqual(speech._ww.started, 0)
        self.assertEqual(len(self.engine.got), 1)

    def test_name_that_was_not_recognized(self):
        speech = self.speech([])
        speech.wait_keyword()
        prompts = []
        with mock.patch.object(speech._asr, "_open_mic",
                               side_effect=[self.mic, Mic(sound(300))]):
            quiet(speech.capture, prompt=lambda: prompts.append(1))
        self.assertEqual((len(self.engine.got), len(prompts)), (2, 1))

    def test_silence_after_the_signal_ends_the_turn(self):
        speech = self.speech([])
        self.mic.data = []
        speech.wait_keyword()
        prompts = []
        text, _log = quiet(speech.capture, prompt=lambda: prompts.append(1))
        self.assertEqual((text, len(prompts), self.engine.got), ("", 1, []))

    def test_only_name_waits_for_the_question(self):
        speech = self.speech([(1.4, 1.8, "Морти.")])
        speech.wait_keyword()
        prompts = []
        with mock.patch.object(speech._asr, "_open_mic",
                               side_effect=[self.mic, Mic(sound(300))]):
            quiet(speech.capture, prompt=lambda: prompts.append(1))
        self.assertEqual(len(self.engine.got), 2)
        self.assertEqual(len(prompts), 1)

    def test_fallback_has_no_talk(self):
        speech = self.speech([], error=AsrError("нет памяти"),
                             spare="хлеб Морти, включи радио")
        speech.wait_keyword()
        text, log = quiet(speech.capture)
        self.assertEqual((text, speech.heard), ("включи радио", ""))
        self.assertIn("ASR fallback test_two: нет памяти", log)

    def test_stop_closes_the_microphone(self):
        for name in ("stop", "pause", "close"):
            speech = self.speech([])
            speech.wait_keyword()
            getattr(speech, name)()
            self.assertTrue(self.mic.closed)
            self.assertFalse(speech.holding())

    def test_settings(self):
        speech = build_speech(Settings.from_text(
            "[ww]\nmodel=/x/1_Морти.json\n[asr]\nengine=tinyasr\n"
            "fallback=yandexv1\npreroll=5\nthreads=2\n"))
        self.assertEqual(speech.preroll, 5.0)
        self.assertEqual(speech.asr_fallback, "yandexv1")
        self.assertEqual(speech.asr_options, {"threads": 2, "keep": True})
        self.assertIn("морти", speech.names)
        speech = build_speech(Settings.from_text(""))
        self.assertEqual((speech.preroll, speech.asr_fallback,
                          speech.asr_options), (0.0, None, {}))


class AgentTest(unittest.TestCase):
    def agent(self, text, heard="", holding=True, state=STATE_BASE):
        class Talk:
            def __init__(self):
                self.heard = ""
                self.stops = 0
                self.options = None

            def holding(self):
                return holding

            def stop(self):
                self.stops += 1

            def capture(self, **options):
                self.options = options
                self.stopped_before = self.stops
                self.heard = heard
                return text

        class Audio:
            acks = 0

            def ack(self):
                self.acks += 1

            def bt_audio(self):
                return False

            def bt_suspend(self):
                pass

        asked = []

        class Helper:
            def ask(self, text, heard=""):
                asked.append((text, heard))
                return "Ответ."

        self.talk, self.audio, self.asked = Talk(), Audio(), asked
        agent = Agent(names=["Морти"])
        agent.attach(audio=self.audio, speech=self.talk, assistant=Helper())
        agent.state.state = state
        with contextlib.redirect_stdout(io.StringIO()) as out:
            agent.handle(Event(ev.KEYWORD_DETECTED))
            for _ in range(3):
                agent.handle([])
        self.log = out.getvalue()
        return agent

    def test_talk_reaches_the_model_but_not_the_log(self):
        self.agent("а что с погодой?", "Мы были в Таиланде.")
        self.assertEqual(self.asked,
                         [("а что с погодой?", "Мы были в Таиланде.")])
        self.assertNotIn("Таиланд", self.log)
        self.assertEqual(self.audio.acks, 0)
        self.assertEqual(self.talk.stopped_before, 0)
        self.talk.options["prompt"]()
        self.assertEqual(self.audio.acks, 1)

    def test_song_before_the_name_is_dropped(self):
        for mode in (STATE_MEDIA, STATE_BT_MODE):
            self.agent("что это?", "белые розы", state=mode)
            self.assertEqual(self.asked, [("что это?", "")])

    def test_command_ignores_the_talk(self):
        self.agent("стоп", "включи радио джаз")
        self.assertEqual(self.asked, [])
        self.assertIn("STOP all", self.log)

    def test_without_preroll_nothing_changes(self):
        self.agent("привет", holding=False)
        self.assertEqual(self.audio.acks, 1)
        self.assertEqual(self.talk.stopped_before, 1)
        self.assertNotIn("prompt", self.talk.options)
        self.assertEqual(self.asked, [("привет", "")])


class HistoryTest(unittest.TestCase):
    def test_talk_is_not_remembered(self):
        client = LlmClient(engine="fake", system="Правила.")
        client.open()
        seen = []
        complete = client.engine().complete
        client.engine().complete = lambda messages: (
            seen.append(messages), complete(messages))[1]
        LlmAssistant(client).ask("а что с погодой?", heard="Таиланд")
        self.assertIn("Таиланд", seen[0][-1]["content"])
        self.assertIn("а что с погодой?", seen[0][-1]["content"])
        self.assertNotIn("Таиланд", seen[0][0]["content"])
        history = client.session().history()
        self.assertEqual(history[0]["content"], "а что с погодой?")


if __name__ == "__main__":
    unittest.main()
