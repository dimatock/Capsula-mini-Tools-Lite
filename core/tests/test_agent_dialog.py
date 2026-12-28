import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))

from micro_agent.agent import Agent
from micro_agent.core import events as ev
from micro_agent.core.state import STATE_SPEAK


class Speech:
    def __init__(self):
        self.calls = 0

    def wait_keyword(self, timeout=0):
        self.calls += 1
        return object()


class DialogTest(unittest.TestCase):
    def test_wake_word_does_not_interrupt_speech(self):
        speech = Speech()
        agent = Agent()
        agent.services["speech"] = speech
        agent.state.state = STATE_SPEAK
        agent._poll_keyword(1000)
        self.assertEqual(speech.calls, 0)
        self.assertFalse(any(event.kind == ev.KEYWORD_DETECTED
                             for event in agent.pending))


if __name__ == "__main__":
    unittest.main()
