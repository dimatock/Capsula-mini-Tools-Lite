import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))

from micro_agent.agent import Agent
from micro_agent.commands import CommandContext
from micro_agent.core import events as ev
from micro_agent.core.events import Event


class Audio:
    def __init__(self):
        self.calls = []

    def volume_up(self):
        self.calls.append("up")


class Radio:
    announce = False

    def __init__(self):
        self.started = []

    def status(self):
        return {"radio": {"state": "idle"}}

    def pick_last(self):
        return {"name": "Джаз", "url": "http://example.test/jazz"}

    def start(self, station):
        self.started.append(station["name"])


class NameTest(unittest.TestCase):
    def run_text(self, text, name=""):
        agent = Agent(name=name)
        audio = Audio()
        radio = Radio()
        agent.command_context = CommandContext(audio=audio)
        agent.services["radio"] = radio
        event = agent._commands_for(Event(ev.UTTERANCE, text=text))
        return event, audio, radio

    def test_command_after_name(self):
        event, audio, _radio = self.run_text("Морти, громче!")
        self.assertEqual(event.kind, ev.COMMAND_EXECUTED)
        self.assertEqual(audio.calls, ["up"])

    def test_radio_after_name(self):
        for text in ("Морти, включи радио", "включи радио"):
            _event, _audio, radio = self.run_text(text)
            self.assertEqual(radio.started, ["Джаз"], text)

    def test_name_from_wake_model(self):
        event, _audio, _radio = self.run_text("Умка, отмена", name="Умка")
        self.assertEqual(event.kind, ev.CANCEL)

    def test_question_goes_to_llm(self):
        event, _audio, _radio = self.run_text("Морти, почему небо голубое?")
        self.assertIsNone(event)


if __name__ == "__main__":
    unittest.main()
