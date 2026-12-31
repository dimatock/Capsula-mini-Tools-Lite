import contextlib
import io
import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_preroll
from test_preroll import PROGRAM, FakeEngine, Mic, sound

from micro_agent.adapters.assistant import LlmAssistant
from micro_agent.agent import Agent, build_speech
from micro_agent.core import events as ev
from micro_agent.core.events import Event
from micro_agent.core.state import (
    STATE_BASE, STATE_ERROR, STATE_SPEAK, StateMachine)
from micro_agent.errors import AgentError
from micro_agent.modules.speech import Speech
from micro_agent.modules.tts import Tts
from micro_agent.phrase import Splitter, is_finished
from micro_agent.reply import Reply
from micro_agent.settings import Settings
from micro_asr import ASR, AsrCancelled, AsrError, register_engine
from micro_llm import LlmClient
from micro_llm.engines.deepseek import DeepSeekEngine
from micro_llm.engines.openai import OpenAiEngine, _merge_calls
from micro_llm.errors import LlmError
from micro_llm.net import http
from micro_tts.engine.base import AudioFormat, Engine
from micro_tts.tts import TTS

SECOND = 32000


class Background(FakeEngine):
    """Движок, который разбирает в фоне за `steps` опросов."""

    def __init__(self, *texts, steps=5, **options):
        FakeEngine.__init__(self, "one", **options)
        self.texts = list(texts)
        self.steps = steps
        self.left = None
        self.fail = None

    def capabilities(self):
        return {"words": True, "background": True}

    def begin(self, pcm):
        if self.left is not None:
            raise AssertionError("прошлая запись ещё разбирается")
        self.got.append(pcm)
        self.left = self.steps

    def poll(self):
        if self.left is None:
            return None
        if self.fail is not None:
            self.left = None
            raise self.fail
        self.left -= 1
        if self.left > 0:
            return None
        self.left = None
        return self.texts.pop(0)

    def wait(self):
        while True:
            text = self.poll()
            if text is not None:
                return text

    def recognize(self, pcm):
        if self.error is not None:
            self.got.append(pcm)
            raise self.error
        if self.left is not None:
            self.wait()
        self.begin(pcm)
        return self.wait()


class EarlyTest(unittest.TestCase):
    def listen(self, engine, *chunks, spare=None, finished=None, **options):
        self.asr = ASR(engine=engine, mic=Mic(*chunks), fallback=spare)
        values = {"until_silence": 1.5, "min_speech": 0.1, "quick": 0.6,
                  "finished": finished or is_finished,
                  "start_timeout": 2.0, "max_seconds": 8.0}
        values.update(options)
        return self.asr.listen(**values)

    def test_finished_question_does_not_wait(self):
        engine = Background("какая погода?")
        self.assertEqual(self.listen(engine, sound(500)), "какая погода?")
        self.assertEqual(len(engine.got), 1)
        self.assertAlmostEqual(self.asr.quiet_seconds, 0.6, delta=0.05)
        self.assertEqual(self.asr.status()["state"], "done")

    def test_slow_decoding_stops_when_the_text_is_ready(self):
        # 50 опросов по 20 мс после 0,3 с тишины.
        self.assertEqual(self.listen(
            Background("да", steps=50), sound(500)), "да")
        self.assertAlmostEqual(self.asr.quiet_seconds, 1.3, delta=0.05)

    def test_open_question_waits_and_reuses_the_text(self):
        for steps in (5, 200):
            engine = Background("какая погода в", steps=steps)
            self.assertEqual(self.listen(engine, sound(500)),
                             "какая погода в")
            self.assertEqual(len(engine.got), 1)
            self.assertAlmostEqual(self.asr.quiet_seconds, 1.5, delta=0.05)

    def test_speech_after_a_pause_is_not_lost(self):
        # Пауза короче `quick`, короткий и долгий разбор.
        for steps in (2, 40):
            engine = Background("какая", "какая погода", steps=steps)
            text = self.listen(engine, sound(500), sound(450, 0), sound(500))
            self.assertEqual(text, "какая погода")
            self.assertEqual(len(engine.got), 2)
            self.assertGreater(len(engine.got[1]), 1.7 * SECOND)

    def test_open_question_goes_on_after_a_long_pause(self):
        engine = Background("погода в", "погода в москве")
        self.assertEqual(self.listen(
            engine, sound(500), sound(1200, 0), sound(500)),
            "погода в москве")

    def test_click_does_not_repeat_the_decoding(self):
        engine = Background("погода в")
        self.listen(engine, sound(500), sound(400, 0), sound(20))
        self.assertEqual(len(engine.got), 1)

    def test_limit_of_the_recording(self):
        engine = Background(*["раз"] * 20, steps=2)
        self.assertEqual(self.listen(
            engine, *[sound(400), sound(400, 0)] * 10, max_seconds=3.0),
            "раз")

    def test_crash_goes_to_the_spare_engine_at_once(self):
        engine = Background("да")
        engine.fail = AsrError("упал")
        spare = FakeEngine("two", "включи радио")
        self.assertEqual(self.listen(engine, sound(500), spare=spare),
                         "включи радио")
        self.assertEqual(len(engine.got), 1)
        self.assertEqual(self.asr.fallback_error, "упал")

    def test_crash_without_a_spare_engine_tries_the_whole_recording(self):
        engine = Background("да")
        engine.fail = AsrError("упал")
        whole = mock.Mock(return_value="всё")
        engine.recognize = whole
        self.assertEqual(self.listen(engine, sound(500)), "всё")
        self.assertAlmostEqual(len(whole.call_args[0][0]) / SECOND, 2.0,
                               delta=0.1)

    def test_cancel(self):
        engine = Background("да", steps=1000)
        calls = []

        def cancel():
            calls.append(1)
            return len(calls) > 90

        with self.assertRaises(AsrCancelled):
            self.listen(engine, sound(500), cancel=cancel)
        self.assertEqual(engine.calls[-1], "abort")

    def test_lead(self):
        engine = Background("да")
        engine.max_seconds = lambda: 4.0
        self.listen(engine, sound(1500), lead=sound(5000, 7))
        self.assertLessEqual(len(engine.got[0]), 4.01 * SECOND)
        self.assertAlmostEqual(self.asr.lead_seconds, 2.2, delta=0.1)

    def test_plain_recording_after_a_question(self):
        self.listen(Background("да"), sound(500))
        self.asr._mic = Mic(sound(500), sound(900, 0), sound(500))
        pcm = self.asr.capture(until_silence=1.5, min_speech=0.1)
        self.assertAlmostEqual(len(pcm) / SECOND, 3.4, delta=0.1)

    def test_engine_without_background_and_quick_off(self):
        engine = FakeEngine("one", "да")
        self.assertEqual(self.listen(engine, sound(500)), "да")
        self.assertAlmostEqual(self.asr.quiet_seconds, 1.5, delta=0.05)
        engine = Background("да")
        self.assertEqual(self.listen(engine, sound(500), quick=None), "да")
        self.assertAlmostEqual(self.asr.quiet_seconds, 1.5, delta=0.05)


class Kept(Background):
    """Движок в памяти: ответы - слова со временем."""

    def __init__(self, *answers, **options):
        Background.__init__(self, *answers, **options)

    def capabilities(self):
        return {"words": True, "background": True, "keep": True}

    def poll(self):
        words = Background.poll(self)
        if words is None:
            return None
        self.words = words
        return " ".join(word[2] for word in words)


class LeadTest(unittest.TestCase):
    """Звук до имени разбирается отдельно, пока человек говорит."""

    listen = EarlyTest.listen
    # Тише всего за 1,1 с до ключевой фразы.
    lead = sound(3890) + sound(20, 0) + sound(1090)

    def test_words_are_joined(self):
        engine = Kept([(1.0, 1.4, "Ну"), (1.5, 2.0, "ладно.")],
                      [(0.6, 1.0, "Морти,"), (1.2, 1.6, "стоп.")])
        text = self.listen(engine, sound(500), lead=self.lead)
        self.assertEqual(text, "Ну ладно. Морти, стоп.")
        first, second = engine.got
        self.assertAlmostEqual(len(first) / SECOND, 3.9, delta=0.03)
        self.assertEqual((first + second)[:len(self.lead)], self.lead)
        self.assertEqual(self.asr.lead_seconds, 5.0)
        words = self.asr.words()
        self.assertEqual([word[2] for word in words],
                         ["Ну", "ладно.", "Морти,", "стоп."])
        self.assertAlmostEqual(words[2][0], len(first) / SECOND + 0.6)

    def test_first_part_is_still_decoded_after_the_question(self):
        # 100 опросов по 20 мс, а вопрос с паузой короче.
        engine = Kept([(1.0, 1.4, "Ну")], [(0.6, 1.0, "Морти,"),
                                           (1.2, 1.6, "стоп.")], steps=100)
        self.assertEqual(self.listen(engine, sound(300), lead=self.lead),
                         "Ну Морти, стоп.")
        self.assertEqual(len(engine.got), 2)
        self.assertAlmostEqual(self.asr.quiet_seconds, 1.5, delta=0.05)

    def test_question_goes_on(self):
        engine = Kept([], [(1.2, 1.6, "погода")],
                      [(1.2, 1.6, "погода"), (2.0, 2.4, "завтра")])
        text = self.listen(engine, sound(500), sound(450, 0), sound(500),
                           lead=self.lead)
        self.assertEqual(text, "погода завтра")

    def test_long_question_fits_the_engine(self):
        engine = Kept(*[[(1.0, 1.4, "раз")]] * 30, steps=2)
        engine.max_seconds = lambda: 4.0
        self.listen(engine, *[sound(400), sound(400, 0)] * 10,
                    lead=self.lead)
        for pcm in engine.got:
            self.assertLessEqual(len(pcm), 4.01 * SECOND)

    def test_whole_recording_fits_the_engine(self):
        engine = Kept([], [(1.0, 1.4, "раз")])
        engine.max_seconds = lambda: 15.0
        self.assertEqual(self.listen(
            engine, sound(20000), max_seconds=25.0,
            lead=sound(4130) + sound(20, 0) + sound(850)), "раз")
        self.assertLessEqual(len(engine.got[-1]), 15.05 * SECOND)

    def test_crash_on_the_first_part(self):
        engine = Kept([])
        engine.fail = AsrError("упал")
        spare = FakeEngine("two", "стоп")
        self.assertEqual(self.listen(engine, sound(500), spare=spare,
                                     lead=self.lead), "стоп")
        self.assertEqual(self.asr.fallback_error, "упал")

    def test_no_cut(self):
        # Мало звука до имени или модель пришлось бы загружать дважды.
        engine = Kept([(1.2, 1.6, "стоп")])
        self.listen(engine, sound(500), lead=sound(1500))
        self.assertEqual(len(engine.got), 1)
        engine = Background("стоп")
        self.listen(engine, sound(500), lead=self.lead)
        self.assertEqual(len(engine.got), 1)
        self.assertGreater(len(engine.got[0]), 5 * SECOND)


class NoiseTest(unittest.TestCase):
    """Щелчок или стук до вопроса - ещё не вопрос."""

    listen = EarlyTest.listen

    def test_question_after_a_noise(self):
        for steps in (2, 90):       # 90 опросов - уже после `silence`
            engine = Background("", "какая погода?", steps=steps)
            text = self.listen(engine, sound(200), sound(2500, 0),
                               sound(500), start_timeout=5.0)
            self.assertEqual(text, "какая погода?")
            self.assertGreater(len(engine.got[1]), 3 * SECOND)

    def test_noise_does_not_prolong_the_wait(self):
        engine = Background(*[""] * 20, steps=2)
        mic = Mic(*[sound(200), sound(800, 0)] * 10)
        reads = []
        read = mic.read
        mic.read = lambda size=None: reads.append(1) or read(size)
        self.asr = ASR(engine=engine, mic=mic)
        self.assertEqual(self.asr.listen(
            until_silence=1.5, min_speech=0.1, quick=0.6,
            finished=is_finished, start_timeout=3.0, max_seconds=8.0), "")
        self.assertFalse(self.asr.status()["speech"])
        # Не больше `start_timeout` и одной паузы, а не все 8 с.
        self.assertLess(len(reads), 250)

    def test_late_noise_leaves_time_for_the_question(self):
        engine = Background("", "какая погода?")
        self.assertEqual(self.listen(
            engine, sound(4300, 0), sound(300), sound(800, 0), sound(800),
            start_timeout=5.0), "какая погода?")
        # Программа без `keep` снова грузит модель, пока человек говорит.
        self.assertEqual(engine.calls, ["prepare", "prepare"])

    def test_loud_noise_over_music(self):
        # Фон громче постоянного порога после стука остаётся тишиной.
        engine = Background("", steps=2)
        mic = Mic(sound(200, 100), sound(200, 12000), sound(60000, 100))
        size = len(mic.data)
        self.asr = ASR(engine=engine, mic=mic)
        options = {"until_silence": 1.5, "min_speech": 0.1, "quick": 0.6,
                   "finished": is_finished, "start_timeout": 5.0,
                   "max_seconds": 14.0, "drop_db": 25.0,
                   "threshold_db": -55.0}
        self.assertEqual(self.asr.listen(**options), "")
        self.assertLess(size - len(mic.data), 260)
        # А речь на 20 дБ тише стука слышна.
        engine = Background("", "стоп", steps=2)
        self.asr = ASR(engine=engine, mic=Mic(
            sound(200, 100), sound(200, 12000), sound(1000, 100),
            sound(500, 600), sound(3000, 100)))
        self.assertEqual(self.asr.listen(**options), "стоп")

    def test_noise_after_the_signal(self):
        engine = Background("", "стоп", steps=2)
        engine.words = None
        mic = Mic(sound(1000, 0), sound(200), sound(1800, 0), sound(500))
        register_engine("test_noise", lambda: engine, replace=True)
        speech = Speech(ww=test_preroll.Word(mic, sound(1150, 0)),
                        asr_engine="test_noise", preroll=5.0,
                        asr_silence=1.5, asr_quick=0.6, names=["морти"])
        speech.open()
        prompts = []
        silent(speech.wait_keyword, timeout=0)
        text, _ = silent(speech.capture, prompt=lambda: prompts.append(1))
        self.assertEqual(text, "стоп")
        self.assertEqual(prompts, [1])


class BackgroundProgramTest(unittest.TestCase):
    engine = test_preroll.ProgramTest.engine
    left = test_preroll.ProgramTest.left

    def test_begin_and_poll(self):
        for keep in (False, True):
            engine = self.engine(PROGRAM, keep=keep)
            for size in (3200, 6400):
                engine.prepare()
                engine.begin(bytes(size))
                text = None
                while text is None:
                    text = engine.poll()
                    time.sleep(0.005)
                self.assertEqual(text, "Морти, {}".format(size))
                self.assertIsNone(engine.poll())
            engine.close()
            self.assertEqual(self.left(), [])

    def test_unread_answer_is_not_mixed_up(self):
        engine = self.engine(PROGRAM, keep=True)
        engine.begin(bytes(3200))
        self.assertEqual(engine.recognize(bytes(6400)), "Морти, 6400")

    def test_abort_while_decoding(self):
        engine = self.engine("sleep 30", keep=True)
        engine.prepare()
        before = engine._pid()
        engine.abort()
        self.assertEqual(engine._pid(), before)
        engine.begin(bytes(3200))
        engine.abort()
        self.assertNotEqual(engine._pid(), before)
        self.assertTrue(engine._alive())


class NameTest(unittest.TestCase):
    """После одного имени ждём вопрос, даже если имя исказилось."""

    def test_misheard_name(self):
        engine = Background(steps=2)
        answers = [[(0.6, 0.9, "Марти.")],
                   [(0.6, 0.9, "Марти."), (2.4, 2.8, "Какая"),
                    (2.8, 3.2, "погода?")]]

        def poll():
            text = Background.poll(engine)
            if text is not None:
                engine.words = answers.pop(0)
                text = " ".join(word[2] for word in engine.words)
            return text

        engine.texts = ["", ""]
        engine.poll = poll
        mic = Mic(sound(200), sound(1000, 0), sound(500))
        register_engine("test_live", lambda: engine, replace=True)
        speech = Speech(ww=test_preroll.Word(mic, sound(1150)),
                        asr_engine="test_live", preroll=5.0,
                        asr_silence=1.5, asr_quick=0.6, names=["морти"])
        speech.open()
        prompts = []
        silent(speech.wait_keyword, timeout=0)
        text, _ = silent(speech.capture, prompt=lambda: prompts.append(1))
        self.assertEqual(text, "Какая погода?")
        self.assertEqual(prompts, [])
        self.assertAlmostEqual(speech.quiet_ms, 600, delta=50)


class FinishedTest(unittest.TestCase):
    def test_phrases(self):
        for text in ("Какая погода?", "Сколько времени", "Включи Мою волну.",
                     "Морти, стоп.", "Что нового в мире"):
            self.assertTrue(is_finished(text, ["морти"]), text)
        for text in ("", "Морти.", "А еще", "Какая погода в", "Включи",
                     "Включи песню", "Расскажи про", "Погода и...",
                     "Морти, ну", "Напомни, что"):
            self.assertFalse(is_finished(text, ["морти"]), text)


class SplitterTest(unittest.TestCase):
    def split(self, text, size=3):
        splitter = Splitter()
        result = []
        for index in range(0, len(text), size):
            result += splitter.feed(text[index:index + size])
        return result + splitter.finish()

    def test_same_words_for_any_pieces(self):
        text = ("Сегодня в Москве тепло. Днём плюс 5.5 градуса, ветер "
                "слабый. А. С. Пушкин родился в 1799 г. в Москве. Да! Нет? "
                "«Хорошо.» Ладно, это всё, что я знаю про погоду на "
                "сегодня и на завтра, а также на послезавтра.")
        first = self.split(text, 1)
        for size in (2, 3, 7, 50, 1000):
            self.assertEqual(self.split(text, size), first)
        self.assertEqual(" ".join(first), text)
        self.assertEqual(first[0], "Сегодня в Москве тепло.")
        for phrase in first[1:-1]:
            self.assertGreaterEqual(len(phrase), 30)
            self.assertFalse(phrase.endswith(("А.", "С.", "г.")), phrase)

    def test_short_answer(self):
        self.assertEqual(self.split("Да."), ["Да."])
        self.assertEqual(self.split("Да. Конечно, можно."),
                         ["Да. Конечно, можно."])
        self.assertEqual(self.split(""), [])

    def test_long_sentence_is_cut_by_a_comma(self):
        phrases = self.split("слово за словом, " * 30)
        self.assertGreater(len(phrases), 2)
        for phrase in phrases:
            self.assertLessEqual(len(phrase), 160)

    def test_answer_starts_with_a_short_phrase(self):
        text = ("В Москве сейчас плюс пять градусов, дует слабый ветер, а "
                "к вечеру обещают дождь со снегом и гололёд на дорогах, "
                "так что оденьтесь теплее и выходите заранее. Удачи!")
        first = self.split(text, 1)
        for size in (2, 3, 7, 50, 1000):
            self.assertEqual(self.split(text, size), first)
        self.assertEqual(" ".join(first), text)
        self.assertEqual(first[0], "В Москве сейчас плюс пять градусов, "
                                   "дует слабый ветер,")
        # Запятой в начале нет: режем по первой дальше.
        words = "слово " * 15
        self.assertEqual(self.split(words + "конец, а потом ещё")[0],
                         words + "конец,")
        # Конец разрезанного предложения не ждёт следующего.
        splitter = Splitter()
        self.assertEqual(splitter.feed(
            "Сейчас проверю прогноз погоды в Москве на завтра, подождите "
            "немного. "), ["Сейчас проверю прогноз погоды в Москве на "
                           "завтра,", "подождите немного."])
        self.assertEqual(self.split(
            "Завтра в Москве облачная погода, около 10 - 12 градусов тепла, "
            "без осадков.")[0], "Завтра в Москве облачная погода,")
        # Дефис внутри слова и число - не место для разреза.
        text = "Это по-русски 10:30 и 5,5 " + "слово " * 20 + "всё."
        self.assertEqual(self.split(text), [text])

    def test_nothing_to_say(self):
        # На одних знаках синтез возвращает ошибку.
        self.assertEqual(self.split("Привет, дорогой друг! 🙂"),
                         ["Привет, дорогой друг!"])
        self.assertEqual(self.split("...  "), [])
        self.assertEqual(self.split("Раз   два"), ["Раз два"])


class Response:
    status = 200
    headers = {"content-type": "text/event-stream"}
    connect_ms = 12

    def __init__(self, data, status=200, kind=None, size=7):
        self.data = data
        self.status = status
        if kind:
            self.headers = {"content-type": kind}
        self.size = size
        self.closed = False

    def read(self, size=None):
        chunk, self.data = self.data[:self.size], self.data[self.size:]
        return chunk

    def read_all(self):
        data, self.data = self.data, b""
        return data

    def close(self):
        self.closed = True


def events(*items, done=True, end="\n\n"):
    text = "".join("data: " + json.dumps(item) + end for item in items)
    return (text + ("data: [DONE]" + end if done else "")).encode("utf-8")


def delta(finish=None, **data):
    return {"choices": [{"delta": data, "finish_reason": finish}]}


class StreamTest(unittest.TestCase):
    def engine(self, *responses, tools=()):
        self.sent = []
        queue = list(responses)

        class Transport:
            @staticmethod
            def start(host, path, body, **options):
                self.sent.append(json.loads(body.decode("utf-8")))
                item = queue.pop(0)
                if isinstance(item, Exception):
                    raise item
                return item

        engine = OpenAiEngine()
        engine.open("m", api_key="k", url="https://x.test/v1",
                    transport=Transport, retry_delay=0, tools=list(tools))
        return engine

    def run_engine(self, engine):
        return "".join(engine.stream([{"role": "user", "content": "?"}]))

    def test_text(self):
        for end in ("\n\n", "\r\n\r\n"):
            for size in (1, 7, 100000):
                response = Response(events(
                    delta(role="assistant", content=""),
                    delta(content="При"), delta(content="вет"),
                    delta("stop"), end=end), size=size)
                engine = self.engine(response)
                self.assertEqual(self.run_engine(engine), "Привет")
                self.assertTrue(response.closed)
                self.assertTrue(self.sent[0]["stream"])
                self.assertEqual(engine.connect_ms, 12)
                self.assertIsNone(engine.last_error)

    def test_tools(self):
        seen = []

        def weather(city=""):
            seen.append(city)
            return "плюс 5 в " + city

        tool = ({"type": "function", "function": {"name": "weather"}},
                weather)
        for numbered in (True, False):
            def part(number, **data):
                return dict(data, index=number) if numbered else data

            calls = [
                delta(content="Смотрю."),
                delta(tool_calls=[part(0, id="a", type="function", extra="x",
                                       function={"name": "weather",
                                                 "arguments": ""})]),
                delta(tool_calls=[part(0, function={
                    "arguments": '{"city":'})]),
                delta(tool_calls=[part(0, function={
                    "arguments": ' "Омск"}'})]),
                delta(tool_calls=[part(1, id="b", type="function",
                                       function={
                                           "name": "weather",
                                           "arguments": '{"city": "Уфа"}'})]),
                delta("tool_calls")]
            engine = self.engine(
                Response(events(*calls)),
                Response(events(delta(content="Тепло."), delta("stop"))),
                tools=[tool])
            del seen[:]
            self.assertEqual(self.run_engine(engine), "Смотрю. Тепло.")
            self.assertEqual(seen, ["Омск", "Уфа"])
            said = self.sent[1]["messages"]
            self.assertEqual(said[1]["content"], "Смотрю.")
            self.assertEqual(said[1]["tool_calls"][0], {
                "id": "a", "type": "function", "extra": "x",
                "function": {"name": "weather",
                             "arguments": '{"city": "Омск"}'}})
            self.assertEqual([item.get("tool_call_id") for item in said[2:]],
                             ["a", "b"])

    def test_retry(self):
        good = events(delta(content="да"), delta("stop"))
        for problem in (LlmError("сеть: обрыв"), Response(b"{}", status=502)):
            engine = self.engine(problem, Response(good))
            self.assertEqual(self.run_engine(engine), "да")

    def test_broken_answers(self):
        cases = (
            (Response(events(delta(content="Раз."), done=False)),
             "Раз. Ответ оборвался."),
            (Response(events(delta("stop"))), "пустой ответ"),
            (Response(events({"error": {"message": "лимит"}})), "лимит"),
            (Response(b'{"error": {"message": "key"}}', status=401,
                      kind="application/json"), "401"))
        for response, text in cases:
            engine = self.engine(response)
            self.assertIn(text, self.run_engine(engine))
            self.assertTrue(engine.last_error)
            self.assertTrue(response.closed)

    def test_words_before_a_tool_are_the_whole_answer(self):
        tool = ({"type": "function", "function": {"name": "save"}},
                lambda: "ok")
        engine = self.engine(
            Response(events(
                delta(content="Запомнил."),
                delta(tool_calls=[{"index": 0, "id": "a", "function": {
                    "name": "save", "arguments": "{}"}}]),
                delta("tool_calls"))),
            Response(events(delta("stop"))), tools=[tool])
        self.assertEqual(self.run_engine(engine).strip(), "Запомнил.")
        self.assertIsNone(engine.last_error)

    def test_numbering_of_tool_calls(self):
        def call(**data):
            name = data.pop("name", None)
            data["function"] = {"arguments": data.pop("arguments", "")}
            if name:
                data["function"]["name"] = name
            return data

        cases = (
            # Пустой `id` в продолжении.
            [call(index=0, id="a", name="x"),
             call(index=0, id="", arguments="{}")],
            # Счёт с единицы.
            [call(index=1, id="a", name="x", arguments="{"),
             call(index=1, arguments="}")],
            # `id` повторяется в каждом куске.
            [call(index=0, id="a", name="x", arguments="{"),
             call(index=0, id="a", arguments="}")],
            # Продолжение без номера.
            [call(index=0, id="a", name="x", arguments="{"),
             call(arguments="}")])
        for parts in cases:
            calls, numbers = [], []
            for part in parts:
                _merge_calls(calls, numbers, [part])
            self.assertEqual(calls, [{
                "type": "function", "id": "a",
                "function": {"name": "x", "arguments": "{}"}}])
        # Два вызова под одним номером.
        calls, numbers = [], []
        for part in (call(index=0, id="a", name="x", arguments="{}"),
                     call(index=0, id="b", name="y", arguments="{"),
                     call(index=0, arguments="}")):
            _merge_calls(calls, numbers, [part])
        self.assertEqual([(item["id"], item["function"]["name"],
                           item["function"]["arguments"]) for item in calls],
                         [("a", "x", "{}"), ("b", "y", "{}")])

    def test_connection_lost_before_the_first_word(self):
        lost = Response(b"")
        lost.read = mock.Mock(side_effect=LlmError("сеть: ETIMEDOUT"))
        good = Response(events(delta(content="да"), delta("stop")))
        engine = self.engine(lost, good)
        self.assertEqual(self.run_engine(engine), "да")
        self.assertTrue(lost.closed)
        self.assertIsNone(engine.last_error)

    def test_chunk_border_anywhere(self):
        body = b""
        for item in events(delta(content="раз "), delta(content="два"),
                           delta("stop")).split(b"\n\n")[:-1]:
            item += b"\n\n"
            body += b"%x\r\n%s\r\n" % (len(item), item)
        body += b"0\r\n\r\n"
        for cut in range(1, len(body)):
            parts = [body[:cut], body[cut:]]
            sock = mock.Mock()
            sock.recv.side_effect = lambda size: (
                parts.pop(0) if parts else b"")
            with mock.patch("micro_llm.net.http._recv",
                            lambda value: value.recv(4096)):
                response = http.Response(sock, 200, {
                    "transfer-encoding": "chunked",
                    "content-type": "text/event-stream"})
                self.assertEqual(self.run_engine(self.engine(response)),
                                 "раз два", cut)

    def test_deepseek(self):
        good = events(delta(content="Раз"), delta("stop"))

        def run(*responses):
            queue = list(responses)

            class Transport:
                @staticmethod
                def start(host, path, body, **options):
                    item = queue.pop(0)
                    if isinstance(item, Exception):
                        raise item
                    return item

            engine = DeepSeekEngine()
            engine.open(api_key="k", transport=Transport, retry_delay=0)
            return "".join(engine.stream([{"role": "user", "content": "?"}]))

        for problem in (LlmError("сеть: обрыв"), Response(b"{}", status=503)):
            self.assertEqual(run(problem, Response(good)), "Раз")
        for body in (events(delta(content="Раз"), done=False),
                     events(delta("stop"))):
            with self.assertRaises(LlmError):
                run(Response(body))

    def test_service_without_streaming(self):
        body = json.dumps({"choices": [{"message": {"content": "да"},
                                        "finish_reason": "stop"}]})
        engine = self.engine(Response(body.encode("utf-8"),
                                      kind="application/json"))
        self.assertEqual(self.run_engine(engine), "да")

    def client(self, *responses):
        client = LlmClient(engine=self.engine(*responses), system="s",
                           system_file=None)
        engine = client.engine_spec
        with mock.patch("micro_llm.client.get_engine", lambda spec: engine), \
                mock.patch.object(engine, "open", lambda *a, **k: engine):
            client.open()
        return client

    def test_history(self):
        good = (delta(content="**Раз.** "), delta(content="Два."),
                delta("stop"))
        response = Response(events(*good))
        client = self.client(response)
        self.assertEqual("".join(client.stream("вопрос", prompt="длинный")),
                         "Раз. Два.")
        said = client.session().prepare("ещё")
        self.assertEqual([item["content"] for item in said[-3:]],
                         ["вопрос", "Раз. Два.", "ещё"])

        response = Response(events(*good))
        client = self.client(response)
        stream = client.stream("вопрос")
        self.assertEqual(next(stream).strip(), "Раз.")
        stream.close()
        self.assertTrue(response.closed)
        self.assertEqual(client.session().prepare("ещё")[-2]["content"],
                         "Раз.")

        client = self.client(Response(events(delta(content="Раз."),
                                             done=False)))
        list(client.stream("вопрос"))
        self.assertEqual(client.session().turns(), 0)


class Voice(Engine):
    """Синтез без сети: длина звука равна длине текста."""

    name = "voice"

    def __init__(self):
        Engine.__init__(self)
        self.said = []
        self.fail = 0

    def open(self, voice=None, rate=1.0, pitch=1.0, **options):
        self._opened = True

    def capabilities(self):
        return {}

    def format(self):
        return AudioFormat(16000)

    def cache_tag(self):
        return "voice"

    def synthesize(self, text):
        if self.fail:
            self.fail -= 1
            raise RuntimeError("нет связи")
        self.said.append(text)
        return bytes(2 * len(text))


class Player:
    def __init__(self):
        self.now = None
        self.played = []
        self.on_pause = False

    def play_pcm(self, pcm, rate, sink=None, wait=False, owner=None):
        self.now = owner
        self.played.append(len(pcm) // 2)

    def playing(self):
        return self.now is not None

    def paused(self):
        return self.on_pause

    def owner(self):
        return self.now

    def pause(self):
        self.on_pause = True
        return True

    def resume(self):
        self.on_pause = False
        return True

    def stop(self, owner=None):
        self.now = None
        self.on_pause = False
        return True

    def close(self, owner=None):
        self.now = None


class Speaker:
    """Настоящие `Tts` и `TTS` поверх подставных голоса и плеера."""

    def __init__(self):
        self.voice = Voice()
        self.player = Player()
        with mock.patch("micro_tts.tts.get_engine", lambda spec: self.voice):
            self.core = TTS(engine="voice", player=self.player)
            self.core._ensure_engine()
        self.tts = Tts(tts=self.core, retry_delay=0,
                       tts_factory=lambda: self.core)
        self.tts.open()

    def end(self):
        """Фраза дозвучала."""
        self.player.now = None


def silent(function, *args, **options):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = function(*args, **options)
    return result, out.getvalue()


class QueueTest(unittest.TestCase):
    def kinds(self, tts):
        return [event.kind for event in silent(tts.poll, 0)[0]]

    def test_phrases_follow_each_other(self):
        speaker = Speaker()
        tts = speaker.tts
        tts.say("раз", more=True)
        tts.add("четыре")
        self.assertEqual(self.kinds(tts), [])
        self.assertEqual(speaker.player.played, [3])
        speaker.end()
        self.assertEqual(self.kinds(tts), [])
        self.assertEqual(speaker.player.played, [3, 6])
        speaker.end()
        # Модель ещё не дописала следующую фразу.
        self.assertEqual(self.kinds(tts), [])
        self.assertTrue(tts.busy())
        tts.add("пять!")
        self.assertEqual(self.kinds(tts), [])
        tts.finish()
        speaker.end()
        self.assertEqual(self.kinds(tts), [ev.TTS_FINISHED])
        self.assertEqual(self.kinds(tts), [])
        self.assertFalse(tts.busy())
        self.assertEqual(speaker.core._jobs, {})

    def test_sound_is_forgotten(self):
        speaker = Speaker()
        for _ in range(5):
            speaker.tts.say("раз")
            speaker.end()
            self.assertEqual(self.kinds(speaker.tts), [ev.TTS_FINISHED])
        self.assertEqual(speaker.core._jobs, {})

    def test_stop_and_new_answer_drop_the_queue(self):
        for action in (lambda tts: tts.stop(), lambda tts: tts.say("новое")):
            speaker = Speaker()
            speaker.tts.say("раз", more=True)
            speaker.tts.add("два")
            action(speaker.tts)
            self.assertEqual(speaker.tts.queued(), 0)
            speaker.end()
            self.kinds(speaker.tts)
            self.assertIn(speaker.player.played, ([3], [3, 5]))
            self.assertFalse(speaker.tts.busy())
            self.assertEqual(speaker.core._jobs, {})

    def test_pause_between_phrases(self):
        speaker = Speaker()
        speaker.tts.say("раз", more=True)
        speaker.end()
        self.kinds(speaker.tts)
        speaker.tts.pause()
        speaker.tts.add("четыре")
        speaker.tts.finish()
        self.assertEqual(self.kinds(speaker.tts), [])
        self.assertEqual(speaker.player.played, [3])
        speaker.tts.resume()
        self.assertEqual(self.kinds(speaker.tts), [])
        self.assertEqual(speaker.player.played, [3, 6])

    def test_synthesis_error(self):
        speaker = Speaker()
        speaker.tts.say("раз", more=True)
        speaker.tts.add("четыре")
        speaker.voice.fail = 1
        with self.assertRaises(AgentError):
            speaker.tts.add("пять")
        self.assertEqual(speaker.player.played, [3])
        self.assertEqual(speaker.tts.queued(), 1)


class Pieces:
    """Ответ модели, который приходит кусками."""

    def __init__(self, *pieces):
        self.pieces = list(pieces)
        self.closed = False

    def __iter__(self):
        return self

    def __next__(self):
        if self.closed or not self.pieces:
            raise StopIteration
        piece = self.pieces.pop(0)
        if isinstance(piece, Exception):
            raise piece
        return piece

    def close(self):
        self.closed = True


class ReplyTest(unittest.TestCase):
    def test_first_phrase_comes_before_the_end(self):
        pieces = Pieces("Сегодня тепло. ", "И сухо. ", "Всё.")
        reply = Reply(pieces)
        self.assertEqual(reply.first(), "Сегодня тепло.")
        self.assertEqual(len(pieces.pieces), 2)
        self.assertFalse(reply.empty)

    def test_empty(self):
        reply = Reply(Pieces())
        self.assertEqual(reply.first(), "")
        self.assertTrue(reply.empty)
        self.assertIsNone(reply.began_ms)

    def test_time_of_the_first_words(self):
        reply = Reply(Pieces("", "Да", ", конечно. ", "Всё."))
        reply.pull()
        self.assertIsNone(reply.began_ms)
        reply.first()
        self.assertIsNotNone(reply.began_ms)


LONG = ("Сегодня в Москве тепло. ",
        "Днём будет плюс двадцать градусов, а ветер останется слабым. ",
        "Вечером обещают небольшой дождь, так что возьмите с собой зонт. ",
        "Ночью похолодает.")


class Helper:
    streaming = True

    def __init__(self, *pieces):
        self.pieces = Pieces(*pieces)
        self.asked = []

    def stream(self, text, heard=""):
        self.asked.append((text, heard))
        return self.pieces

    def connect_ms(self):
        return 40


class AnswerTest(unittest.TestCase):
    """Агент целиком: вопрос, ответ по фразам, помехи."""

    def agent(self, *pieces, dialog=False):
        self.speaker = Speaker()
        self.helper = Helper(*pieces)
        self.asked = []

        class Talk:
            silent_ms = 1
            quiet_ms = 600
            wait_ms = 5

            def __init__(self):
                self.texts = ["какая погода"]

            def stop(self):
                pass

            def capture(self, **options):
                return self.texts.pop(0) if self.texts else ""

            def close(self):
                pass

        agent = Agent(state=StateMachine(dialog=dialog))
        agent.attach(speech=Talk(), tts=self.speaker.tts,
                     assistant=self.helper)
        agent.services["speech"].wait_keyword = None
        agent.post(Event(ev.KEYWORD_DETECTED))
        return agent

    def steps(self, agent, count=1):
        out = ""
        for _ in range(count):
            out += silent(agent.tick, 0)[1]
        return out

    def test_whole_answer(self):
        agent = self.agent(*LONG)
        log = self.steps(agent, 4)
        self.assertEqual(agent.state.state, STATE_SPEAK)
        self.assertEqual(self.speaker.player.played, [len(LONG[0]) - 1])
        self.assertIn("TURN quiet 600 asr 5 llm", log)
        self.assertIn("net 40 first ", log)
        self.steps(agent, 10)
        for _ in range(10):
            self.speaker.end()
            log = self.steps(agent)
            if agent.state.state == STATE_BASE:
                break
        self.assertEqual(agent.state.state, STATE_BASE)
        self.assertEqual(" ".join(self.speaker.voice.said), "".join(LONG))
        self.assertIn("REPLY phrases", log)
        self.assertIsNone(agent._reply)

    def test_model_is_not_read_while_a_phrase_is_ready(self):
        # Чтение может встать на секунды и задержать готовую фразу.
        agent = self.agent(*(LONG * 5))
        self.steps(agent, 40)
        self.assertEqual(self.speaker.tts.queued(), 1)
        left = len(self.helper.pieces.pieces)
        self.assertGreater(left, 10)
        self.speaker.end()
        self.steps(agent)
        self.assertEqual(len(self.speaker.player.played), 2)
        self.assertLess(len(self.helper.pieces.pieces), left)

    def test_synthesis_failure_does_not_cut_the_speech(self):
        with mock.patch("micro_agent.agent.REPLY_RETRY_MS", 0):
            agent = self.agent(*LONG)
            self.steps(agent, 3)
            self.speaker.voice.fail = 5
            self.steps(agent, 5)
            self.assertEqual(agent.state.state, STATE_SPEAK)
            self.assertTrue(self.speaker.player.playing())
            self.steps(agent, 2)
            self.assertEqual(self.speaker.tts.queued(), 1)
            self.speaker.voice.fail = 100
            self.speaker.end()
            self.steps(agent, 5)
            self.assertTrue(self.speaker.player.playing())
            self.assertEqual(agent.state.state, STATE_SPEAK)
            self.speaker.end()
            self.steps(agent, 5)
            self.assertEqual(agent.state.state, STATE_ERROR)
            self.assertIsNone(agent._reply)

    def test_short_answer(self):
        agent = self.agent("Да.")
        self.steps(agent, 4)
        self.assertEqual(self.speaker.player.played, [3])
        self.speaker.end()
        self.steps(agent)
        self.assertEqual(agent.state.state, STATE_BASE)

    def test_empty_answer(self):
        agent = self.agent()
        self.steps(agent, 5)
        self.assertEqual(agent.state.state, STATE_BASE)
        self.assertEqual(self.speaker.player.played, [])

    def test_slow_model_keeps_the_answer_open(self):
        agent = self.agent(*LONG)
        rest, self.helper.pieces.pieces = (
            self.helper.pieces.pieces, [LONG[0], " "])
        self.steps(agent, 3)
        self.assertEqual(agent.state.state, STATE_SPEAK)
        self.assertEqual(rest[0], LONG[0])

    def test_interruptions(self):
        for kind in (ev.CANCEL, ev.NETWORK_LOST, ev.ERROR, ev.RADIO_STOPPED,
                     ev.RADIO_FAILED):
            agent = self.agent(*(LONG * 3))
            self.steps(agent, 5)
            self.assertIsNotNone(agent._reply)
            agent.post(Event(kind))
            self.steps(agent, 2)
            self.assertNotEqual(agent.state.state, STATE_SPEAK, kind)
            self.assertIsNone(agent._reply)
            self.assertTrue(self.helper.pieces.closed)
            self.assertFalse(self.speaker.player.playing())
            self.assertFalse(self.speaker.tts.busy())
            count = len(self.speaker.player.played)
            self.steps(agent, 3)
            self.assertEqual(len(self.speaker.player.played), count)

    def test_button_starts_a_new_question(self):
        agent = self.agent(*(LONG * 3))
        self.steps(agent, 5)
        old = self.helper.pieces
        self.helper.pieces = Pieces("Новый ответ.")
        agent.services["speech"].texts = ["который час"]
        agent._start_listening()
        self.steps(agent, 4)
        self.assertTrue(old.closed)
        self.assertEqual(self.speaker.voice.said[-1], "Новый ответ.")
        self.assertEqual(self.helper.asked[-1], ("который час", ""))
        self.assertEqual(self.speaker.tts.queued(), 0)

    def test_message_replaces_the_answer(self):
        agent = self.agent(*(LONG * 3))
        self.steps(agent, 5)
        agent.post(Event(ev.RADIO_INFO, text="Станция не отвечает"))
        self.steps(agent)
        self.assertIsNone(agent._reply)
        self.assertEqual(self.speaker.voice.said[-1], "Станция не отвечает")
        self.speaker.end()
        self.steps(agent)
        self.assertEqual(agent.state.state, STATE_BASE)

    def test_failures(self):
        for pieces, fail in (((RuntimeError("модель"),), 0),
                             ((LONG[0], RuntimeError("модель")), 0),
                             (LONG, 3)):
            agent = self.agent(*pieces)
            self.speaker.voice.fail = fail
            self.steps(agent, 6)
            self.assertEqual(agent.state.state, STATE_ERROR)
            self.assertIsNone(agent._reply)
            self.assertTrue(self.helper.pieces.closed)
            self.assertFalse(self.speaker.tts.busy())

    def test_dialog_goes_on(self):
        agent = self.agent("Не расслышал.", " Повторите вопрос, пожалуйста, "
                           "и говорите немного громче.", dialog=True)
        self.steps(agent, 6)
        for _ in range(2):
            self.speaker.end()
            self.steps(agent)
        self.assertTrue(agent.state.dialog_active)

        for pieces in (("Не расслышал.",), ("Не расслышал.", " "),
                       ("Не расслышал. ", " ", "")):
            agent = self.agent(*pieces, dialog=True)
            self.steps(agent, 5)
            self.speaker.end()
            self.steps(agent, 2)
            self.assertFalse(agent.state.dialog_active)
            self.assertEqual(agent.state.state, STATE_BASE)

    def test_command_time(self):
        agent = self.agent()
        agent.services["speech"].texts = ["какое радио играет"]
        log = self.steps(agent, 4)
        self.assertIn("TURN quiet 600 asr 5 llm 0", log)

    def test_close(self):
        agent = self.agent(*(LONG * 3))
        self.steps(agent, 5)
        agent.close()
        self.assertTrue(self.helper.pieces.closed)


class SettingsTest(unittest.TestCase):
    def test_defaults(self):
        settings = Settings()
        speech = build_speech(settings)
        self.assertEqual(speech.asr_quick, 0.6)
        self.assertTrue(settings.get_bool("llm", "stream"))
        text = (ROOT / "bins" / "config" / "a_settings.ini").read_text(
            encoding="utf-8")
        self.assertIn("quick=0.6", text)
        self.assertIn("stream=true", text)

    def test_switch(self):
        self.assertFalse(LlmAssistant(object()).streaming)
        self.assertTrue(LlmAssistant(object(), streaming=True).streaming)


if __name__ == "__main__":
    unittest.main()
