import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))

from micro_tts import audio
from micro_tts.engine.registry import get_engine
from micro_tts.engines.piper import PiperEngine
from micro_tts.errors import TtsError
from micro_agent.settings import Settings


class Transport:
    def __init__(self, status=200, payload=None, rate=22050):
        self.status = status
        self.payload = payload
        self.rate = rate
        self.calls = []

    def post(self, host, path, body, **options):
        self.calls.append((host, path, json.loads(body.decode("utf-8")), options))
        payload = self.payload
        if payload is None:
            payload = audio.wav_header(4, self.rate) + b"\x01\x00\x02\x00"
        return self.status, {}, payload


class PiperEngineTest(unittest.TestCase):
    def test_synthesize_wav(self):
        transport = Transport()
        engine = PiperEngine().open(
            host="192.168.88.63", port=5000, voice="ru_RU-ruslan-medium",
            sample_rate=22050, speed=2.0, timeout=3, transport=transport)
        self.assertEqual(engine.synthesize("Привет"), b"\x01\x00\x02\x00")
        host, path, body, options = transport.calls[0]
        self.assertEqual((host, path), ("192.168.88.63", "/synthesize"))
        self.assertEqual(body, {
            "text": "Привет", "voice": "ru_RU-ruslan-medium",
            "length_scale": 0.5,
        })
        self.assertEqual(options["port"], 5000)
        self.assertFalse(options["secure"])

    def test_rejects_bad_response(self):
        with self.assertRaisesRegex(TtsError, "HTTP 503"):
            PiperEngine().open(transport=Transport(status=503)).synthesize("Тест")
        with self.assertRaisesRegex(TtsError, "WAV 16000 Гц"):
            PiperEngine().open(transport=Transport(rate=16000)).synthesize("Тест")
        with self.assertRaisesRegex(TtsError, "Piper: не WAV"):
            PiperEngine().open(transport=Transport(payload=b"bad" * 16)).synthesize("Тест")

    def test_registered(self):
        self.assertIsInstance(get_engine("piper"), PiperEngine)

    def test_default_settings_accept_piper_rate(self):
        settings = Settings(text="")
        self.assertEqual(settings.errors, [])
        self.assertEqual(settings.get("tts", "engine"), "piper")
        self.assertEqual(settings.get_int("tts", "sample_rate", 8000, 48000), 22050)


if __name__ == "__main__":
    unittest.main()
