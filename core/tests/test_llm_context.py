import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))

from micro_agent.agent import build_llm, clock_text
from micro_agent.settings import Settings
from micro_llm.session import ChatSession


class ClockTextTest(unittest.TestCase):
    def test_format(self):
        self.assertEqual(
            clock_text((2026, 12, 28, 17, 5, 0, 0, 362)),
            "Сейчас понедельник, 28 декабря 2026 года, 17:05.")
        self.assertIn("воскресенье, 1 марта",
                      clock_text((2026, 3, 1, 0, 0, 0, 6, 60)))

    def test_unsynced_clock_is_hidden(self):
        self.assertEqual(clock_text((1970, 1, 1, 0, 3, 0, 3, 1)), "")

    def test_build_llm_uses_clock(self):
        self.assertIs(build_llm(Settings(text="")).context, clock_text)


class ContextTest(unittest.TestCase):
    def test_fresh_for_every_request_and_not_in_history(self):
        values = ["Сейчас 17:05.", "Сейчас 17:06."]
        session = ChatSession(system="Промпт.", context=lambda: values.pop(0))
        first = session.prepare("раз", 0)
        session.commit("раз", "ответ", 0)
        second = session.prepare("два", 1)
        self.assertEqual(first[0]["content"], "Промпт. Сейчас 17:05.")
        self.assertEqual(second[0]["content"], "Промпт. Сейчас 17:06.")
        self.assertEqual([item["content"] for item in second[1:]],
                         ["раз", "ответ", "два"])

    def test_no_context(self):
        self.assertEqual(ChatSession(system="Промпт.").prepare("раз", 0)[0],
                         {"role": "system", "content": "Промпт."})
        self.assertEqual(len(ChatSession().prepare("раз", 0)), 1)

    def test_broken_context_does_not_block_question(self):
        def broken():
            raise ValueError("clock")
        session = ChatSession(system="Промпт.", context=broken)
        self.assertEqual(session.prepare("раз", 0)[0]["content"], "Промпт.")


if __name__ == "__main__":
    unittest.main()
