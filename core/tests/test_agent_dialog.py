import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))

from micro_agent.agent import Agent
from micro_agent.core import events as ev
from micro_agent.core.events import Event
from micro_agent.core.state import (
    CMD_ASR_START, STATE_ASR, STATE_BASE, STATE_SPEAK, STATE_THINK,
    StateMachine)
from micro_asr.engines.yandexv1 import YandexV1Engine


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



class FollowUpTest(unittest.TestCase):
    def ask(self, state, answer="Ответ."):
        """Один вопрос по слову активации; команды после ответа."""
        state.handle(Event(ev.KEYWORD_DETECTED))
        state.handle(Event(ev.ASR_STARTED))
        return self.follow(state, answer)

    def follow(self, state, answer="Ответ."):
        self.assertEqual(state.state, STATE_ASR)
        state.handle(Event(ev.UTTERANCE, text="вопрос"))
        self.assertEqual(state.state, STATE_THINK)
        state.handle(Event(ev.ANSWER, text=answer))
        return [item["name"] for item in state.handle(Event(ev.TTS_FINISHED))]

    def test_dialog_survives_silence(self):
        state = StateMachine(dialog=True)
        for _ in range(3):
            self.assertIn(CMD_ASR_START, self.ask(state))
            self.assertTrue(state.dialog_active)
            state.handle(Event(ev.UTTERANCE_EMPTY))
            self.assertEqual(state.state, STATE_BASE)
            self.assertFalse(state.dialog_active)
            self.assertTrue(state.dialog)

    def test_dialog_survives_command_error_and_network(self):
        for events in (
                (Event(ev.COMMAND_EXECUTED, ack="готово"),
                 Event(ev.TTS_FINISHED)),
                (Event(ev.ERROR, message="сбой"), Event(ev.ERROR_CLEARED)),
                (Event(ev.CANCEL),),
                (Event(ev.NETWORK_LOST), Event(ev.NETWORK_OK))):
            state = StateMachine(dialog=True)
            self.ask(state)
            for event in events:
                state.handle(event)
            self.assertEqual(state.state, STATE_BASE)
            self.assertIn(CMD_ASR_START, self.ask(state))

    def test_command_does_not_open_microphone(self):
        state = StateMachine(dialog=True)
        self.ask(state)
        state.handle(Event(ev.COMMAND_EXECUTED, ack="громкость повышена"))
        state.handle(Event(ev.TTS_FINISHED))
        self.assertEqual(state.state, STATE_BASE)

    def test_unheard_answer_ends_dialog(self):
        state = StateMachine(dialog=True)
        self.assertNotIn(CMD_ASR_START, self.ask(state, "Не расслышал."))
        self.assertEqual(state.state, STATE_BASE)

    def test_disabled(self):
        state = StateMachine(dialog=False)
        self.assertNotIn(CMD_ASR_START, self.ask(state))
        self.assertEqual(state.state, STATE_BASE)


class EmptySpeechTest(unittest.TestCase):
    def test_noise_is_not_an_error(self):
        engine = YandexV1Engine()
        self.assertEqual(engine._result(200, b'{"result": ""}'), "")
        self.assertEqual(engine._result(200, b'{"result": " ok "}'), "ok")
        self.assertEqual(engine._result(200, b"{}"), "")
        self.assertEqual(engine._result(200, b'{"result": null}'), "")


if __name__ == "__main__":
    unittest.main()
