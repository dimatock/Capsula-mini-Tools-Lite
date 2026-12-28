import sys
import unittest
from array import array
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))

from micro_agent.agent import Agent, build_speech
from micro_agent.core.state import (
    STATE_BASE, STATE_BT_MODE, STATE_MEDIA, STATE_SPEAK)
from micro_agent.errors import AgentError
from micro_agent.modules.speech import Speech
from micro_agent.settings import Settings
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


class WakeWord:
    def __init__(self):
        self.stops = 0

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
                ("speex", {"source": "speex"}),
                ("mono", {"source": "mics"})):
            speech = self.speech(music_mic=mode)
            self.assertEqual(speech._ww_mic(), {"source": "mics"})
            speech.set_music(True)
            self.assertEqual(speech._ww_mic(), expected, mode)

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


if __name__ == "__main__":
    unittest.main()
