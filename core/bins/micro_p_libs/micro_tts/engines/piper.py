"""Локальный Piper TTS: HTTP API, WAV PCM `s16le` моно."""

import json

from micro_tts.cache.codec import WavCodec
from micro_tts.engine.base import AudioFormat, Engine
from micro_tts.errors import TtsError
from micro_tts.net import http

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5000
DEFAULT_VOICE = "ru_RU-ruslan-medium"
DEFAULT_SAMPLE_RATE = 22050
DEFAULT_TIMEOUT = 15.0
PATH = "/synthesize"


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise TtsError("{} должен быть непустой строкой".format(name))
    return value.strip()


def _number(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TtsError("{} должен быть числом".format(name))
    value = float(value)
    if value < low or value > high:
        raise TtsError("{} должен быть в {}…{}".format(name, low, high))
    return value


class PiperEngine(Engine):
    name = "piper"
    version = "1"

    def __init__(self):
        Engine.__init__(self)
        self.host = DEFAULT_HOST
        self.port = DEFAULT_PORT
        self.voice = DEFAULT_VOICE
        self.speed = 1.0
        self.sample_rate = DEFAULT_SAMPLE_RATE
        self.timeout = DEFAULT_TIMEOUT
        self._transport = http

    def open(self, voice=None, rate=1.0, pitch=1.0, **options):
        self.host = _text(options.get("host", DEFAULT_HOST), "host")
        port = options.get("port", DEFAULT_PORT)
        if isinstance(port, bool) or not isinstance(port, int):
            raise TtsError("port должен быть целым числом")
        if port < 1 or port > 65535:
            raise TtsError("port должен быть в 1…65535")
        self.port = port
        self.voice = _text(
            DEFAULT_VOICE if voice is None else voice, "voice")
        self.speed = _number(options.get("speed", rate), "speed", 0.1, 3.0)
        sample_rate = options.get("sample_rate", DEFAULT_SAMPLE_RATE)
        if isinstance(sample_rate, bool) or not isinstance(sample_rate, int):
            raise TtsError("sample_rate должен быть целым числом")
        if sample_rate <= 0:
            raise TtsError("sample_rate должен быть положительным")
        self.sample_rate = sample_rate
        self.timeout = _number(
            options.get("timeout", DEFAULT_TIMEOUT), "timeout", 1, 120)
        self._transport = options.get("transport") or http
        self._opened = True
        return self

    def capabilities(self):
        return {
            "stream": False,
            "ssml": False,
            "rate": True,
            "pitch": False,
            "voices": False,
        }

    def cache_tag(self):
        return "{}:{}:{}:{}:{:.2f}:{}".format(
            self.name, self.version, self.host, self.voice,
            self.speed, self.sample_rate)

    def format(self):
        self._require_opened()
        return AudioFormat(self.sample_rate)

    def synthesize(self, text):
        self._require_opened()
        text = _text(text, "text")
        body = json.dumps({
            "text": text,
            "voice": self.voice,
            "length_scale": round(1.0 / self.speed, 4),
        }).encode("utf-8")
        status, _headers, payload = self._transport.post(
            self.host, PATH, body,
            headers={"Content-Type": "application/json"},
            timeout=self.timeout, secure=False, port=self.port)
        if status != 200:
            raise TtsError("Piper: HTTP {}".format(status))
        try:
            pcm, rate = WavCodec().decode(payload)
        except TtsError as exc:
            raise TtsError("Piper: {}".format(exc))
        if rate != self.sample_rate:
            raise TtsError("Piper: WAV {} Гц вместо {} Гц".format(
                rate, self.sample_rate))
        return pcm

    def request_bytes(self):
        return 4096
