"""«Включи радио шоколад»: разбор фразы, выбор станции, запасные потоки."""

import contextlib
import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))

from micro_agent.agent import Agent
from micro_agent.core import events as ev
from micro_agent.core.events import Event
from micro_agent.core.state import CMD_SPEAK, STATE_BASE, STATE_MEDIA
from micro_agent.intent import normalize
from micro_agent.modules.radio import RadioModule
from micro_agent.radio_request import SURE, parse
from micro_radio.selector import Selector
from micro_radio.text import match_keys

NAMES = (
    "SECTOR | Jazz 192", "SECTOR | Jazz FLAC", "Радио Шоколад",
    "Радио Шоколад Нижний Новгород 96.4 FM", "Шоколадный рай",
    "Европа Плюс Вологда 100.2 FM", "Европа Плюс", "Европа Плюс (Пермь)",
    "РУССКОЕ 1995-2005 [HDR FLAC]", "Русское радио", "Ретро FM",
    "Маяк", "Радио Маяк", "Радио Орфей - Бельканто", "Радио Орфей (Orpheus)",
    "лав радио Магнитогорск", "Love Radio", "Авторадио",
)


def stations():
    return [{"name": name, "url": "http://example.test/%d" % index,
             "keys": match_keys(name)["keys"]}
            for index, name in enumerate(NAMES)]


class Radio:
    announce = False
    announce_auto = False
    auto_next = True

    def __init__(self):
        self.selector = Selector(stations())
        self.started = []
        self.broken = False

    def pick(self, text):
        return self.selector.choose(text)

    def pick_last(self):
        return {"name": "последняя", "url": "last"}

    def pick_random(self):
        return {"name": "случайная", "url": "random"}

    def status(self):
        return {"radio": {"state": "idle"}}

    def start(self, station):
        self.started.append(station["name"])
        if self.broken:
            raise OSError("нет плеера")


class Base(unittest.TestCase):
    def setUp(self):
        self.agent = Agent(names=["Морти"])
        self.radio = self.agent.services["radio"] = Radio()

    def run_quiet(self, function, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            return function(*args)

    def say(self, text):
        self.radio.started = []
        event = self.run_quiet(
            self.agent._commands_for, Event(ev.UTTERANCE, text=text))
        return event, (self.radio.started or [None])[0]


class RequestTest(Base):
    def test_ways_to_ask(self):
        for text in (
                "Морти, включи радио шоколад.", "Включи радиошоколад.",
                "Включить радиошоколад.", "Включи радио-шоколад.",
                "Включи радио, шоколад.", "Включи ради шоколад.",
                "В кучи радио шоколад.", "Включерать радиошоколад.",
                "Включи станцию Шоколад.", "Включи радиостанцию Шоколад.",
                "Включи мне радио Шоколад, пожалуйста.",
                "Хочу послушать радио Шоколад.", "Давай радио Шоколад.",
                "Переключи радио на Шоколад.", "Включи Шоколад.",
                "Радио Шоколад."):
            self.assertEqual(self.say(text)[1], "Радио Шоколад", text)

    def test_right_station(self):
        for text, name in (
                ("включи Европу Плюс", "Европа Плюс"),
                ("включи русское радио", "Русское радио"),
                ("включи радио маяк", "Радио Маяк"),
                ("включи радио орфей", "Радио Орфей (Orpheus)"),
                ("включи лав радио", "Love Radio"),
                ("включи радио ретро эф эм", "Ретро FM"),
                ("включи радиоретро FM", "Ретро FM"),
                ("включи радио джаз", "SECTOR | Jazz FLAC"),
                ("включи авторадио", "Авторадио"),
                ("включи радио", "последняя"),
                ("включи любое радио", "случайная"),
                ("смени станцию", "случайная"),
                ("включи другую станцию", "случайная")):
            self.assertEqual(self.say(text)[1], name, text)

    def test_not_a_request(self):
        for text in (
                "включи свет", "включи свет на кухне", "поставь таймер",
                "включи шоколадный торт", "хочу шоколад и чай",
                "ты включил радио шоколад?", "какое радио включить",
                "почему ты не включил радио шоколад",
                "включил радио шоколад и забыл", "не включай радио",
                "радио шоколад закрыли", "радио", "радио сломалось",
                "включи радиоприемник", "включи радионяню",
                "расскажи про радио шоколад", "хочу спать", "давай",
                "давай без радио", "давай не радио", "хочу купить радио",
                "можно выключить радио", "слушай радио не работает",
                "можешь поставить радио на паузу",
                "хочу узнать какое радио играет",
                "можешь рассказать кто изобрел радио",
                "поставь на маяк", "найди маяк", "включи бельканто",
                "найди другое", "включи другую", "поставь следующую",
                "найди ближайшую станцию метро", "станция маяк",
                "включи зарядную станцию", "хочу на станцию",
                "давай ради интереса", "включи ради меня музыку",
                "включи радиошоу", "включи радиоканал"):
            event, name = self.say(text)
            self.assertIsNone(event, text)
            self.assertIsNone(name, text)

    def test_unknown_station(self):
        event, name = self.say("включи радио абракадабра")
        self.assertEqual(event.kind, ev.RADIO_NOT_FOUND)
        self.assertIsNone(name)

    def test_parse(self):
        self.assertEqual(
            parse(normalize("Включи радиошоколад.")),
            {"query": "шоколад", "queries": ["радио шоколад", "шоколад"],
             "level": SURE, "change": False})
        self.assertEqual(parse("включи наше радио")["queries"],
                         ["наше радио", "наше"])
        for text in ("", "на", "включи", "включи на", "ради", "давай ну"):
            self.assertIsNone(parse(text), text)


class FallbackTest(Base):
    def fail(self, url):
        """Поток не открылся: что агент запустил и что сказал."""
        self.radio.started = []
        commands = self.run_quiet(self.agent.handle, Event(
            ev.RADIO_FAILED, station="x", url=url, error="http: код 404"))
        commands = commands + self.run_quiet(self.agent.handle, [])
        said = [item["data"]["text"] for item in commands
                if item["name"] == CMD_SPEAK]
        return self.radio.started, said

    def url(self, name):
        return "http://example.test/%d" % NAMES.index(name)

    def test_other_stream_then_message(self):
        self.run_quiet(self.agent.handle, Event(
            ev.UTTERANCE, text="включи радио шоколад"))
        self.assertEqual(self.radio.started, ["Радио Шоколад"])
        regional = "Радио Шоколад Нижний Новгород 96.4 FM"
        self.assertEqual(self.fail(self.url("Радио Шоколад")),
                         ([regional], []))
        self.assertEqual(self.agent.state.state, STATE_MEDIA)
        started, said = self.fail(self.url(regional))
        self.assertEqual(started, [])
        self.assertEqual(said, ["Станция Радио Шоколад не отвечает"])
        self.assertEqual(self.agent.state.return_mode, STATE_BASE)

    def test_random_station_is_replaced_as_before(self):
        self.say("включи любое радио")
        self.assertEqual(self.fail("random")[0], ["случайная"])

    def test_station_that_played_is_replaced_as_before(self):
        self.say("включи радио шоколад")
        url = self.url("Радио Шоколад")
        self.run_quiet(self.agent.handle, Event(
            ev.RADIO_STARTED, station="Радио Шоколад", url=url))
        self.assertEqual(self.fail(url)[0], ["случайная"])

    def test_old_request_does_not_affect_next_station(self):
        self.say("включи радио шоколад")
        self.say("включи любое радио")
        self.assertEqual(self.fail("random")[0], ["случайная"])

    def test_player_is_down(self):
        self.radio.broken = True
        self.run_quiet(self.agent.handle, Event(
            ev.UTTERANCE, text="включи радио шоколад"))
        self.assertEqual(self.agent.state.state, STATE_BASE)

    def test_named_station_is_tried_despite_old_error(self):
        for item in self.radio.selector.stations:
            if item["name"] == "Европа Плюс":
                item["unavailable"] = True
        choice = self.radio.pick(["радио европа плюс", "европа плюс"])
        self.assertEqual(choice["station"]["name"], "Европа Плюс")
        self.assertEqual(
            sorted(item["name"] for item in choice["alternates"]),
            ["Европа Плюс (Пермь)", "Европа Плюс Вологда 100.2 FM"])

    def test_similar_name_is_not_a_replacement(self):
        for query in ("радио орфей", "русское радио", "шоколад"):
            names = [item["name"]
                     for item in self.radio.pick(query)["alternates"]]
            for name in ("Радио Орфей - Бельканто", "Шоколадный рай",
                         "РУССКОЕ 1995-2005 [HDR FLAC]"):
                self.assertNotIn(name, names, query)

    def test_stop_after_error_does_not_cut_the_message(self):
        """RADIO_STOPPED после ошибки оборвал бы «не отвечает»."""
        station = stations()[2]

        class Client:
            state = "opening"

            def play(self, url):
                pass

            def poll(self, now_ms=None):
                failed = self.state == "error"
                return {"state": self.state, "url": station["url"],
                        "error": "http: код 404" if failed else None}

        module = RadioModule(player_client=Client(), state_path="/dev/null",
                             unavailable_path="/dev/null",
                             excluded_path="/dev/null")
        module.selector = Selector([station])
        module._opened = True
        module.start(station)
        kinds = []
        for state in ("opening", "error", "idle", "idle"):
            module.client.state = state
            kinds += [event.kind for event in module.poll(0)]
        self.assertEqual(kinds, [ev.RADIO_FAILED])

    def test_excluded_is_not_a_replacement(self):
        for item in self.radio.selector.stations:
            if "Нижний" in item["name"]:
                item["excluded"] = True
        self.assertEqual(self.radio.pick("шоколад")["alternates"], [])


if __name__ == "__main__":
    unittest.main()
