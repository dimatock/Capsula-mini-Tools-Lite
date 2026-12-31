import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))

from micro_agent.agent import Agent, wake_names
from micro_agent.commands import CommandContext, parse
from micro_agent.core import events as ev
from micro_agent.core.events import Event
from micro_agent.core.state import (
    CMD_RADIO_RESUME, CMD_THINK, STATE_ASR, STATE_BASE, STATE_BT_MODE,
    STATE_MEDIA)
from micro_agent.intent import normalize, strip_name
from micro_ww.names import model_name, model_phrase


class Audio:
    def __init__(self):
        self.calls = []

    def volume_up(self):
        self.calls.append("up")


class Ui:
    def show_date(self, now_ms):
        pass


class Settings:
    def __init__(self, model):
        self.model = model

    def get(self, section, name):
        return self.model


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
    def run_text(self, text, model="Морти.json"):
        agent = Agent(names=wake_names(Settings(model)))
        audio = Audio()
        radio = Radio()
        agent.command_context = CommandContext(audio=audio, ui=Ui())
        agent.services["radio"] = radio
        event = agent._commands_for(Event(ev.UTTERANCE, text=text))
        return event, audio, radio

    def test_command_after_name(self):
        event, audio, _radio = self.run_text("Морти, громче!")
        self.assertEqual(event.kind, ev.COMMAND_EXECUTED)
        self.assertEqual(audio.calls, ["up"])

    def test_radio_after_name(self):
        for text in ("Морти, включи радио", "включи радио",
                     "включи радио, Морти"):
            _event, _audio, radio = self.run_text(text)
            self.assertEqual(radio.started, ["Джаз"], text)

    def test_name_from_wake_model(self):
        event, _audio, _radio = self.run_text("Умка, отмена", "/home/умка.json")
        self.assertEqual(event.kind, ev.CANCEL)

    def test_compound_wake_phrase(self):
        for text in ("Эй, Железяка, покажи дату", "Железяка, покажи дату",
                     "покажи дату"):
            event, _audio, _radio = self.run_text(text, "эй_железяка.json")
            self.assertIsNotNone(event, text)
            self.assertEqual(event.kind, ev.COMMAND_EXECUTED, text)

    def test_bare_compound_wake_phrase(self):
        names = tuple(normalize(name) for name in wake_names(Settings("эй_железяка.json")))
        self.assertEqual(strip_name("эй железяка", names), "")
        self.assertEqual(strip_name("железяка", names), "")

    def test_model_names(self):
        for path, name, phrase in (
                ("/m/эй_железяка.json", "Железяка", "эй железяка"),
                ("hey_jarvis.tflite", "Jarvis", "hey jarvis"),
                ("/m/20261228135801_Морти.json", "Морти", "Морти"),
                ("", "", ""), (None, "", "")):
            self.assertEqual((model_name(path), model_phrase(path)),
                             (name, phrase), path)

    def test_question_goes_to_llm(self):
        event, _audio, _radio = self.run_text("Морти, почему небо голубое?")
        self.assertIsNone(event)



class StopTest(unittest.TestCase):
    """«Стоп» выключает всё, что звучит, в любом состоянии."""

    class Radio:
        def __init__(self, error=None):
            self.stops = 0
            self.error = error

        def stop(self):
            self.stops += 1
            if self.error:
                raise self.error

    class Audio:
        def __init__(self, playing=False):
            self.playing = playing
            self.disabled = 0

        def bt_audio(self):
            return self.playing

        def bt_disable(self):
            self.disabled += 1

    def say(self, text, mode=STATE_MEDIA, playing=False, error=None):
        agent = Agent(names=("Морти",))
        radio, audio = self.Radio(error), self.Audio(playing)
        agent.services.update(radio=radio, audio=audio)
        agent.state.state = STATE_ASR
        agent.state.return_mode = mode
        agent.state.dialog_active = True
        commands = agent.handle(Event(ev.UTTERANCE, text=text))
        return agent, radio, audio, [item["name"] for item in commands]

    def test_stops_radio(self):
        for text in ("Стоп.", "Морти, стоп!", "stop", "стоп стоп",
                     "стоп радио", "выключи радио", "Выключи", "выключи всё",
                     "останови музыку", "выключи плеер, пожалуйста"):
            agent, radio, audio, names = self.say(text)
            self.assertEqual(radio.stops, 1, text)
            self.assertEqual(audio.disabled, 0, text)
            self.assertEqual(agent.state.state, STATE_BASE, text)
            self.assertFalse(agent.state.dialog_active, text)
            self.assertNotIn(CMD_RADIO_RESUME, names, text)
            self.assertNotIn(CMD_THINK, names, text)

    def test_stops_phone(self):
        for mode, playing in ((STATE_BT_MODE, False), (STATE_BASE, True)):
            agent, _radio, audio, _names = self.say("стоп", mode, playing)
            self.assertEqual(audio.disabled, 1)
            self.assertEqual(agent.state.state, STATE_BASE)

    def test_broken_radio_does_not_block_the_rest(self):
        agent, _radio, audio, _names = self.say(
            "стоп", STATE_BT_MODE, error=OSError("сеть"))
        self.assertEqual(audio.disabled, 1)
        self.assertEqual(agent.state.state, STATE_BASE)

    def test_other_phrases_keep_their_meaning(self):
        for text in ("не выключай радио", "выключи свет", "выключи блютус",
                     "что такое стоп кран", "стоп диалог", "радио",
                     "выключи автояркость", "почему не работает стоп"):
            _agent, radio, _audio, _names = self.say(text)
            self.assertEqual(radio.stops, 0, text)


class MatchTest(unittest.TestCase):
    def check(self, cases):
        for text, expected in cases:
            command = parse(text)
            self.assertEqual(command.name if command else None, expected, text)

    def test_commands(self):
        self.check((
            ("громче", "volume.up"),
            ("сделай погромче, я не слышу", "volume.up"),
            ("сделай звук побольше", "volume.up"),
            ("прибавь громкость", "volume.up"),
            ("плюс", "volume.up"),
            ("сделай чуть потише музыку пожалуйста", "volume.down"),
            ("убавь звук", "volume.down"),
            ("громкость минус", "volume.down"),
            ("включи блютус", "bluetooth.on"),
            ("отключи этот Bluetooth", "bluetooth.off"),
            ("покажи дату", "date"),
            ("какое сегодня число?", "date"),
            ("подмигни", "face"),
            ("улыбнись, пожалуйста", "face"),
            ("спокойной ночи", "face"),
            ("пора спать", "face"),
            ("покажи грустное лицо", "face"),
            ("покажи глаза", "face"),
            ("включи автояркость", "auto.on"),
            ("выключи автояркость", "auto.off"),
            ("включи, пожалуйста, автояркость", "auto.on"),
            ("отключи автоматическую яркость", "auto.off"),
            ("автояркость вкл", "auto.on"),
            ("выведи дату", "date"),
            ("назови дату", "date"),
            ("подскажи, какое сегодня число", "date"),
            ("покажи дату на экран", "date"),
            ("покажи-ка дату", "date"),
            ("слушай, покажи дату", "date"),
            ("можешь показать дату", "date"),
            ("включи автояркость, а то ничего не видно", "auto.on"),
            ("что-то темно, включи автояркость", "auto.on"),
            ("что-то тихо, сделай громче", "volume.up"),
        ))

    def test_questions_go_to_llm(self):
        self.check([(text, None) for text in (
            "какое расписание у автобуса",
            "что такое сонет",
            "расскажи про большой театр",
            "сколько будет два плюс три больше пяти",
            "какое число пи",
            "какой сегодня курс доллара",
            "сегодняшние новости",
            "какое завтра число",
            "какой сегодня день недели",
            "кто первый кандидат в президенты",
            "почему ночью звуки громче",
            "как включить блютус",
            "напомни выключить блютус",
            "поставь будильник, мне рано не спать",
            "как включить автояркость",
            "что такое автояркость",
            "почему нельзя включить автояркость",
            "автояркость включена",
            "можно ли выключить автояркость на айфоне",
            "подскажи, как включить автояркость",
            "я забыл выключить автояркость",
            "можно ли включить блютус",
            "включи грустную",
            "мне большую, пожалуйста",
            "не включай автояркость",
            "не включи автояркость",
            "не выключи автояркость",
            "покажи дату и время",
            "назови дату рождения Пушкина",
            "назови число пи",
            "что такое улыбка",
            "расскажи про улыбку Джоконды",
            "удивительно",
            "больше",
        )])

    def test_every_face_is_reachable(self):
        for text, face in (("спи", "flat"), ("подмигни", "wink"),
                           ("улыбнись", "smile"), ("удивись", "wide"),
                           ("покажи улыбку", "smile"), ("улыбки", "smile"),
                           ("улыбнитесь", "smile"), ("улыбайся", "smile"),
                           ("подмигните", "wink"), ("спите", "flat"),
                           ("сделай удивлённое лицо", "wide"),
                           ("удиви меня", "wide"), ("широко", "big"),
                           ("улыбнись широко", "smile"),
                           ("подмигни ещё раз", "wink"),
                           ("ладно, спокойной ночи", "flat"),
                           ("покажи большие глаза", "big"),
                           ("грустно", "narrow"), ("покажи глаза", "eyes"),
                           ("спокойно", "calm"), ("круглый", "round"),
                           ("большой", "big"), ("покажи смайлик", "round"),
                           ("покажи лицо", "round")):
            command = parse(text)
            self.assertEqual((command.name, command.face), ("face", face), text)


if __name__ == "__main__":
    unittest.main()
