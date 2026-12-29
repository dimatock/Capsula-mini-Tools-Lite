import contextlib
import io
import sys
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
from micro_ww import ww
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


if __name__ == "__main__":
    unittest.main()
