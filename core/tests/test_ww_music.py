import contextlib
import io
import sys
import tempfile
import unittest
from array import array
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))

from micro_agent.agent import Agent, build_speech
from micro_agent.core.buttons import ButtonRouter
from micro_agent.core.state import (
    STATE_BASE, STATE_BT_MODE, STATE_MEDIA, STATE_SPEAK)
from micro_agent.errors import AgentError
from micro_agent.modules import speech as speech_module
from micro_agent.modules.speech import Speech
from micro_agent.settings import Settings
from micro_ww import register_engine, ww
from micro_ww.engines import microwakeword as engine_module
from micro_ww.engines.fake import FakeEngine
from micro_ww.manifest import Manifest
from micro_ww.runtime import second_library
from micro_ww.sources.mic import MicroHalMic
from micro_ww.spatial import front_minus_rear


def pcm(*values):
    return array("h", values).tobytes()


class MixTest(unittest.TestCase):
    def test_same_sound_is_removed(self):
        self.assertEqual(front_minus_rear(pcm(*[1000] * 8), 1.0), pcm(0, 0))

    def test_front_voice_stays(self):
        raw = pcm(0, 500, 700, 0, 0, -500, -700, 0)
        self.assertEqual(front_minus_rear(raw), pcm(1200, -1200))

    def test_result_is_limited(self):
        raw = pcm(-32768, 32767, 32767, -32768, 32767, -32768, -32768, 32767)
        self.assertEqual(front_minus_rear(raw, 1.0), pcm(32767, -32768))

    def test_source_mixes_raw_channels(self):
        class Stream:
            def open(self):
                pass

            def read(self):
                return pcm(300)

            def read_raw(self):
                return pcm(0, 500, 700, 0)

        for spatial, channels, expected in (
                (False, 1, 300), (True, 4, 1200)):
            mic = MicroHalMic(stream=Stream(), spatial=spatial)
            self.assertEqual(mic.channels, channels)
            self.assertEqual(mic.open().read(), pcm(expected))


class Clock:
    def __init__(self):
        self.now = 1000

    def __call__(self):
        return self.now


class QueueMic:
    """Микрофон с очередью на 80 мс: лишнее пропадает, как в Pulse."""

    def __init__(self, clock):
        self.clock = clock
        self.arrived = clock.now
        self.queue = 0
        self.dropped = 0

    def open(self):
        pass

    def close(self):
        pass

    def level(self):
        return -30.0

    def _arrive(self):
        while self.arrived + 20 <= self.clock.now:
            self.arrived += 20
            if self.queue < 4:
                self.queue += 1
            else:
                self.dropped += 20

    def read(self):
        self._arrive()
        if not self.queue:
            self.clock.now = self.arrived + 20
            self._arrive()
        self.queue -= 1
        return bytes(640)


class LossTest(unittest.TestCase):
    def listen(self, pauses, probabilities=(0.1,)):
        clock = Clock()
        mic = QueueMic(clock)
        word = ww.WakeWord(engine="fake", mic=mic, threshold=0.9, window=2,
                           engine_options={
                               "probabilities": list(probabilities),
                               "repeat": True})
        with mock.patch.object(ww, "_now_ms", clock):
            for pause in pauses:
                self.assertIsNone(word.listen(timeout=0))
                clock.now += pause
        return mic, word

    def test_steady_loop_loses_nothing(self):
        mic, word = self.listen([13] * 500)
        self.assertEqual(mic.dropped, 0)
        self.assertEqual(word.take_stats()["lost_ms"], 0)

    def test_slow_loop_catches_up(self):
        mic, word = self.listen([55] * 500)
        self.assertEqual(mic.dropped, 0)
        self.assertEqual(word.take_stats()["lost_ms"], 0)

    def test_loss_is_counted(self):
        mic, word = self.listen(([13] * 50 + [500]) * 5 + [13] * 150)
        self.assertGreater(mic.dropped, 1500)
        self.assertAlmostEqual(
            word.take_stats()["lost_ms"], mic.dropped, delta=100)

    def test_portions_are_not_a_loss(self):
        clock = Clock()
        mic = QueueMic(clock)
        arrive = mic._arrive

        def portions():
            # Звук приходит сразу по 80 мс.
            if clock.now - mic.arrived >= 80:
                arrive()

        def read():
            portions()
            if not mic.queue:
                clock.now = mic.arrived + 80
                portions()
            mic.queue -= 1
            return bytes(640)

        mic.read = read
        word = ww.WakeWord(engine="fake", mic=mic, threshold=0.9, window=2,
                           engine_options={"probabilities": [0.1],
                                           "repeat": True})
        with mock.patch.object(ww, "_now_ms", clock):
            for _ in range(500):
                word.listen(timeout=0)
                clock.now += 5
        self.assertEqual(mic.dropped, 0)
        self.assertEqual(word.take_stats()["lost_ms"], 0)

    def test_constant_overload_is_counted(self):
        # Первый и последний отрезок по секунде в счёт не входят.
        mic, word = self.listen([150] * 200)
        self.assertGreater(mic.dropped, 5000)
        self.assertAlmostEqual(
            word.take_stats()["lost_ms"], mic.dropped, delta=1000)

    def test_wake_reports_last_second_level(self):
        clock = Clock()
        mic = QueueMic(clock)
        # Громкий звук был давно, в последнюю секунду тихо.
        mic.level = lambda: -20.0 if clock.now < 2000 else -70.0
        word = ww.WakeWord(engine="fake", mic=mic, threshold=0.9, window=2,
                           engine_options={
                               "probabilities": [0.1] * 150 + [1.0] * 2})
        with mock.patch.object(ww, "_now_ms", clock):
            event = None
            while event is None:
                event = word.listen(timeout=0)
        self.assertEqual(event["level"], -70.0)

    def test_small_losses_add_up(self):
        clock = Clock()
        mic = QueueMic(clock)
        read = mic.read
        count = [0]

        def slow():
            # Источник отстаёт от часов на 1%.
            count[0] += 1
            if count[0] % 100 == 0:
                clock.now += 20
                mic.arrived += 20
            return read()

        mic.read = slow
        word = ww.WakeWord(engine="fake", mic=mic, threshold=0.9, window=2,
                           engine_options={"probabilities": [0.1],
                                           "repeat": True})
        with mock.patch.object(ww, "_now_ms", clock):
            for _ in range(1000):
                word.listen(timeout=0)
        self.assertAlmostEqual(
            word.take_stats()["lost_ms"], 200, delta=60)

    def test_pauses_are_reported(self):
        _mic, word = self.listen([13] * 20 + [55] + [13] * 20)
        stats = word.take_stats()
        self.assertEqual(stats["away_ms"], 55)
        self.assertGreater(stats["read_ms"], 0)
        self.assertEqual(word.take_stats()["away_ms"], 0)

    def test_pause_is_not_a_loss(self):
        _mic, word = self.listen([13] * 50 + [5000] + [13] * 50)
        self.assertEqual(word.take_stats()["lost_ms"], 0)

    def test_scores_and_level(self):
        _mic, word = self.listen([13] * 20, (0.2, 0.8, 0.6))
        stats = word.take_stats()
        self.assertAlmostEqual(stats["best"], 0.7)
        self.assertAlmostEqual(stats["peak"], 0.8)
        self.assertEqual(stats["level"], -30.0)
        self.assertEqual(word.take_stats()["best"], 0.0)

    def confirmed(self, first, second, **options):
        """Прогнать оценки двух моделей; вернуть детектор и событие."""
        word = ww.WakeWord(
            engine="fake", threshold=0.9, window=2,
            engine_options={"probabilities": first},
            confirm_model="вторая", confirm_threshold=0.5,
            confirm_options={"probabilities": second}, **options)
        for _ in first:
            event = word.feed(bytes(640))
            if event is not None:
                return word, event
        return word, None

    def test_second_model_confirms(self):
        first = [0.0] * 20 + [1.0] * 3 + [0.0] * 3
        cases = (
            # Вторая модель узнала слово чуть раньше, вместе и никогда.
            ([0.0] * 12 + [1.0] * 6 + [0.0] * 8, True),
            ([0.0] * 20 + [1.0] * 6, True),
            ([0.0] * 26, False),
            ([1.0] * 6 + [0.0] * 20, False))
        for second, expected in cases:
            word, event = self.confirmed(first, second)
            self.assertEqual(event is not None, expected, second)
            rejects = word.take_rejects()
            if expected:
                self.assertGreaterEqual(event["confirm"], 0.5)
                self.assertEqual(rejects, [])
            else:
                self.assertEqual(rejects, [
                    {"average": 1.0, "confirm": 0.0, "level": None}])
                self.assertEqual(word.take_rejects(), [])

    def test_any_model_is_enough(self):
        quiet = [0.0] * 12
        heard = [0.0] * 8 + [1.0] * 4
        hint = [0.0] * 4 + [0.2] * 2 + [0.0] * 6
        for first, second, expected in (
                (heard, quiet, True), (hint, heard, True),
                (heard, heard, True), (quiet, quiet, False),
                # Вторая чуть-чуть не дошла до своего порога.
                (hint, [0.4] * 12, False)):
            word, event = self.confirmed(first, second, confirm_mode="any")
            self.assertEqual(event is not None, expected, (first, second))
            self.assertEqual(word.take_rejects(), [])
        # После срабатывания второй модели слушать можно дальше.
        word, event = self.confirmed(hint, heard, confirm_mode="any")
        self.assertEqual(event["average"], 0.0)
        self.assertGreaterEqual(event["confirm"], 0.5)
        word.tune(0.8, 1)
        self.assertEqual(word.config.confirm_mode, "any")
        word.reset()
        self.assertIsNone(word.feed(bytes(640)))

    def test_second_model_alone_does_not_wake(self):
        # Ночь: вторая модель даёт 1.00 на тишине, основная - ничего.
        second = [0.0] * 4 + [1.0] * 6 + [0.0] * 40
        silence = [0.01] * 50
        word, event = self.confirmed(silence, second, confirm_mode="any")
        self.assertIsNone(event)
        rejects = word.take_rejects()
        self.assertEqual(len(rejects), 1)
        self.assertEqual(rejects[0]["confirm"], 1.0)
        self.assertLess(rejects[0]["average"], 0.1)
        # Основная узнала что-то, но больше секунды назад.
        early = [0.5] * 2 + [0.0] * 50
        late = [0.0] * 40 + [1.0] * 4 + [0.0] * 8
        self.assertIsNone(
            self.confirmed(early, late, confirm_mode="any")[1])
        # 0 - прежнее поведение, при смене порога настройка остаётся.
        word, event = self.confirmed(
            silence, second, confirm_mode="any", confirm_floor=0)
        self.assertIsNotNone(event)
        word.tune(0.8, 1)
        self.assertEqual(word.config.confirm_floor, 0.0)
        for wrong in (-0.1, 1.5, "много", True, float("nan")):
            with self.assertRaises(ww.WwError):
                ww.WakeWord(engine="fake", confirm_floor=wrong)

    def test_floor_does_not_change_both(self):
        word, event = self.confirmed(
            [0.0] * 4 + [1.0] * 4, [0.0] * 4 + [1.0] * 4, confirm_floor=1.0)
        self.assertIsNotNone(event)

    def test_unknown_confirm_mode(self):
        with self.assertRaises(ww.WwError):
            ww.WakeWord(engine="fake", confirm_mode="maybe")

    def test_late_confirmation_is_not_a_reject(self):
        word, event = self.confirmed(
            [0.0] * 5 + [1.0] * 8, [0.0] * 8 + [1.0] * 5)
        self.assertIsNotNone(event)
        self.assertEqual(word.take_rejects(), [])

    def test_reject_does_not_start_cooldown(self):
        # Ложный отказ в начале не мешает слову сразу после него.
        word, event = self.confirmed(
            [1.0] * 3 + [0.0] * 3 + [1.0] * 4,
            [0.0] * 6 + [1.0] * 4)
        self.assertIsNotNone(event)
        self.assertEqual(len(word.take_rejects()), 1)

    def test_broken_second_model_does_not_stop_listening(self):
        class Broken(FakeEngine):
            def open(self, model=None, **options):
                if model == "вторая":
                    raise OSError("нет файла")
                return FakeEngine.open(self, model=model, **options)

        register_engine("broken", Broken, replace=True)
        word = ww.WakeWord(
            engine="broken", threshold=0.9, window=2,
            engine_options={"probabilities": [1.0] * 3},
            confirm_model="вторая")
        self.assertIsNone(word.feed(bytes(640)))
        self.assertIsNotNone(word.feed(bytes(640)))
        self.assertEqual(word.confirm_error, "нет файла")

    def test_second_model_lifecycle(self):
        opened = []

        class Engine(FakeEngine):
            def open(self, model=None, **options):
                FakeEngine.open(self, model=model, **options)
                self.resets = 0
                opened.append(self)
                return self

            def reset(self):
                FakeEngine.reset(self)
                self.resets += 1

        register_engine("counted", Engine, replace=True)
        word = ww.WakeWord(
            engine="counted", threshold=0.9, window=2,
            engine_options={"probabilities": [1.0], "repeat": True},
            confirm_model="вторая", confirm_threshold=0.5,
            confirm_options={"probabilities": [1.0] * 6 + [0.0] * 90})
        for _ in range(4):
            self.assertIsNone(word.feed(bytes(640)))
        self.assertIsNotNone(word.feed(bytes(640)))
        first, second = opened
        # После сброса прошлое согласие не действует, порог сохраняется.
        word.tune(0.8, 1)
        word.reset()
        self.assertEqual((first.resets, second.resets), (1, 1))
        self.assertEqual(word.config.confirm_threshold, 0.5)
        self.assertIsNone(word.feed(bytes(640)))

        def broken(pcm):
            raise OSError("сбой")

        second.push = broken
        self.assertIsNotNone(word.feed(bytes(640)))
        self.assertEqual(word.confirm_error, "сбой")
        self.assertFalse(second._opened)
        word.close()
        self.assertFalse(first._opened)

    def test_second_engine_uses_the_copied_library(self):
        paths = []

        class Runtime:
            def __init__(self, path=None):
                paths.append(path)

            def open(self, *args):
                pass

        manifest = mock.Mock(spec=Manifest, tensor_arena_size=1,
                             feature_step_size=10, model_path="m")
        with mock.patch.object(engine_module, "Runtime", Runtime), \
                mock.patch.object(engine_module, "second_library",
                                  lambda path=None: "копия"):
            engine_module.MicroWakeWordEngine().open(model=manifest)
            engine_module.MicroWakeWordEngine().open(
                model=manifest, second=True)
        self.assertEqual(paths, [None, "копия"])

    def test_second_library_is_a_fresh_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "libc_ww.so"
            for content in (b"old" * 5000, b"new" * 3000):
                source.write_bytes(content)
                copy = Path(second_library(str(source)))
                self.assertNotEqual(copy, source)
                self.assertEqual(copy.read_bytes(), content)
            self.assertEqual(len(list(Path(folder).iterdir())), 2)

    def test_tune_changes_trigger(self):
        _mic, word = self.listen([13] * 5, (0.6,))
        word.tune(0.5, 3)
        self.assertEqual(word.status()["threshold"], 0.5)
        self.assertEqual(word.status()["window"], 3)
        with mock.patch.object(ww, "_now_ms", _mic.clock):
            self.assertIsNotNone(word.listen(timeout=1))


class ButtonsTest(unittest.TestCase):
    def test_idle_loop_does_not_ask_pulse(self):
        calls = []

        class Audio:
            def bt_audio(self):
                calls.append(1)
                return False

        class Buttons:
            events = []

            def poll(self, now_ms=None):
                return self.events

        agent = Agent()
        agent.services["audio"] = Audio()
        agent.services["buttons"] = Buttons()
        agent.router = ButtonRouter()
        for _ in range(100):
            self.assertEqual(agent._poll_buttons(), [])
            self.assertFalse(agent._poll_capture_cancel())
        self.assertEqual(calls, [])
        Buttons.events = [("circle", "click", 1)]
        agent.state.state = "asr"
        self.assertTrue(agent._poll_capture_cancel())
        self.assertEqual(len(calls), 1)


class WakeWord:
    def __init__(self):
        self.stops = 0
        self.tuned = None
        self.stats = {"best": 0.0, "peak": 0.0, "level": None, "lost_ms": 0,
                      "away_ms": 0, "read_ms": 0}

    def tune(self, threshold=None, window=None):
        self.tuned = (threshold, window)

    def take_stats(self):
        return self.stats

    def stop(self):
        self.stops += 1

    def listen(self, timeout=None):
        return None


class SwitchTest(unittest.TestCase):
    def speech(self, **options):
        speech = Speech(ww=WakeWord(), asr=object(), **options)
        return speech.open()

    def test_reopens_microphone_only_on_change(self):
        speech = self.speech(music_mic="front_rear")
        agent = Agent()
        agent.services["speech"] = speech
        for state, music, stops in (
                (STATE_BASE, False, 0), (STATE_MEDIA, True, 1),
                (STATE_MEDIA, True, 1), (STATE_SPEAK, True, 1),
                (STATE_BASE, False, 2), (STATE_BT_MODE, False, 2)):
            agent.state.state = state
            agent._poll_keyword(0)
            self.assertEqual(speech.info()["music"], music, state)
            self.assertEqual(speech._ww.stops, stops, state)
        self.assertEqual(agent.pending, [])

    def test_microphone_for_each_mode(self):
        for mode, expected in (
                ("front_rear", {"source": "mics", "spatial": True}),
                ("speex", {"source": "speex", "window_ms": 60}),
                ("mono", {"source": "mics"})):
            speech = self.speech(music_mic=mode)
            self.assertEqual(speech._ww_mic(), {"source": "mics"})
            speech.set_music(True)
            self.assertEqual(speech._ww_mic(), expected, mode)

    def test_threshold_and_window_for_radio(self):
        speech = self.speech(music_mic="speex", threshold=0.95, window=8,
                             music_threshold=0.7, music_window=5)
        speech.set_music(True)
        self.assertEqual(speech._ww.tuned, (0.7, 5))
        speech.set_music(False)
        self.assertEqual(speech._ww.tuned, (0.95, 8))

    def test_stats_are_logged(self):
        speech = self.speech(music_mic="speex")
        clock = Clock()

        def printed(seconds):
            text = io.StringIO()
            with contextlib.redirect_stdout(text):
                for _ in range(seconds):
                    speech.wait_keyword(timeout=0)
                    clock.now += 1000
            return text.getvalue()

        with mock.patch.object(speech_module, "_now_ms", clock):
            self.assertEqual(printed(30), "")
            speech._ww.stats = {"best": 0.412, "peak": 0.9,
                                "level": -23.4, "lost_ms": 40,
                                "away_ms": 90, "read_ms": 30}
            self.assertEqual(
                printed(10),
                "WW stats mono best 0.41 peak 0.90 level -23 lost 40 "
                "away 90 read 30\n")
            speech._ww.stats = {"best": 0.0, "peak": 0.0,
                                "level": None, "lost_ms": 0,
                                "away_ms": 0, "read_ms": 0}
            speech.set_music(True)
            self.assertEqual(
                printed(21),
                "WW stats speex best 0.00 peak 0.00 level - lost 0 "
                "away 0 read 0\n" * 2)

    def test_rejects_and_broken_confirm_are_logged(self):
        speech = self.speech(music_mic="speex", confirm_model="вторая")
        rejects = [[{"average": 0.96, "confirm": 0.031, "level": -84.2}]]
        speech._ww.confirm_error = "нет файла"
        speech._ww.take_rejects = lambda: rejects.pop() if rejects else []
        # Слово повторили и приняли: прошлый отказ всё равно в журнале.
        speech._ww.listen = lambda timeout=None: {"average": 0.97}
        text = io.StringIO()
        with contextlib.redirect_stdout(text):
            for _ in range(3):
                self.assertIsNotNone(speech.wait_keyword(timeout=0))
        self.assertEqual(
            text.getvalue(),
            "WW blocked 0.96 level -84 confirm 0.03\n"
            "WW confirm failed: нет файла\n")

    def test_confirm_reaches_the_detector(self):
        speech = Speech(asr=object(), confirm_model="/m/два.json",
                        confirm_threshold=0.1, confirm_mode="any",
                        confirm_floor=0.2)
        config = speech.open()._ww.config
        self.assertEqual(config.confirm_mode, "any")
        self.assertEqual(config.confirm_floor, 0.2)
        self.assertEqual(config.confirm_model, "/m/два.json")
        self.assertEqual(config.confirm_threshold, 0.1)
        self.assertIsNone(
            Speech(asr=object(), confirm_model="").open()
            ._ww.config.confirm_model)

    def test_broken_source_falls_back_to_mono(self):
        speech = self.speech(music_mic="speex")

        def broken(timeout=None):
            raise OSError("нет источника")

        speech.set_music(True)
        speech._ww.listen = broken
        self.assertIsNone(speech.wait_keyword(timeout=0))
        self.assertFalse(speech.set_music(True))
        self.assertEqual(speech._ww_mic(), {"source": "mics"})
        with self.assertRaises(AgentError):
            speech.wait_keyword(timeout=0)
        # Следующее включение радио - новая попытка.
        speech.set_music(False)
        self.assertTrue(speech.set_music(True))

    def test_other_source_is_kept(self):
        speech = self.speech(music_mic="front_rear", mic_source="speex")
        self.assertFalse(speech.set_music(True))
        self.assertEqual(speech._ww_mic(), {"source": "speex"})

    def test_settings(self):
        for text, expected in (("", "speex"),
                               ("[ww]\nmusic_mic=front_rear\n",
                                "front_rear"),
                               ("[ww]\nmusic_mic=wrong\n", "speex")):
            speech = build_speech(Settings.from_text(text))
            self.assertEqual(speech.music_mic, expected)
            self.assertEqual(speech.music_threshold, 0.9)
            self.assertEqual(speech.music_window, 8)
            self.assertIsNone(speech.confirm_model)
            self.assertEqual(speech.confirm_floor, 0.1)
        speech = build_speech(Settings.from_text(
            "[ww]\nconfirm_model=/m/два.json\nconfirm_threshold=0.1\n"
            "confirm_mode=Any\nconfirm_floor=0.3\n"))
        self.assertEqual(speech.confirm_mode, "any")
        self.assertEqual(speech.confirm_floor, 0.3)
        self.assertEqual(speech.confirm_model, "/m/два.json")
        self.assertEqual(speech.confirm_threshold, 0.1)


if __name__ == "__main__":
    unittest.main()
