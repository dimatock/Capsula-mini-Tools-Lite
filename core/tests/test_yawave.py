"""«Моя волна»: запросы к Яндексу, очередь, фразы и ход воспроизведения."""

import base64
import contextlib
import hashlib
import hmac
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))

from micro_agent.agent import Agent
from micro_agent.core import events as ev
from micro_agent.core.events import Event
from micro_agent.core.state import (
    CMD_SPEAK, STATE_ASR, STATE_BASE, STATE_MEDIA, STATE_SPEAK)
from micro_agent.intent import normalize
from micro_agent.modules.radio import RadioModule
from micro_agent.modules.wave import (
    DISLIKE, LIKE, LOST_TEXT, NO_MARK_TEXT, NO_NEXT_TEXT, UNDISLIKE, UNLIKE,
    WaveModule, wants_mark, wants_next, wants_song, wants_wave)
from micro_radio.selector import Selector
from micro_yawave import api, login
from micro_yawave.errors import (
    AUTH, CONFIG, NETWORK, REGION, RIGHTS, SERVICE, YawaveError)
from micro_yawave.wave import Wave


def entry(number, **extra):
    track = {"id": str(number), "title": "Песня %d" % number,
             "artists": [{"name": "Группа"}], "albums": [{"id": 7}],
             "durationMs": 200000}
    track.update(extra)
    return {"track": track}


def reply(result, status=200):
    return status, {}, json.dumps({"result": result}).encode()


class Http:
    """Подмена micro_llm.net.http: ответы по очереди."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def _next(self, host, path, headers, body=None):
        self.calls.append((host, path, headers or {}, body))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def get(self, host, path, headers=None, timeout=None, limit=None):
        return self._next(host, path, headers)

    def post(self, host, path, body=b"", headers=None, timeout=None,
             limit=None):
        return self._next(host, path, headers, body)


class ApiTest(unittest.TestCase):
    def client(self, *answers):
        self.http = Http(*answers)
        return api.Api("secret", self.http, clock=lambda: 1700000000)

    def kind(self, function, *args):
        with self.assertRaises(YawaveError) as caught:
            function(*args)
        return caught.exception.kind

    def test_hmac(self):
        for key in (b"k", api.SIGN_KEY, b"x" * 64, b"y" * 100):
            self.assertEqual(
                api.hmac_sha256(key, b"text"),
                hmac.new(key, b"text", hashlib.sha256).digest())

    def test_file_info_signature(self):
        path = api.file_info_path("42", 1700000000.9)
        digest = hmac.new(
            api.SIGN_KEY, b"170000000042hqmp3raw", hashlib.sha256).digest()
        sign = base64.b64encode(digest).decode().rstrip("=")
        self.assertIn("ts=1700000000&trackId=42&", path)
        self.assertTrue(path.endswith("&sign=" + api.quote(sign)))

    def test_new_session_and_next_batch(self):
        client = self.client(
            reply({"radioSessionId": "s/1", "batchId": "b",
                   "sequence": [entry(1), entry(2, available=False),
                                entry(3, title=""), {}]}),
            reply({"batchId": "c", "sequence": [entry(4)]}))
        session, tracks = client.tracks(None, ["9:9"])
        self.assertEqual(session, "s/1")
        self.assertEqual(tracks, [{
            "id": "1", "key": "1:7", "title": "Песня 1",
            "artist": "Группа", "seconds": 200, "batch": "b"}])
        host, path, headers, body = self.http.calls[0]
        self.assertEqual((host, path),
                         (api.HOST, "/rotor/session/new"))
        self.assertEqual(headers["Authorization"], "OAuth secret")
        self.assertEqual(json.loads(body), {
            "seeds": ["user:onyourwave"], "queue": ["9:9"],
            "includeTracksInResponse": True})
        session, tracks = client.tracks("s/1", [], [{"event": {}}])
        self.assertEqual(session, "s/1")
        self.assertEqual(self.http.calls[1][1], "/rotor/session/s%2F1/tracks")
        self.assertEqual(json.loads(self.http.calls[1][3]),
                         {"queue": [], "feedbacks": [{"event": {}}]})

    def test_session_is_over(self):
        for answer in (reply({}, 404), reply({}, 410),
                       reply({"unknownSession": True, "sequence": []})):
            self.assertEqual(
                self.client(answer).tracks("s", []), (None, []))
        session, tracks = self.client(reply(
            {"terminated": True, "sequence": [entry(1)]})).tracks("s", [])
        self.assertIsNone(session)
        self.assertEqual(len(tracks), 1)

    def test_errors(self):
        for answer, kind in (
                (OSError("нет сети"), NETWORK), (reply({}, 503), NETWORK),
                (reply({}, 429), NETWORK), (reply({}, 401), AUTH),
                (reply({}, 403), AUTH), (reply({}, 451), REGION),
                (reply({}, 400), SERVICE),
                ((200, {}, b"<html>"), SERVICE), ((200, {}, b"[]"), SERVICE)):
            client = self.client(answer)
            self.assertEqual(self.kind(client.tracks, None, []), kind)

    def test_search(self):
        found = [entry(1)["track"], {"id": 2, "title": "Без всего",
                                     "artists": None, "albums": None}]
        client = self.client(reply({"tracks": {"results": found}}),
                             reply({}))
        self.assertEqual([item["key"] for item in client.search("я и ты")],
                         ["1:7", "2"])
        self.assertIn("text=%D1%8F%20%D0%B8%20", self.http.calls[0][1])
        self.assertEqual(client.search("тишина"), [])

    def test_direct_link(self):
        for info in ({"url": "https://a.test/1"},
                     {"urls": ["http://a.test/0", "https://a.test/1"]}):
            self.assertEqual(
                self.client(reply(info)).link("1"), "https://a.test/1")

    def test_marks(self):
        account = reply({"account": {"uid": 77, "login": "x"}})
        done = reply({"revision": 5})
        client = self.client(account, done, done, done, done)
        client.mark("1:7")
        client.mark("1:7", remove=True)
        client.mark("1:7", dislike=True)
        client.mark("1:7", dislike=True, remove=True)
        self.assertEqual([call[1] for call in self.http.calls], [
            "/account/status",
            "/users/77/likes/tracks/add-multiple",
            "/users/77/likes/tracks/remove",
            "/users/77/dislikes/tracks/add-multiple",
            "/users/77/dislikes/tracks/remove"])
        host, _, headers, body = self.http.calls[1]
        self.assertEqual((host, body), (api.HOST, b"track-ids=1%3A7"))
        self.assertEqual(headers["Authorization"], "OAuth secret")
        self.assertEqual(headers["Content-Type"],
                         "application/x-www-form-urlencoded")

    def test_mark_refused(self):
        account = reply({"account": {"uid": 77}})
        for answers, kind in (
                ([reply({}, 401)], AUTH), ([reply({}, 403)], AUTH),
                ([reply({"account": {}})], SERVICE),
                ([reply([])], SERVICE),
                ([account, reply({}, 403)], AUTH),
                ([account, reply({}, 404)], SERVICE),
                ([account, reply("ok")], SERVICE),
                ([account, OSError("")], NETWORK)):
            self.assertEqual(
                self.kind(self.client(*answers).mark, "1:7"), kind)

    def test_old_link_without_token(self):
        xml = (b"<download-info><host>cdn.test</host><path>/p/1</path>"
               b"<ts>0a</ts><region>1</region><s>zz</s></download-info>")
        client = self.client(
            reply({"url": "https://a.test/1", "transport": "encraw"}),
            reply([{"codec": "aac", "bitrateInKbps": 999,
                    "downloadInfoUrl": "https://x.test/aac"},
                   {"codec": "mp3", "bitrateInKbps": 192,
                    "downloadInfoUrl": "https://x.test/low"},
                   {"codec": "mp3", "bitrateInKbps": 320,
                    "downloadInfoUrl": "https://x.test/high?a=1"}]),
            (200, {}, xml))
        digest = hashlib.md5(
            (api.LINK_SALT + "p/1zz").encode()).hexdigest()
        self.assertEqual(client.link("1"),
                         "https://cdn.test/get-mp3/%s/0a/p/1" % digest)
        host, path, headers, _ = self.http.calls[2]
        self.assertEqual((host, path), ("x.test", "/high?a=1"))
        self.assertNotIn("Authorization", headers)

    def test_no_subscription(self):
        self.assertEqual(self.kind(self.client(
            reply({}, 403), reply({}, 403)).link, "1"), RIGHTS)
        preview = [{"codec": "mp3", "preview": True}]
        self.assertEqual(self.kind(self.client(
            reply({}, 403), reply(preview)).link, "1"), RIGHTS)

    def test_url_must_fit_the_player_command(self):
        self.assertIsNone(api.direct_url({"url": "https://a/" + "x" * 1000}))
        self.assertIsNone(api.direct_url({"url": "https://a/b c"}))


def track(number, batch="b"):
    return dict(api.parse_track(entry(number)["track"], batch))


def song(number, title):
    return dict(track(number, None), title=title)


class FakeApi:
    def __init__(self, *batches):
        self.batches = list(batches)
        self.asked = []
        self.broken = {}
        self.songs = {}
        self.seeds = []
        self.marks = []
        self.mark_error = None

    def mark(self, key, dislike=False, remove=False):
        if self.mark_error is not None:
            raise self.mark_error
        self.marks.append((key, dislike, remove))

    def search(self, text):
        answer = self.songs.get(text, [])
        if isinstance(answer, Exception):
            raise answer
        return list(answer)

    def tracks(self, session, played, feedback=(), seed=api.SEED):
        self.seeds.append(seed)
        self.asked.append((session, list(played), list(feedback)))
        answer = self.batches.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def link(self, ident):
        error = self.broken.get(ident)
        if error is not None:
            raise error
        return "https://cdn.test/" + ident


class QueueTest(unittest.TestCase):
    def wave(self, *batches):
        self.api = FakeApi(*batches)
        return Wave(self.api, clock=lambda: 0)

    def test_history_goes_with_the_next_batch(self):
        wave = self.wave(("s", [track(1), track(2)]), ("s", [track(3)]))
        first = wave.next()
        self.assertEqual(first["url"], "https://cdn.test/1")
        wave.started(first)
        wave.finished(first)
        second = wave.next()
        wave.started(second)
        wave.skipped(second, 5000)
        wave.next()
        session, played, feedback = self.api.asked[1]
        self.assertEqual((session, played), ("s", ["1:7", "2:7"]))
        self.assertEqual(
            [item["event"]["type"] for item in feedback],
            ["radioStarted", "trackStarted", "trackFinished",
             "trackStarted", "skip"])
        self.assertEqual(feedback[2], {
            "event": {"type": "trackFinished", "trackId": "1:7",
                      "timestamp": "1970-01-01T00:00:00.000Z",
                      "totalPlayedSeconds": 200},
            "batchId": "b"})
        # Пауза не делает трек длиннее, чем он есть.
        self.assertEqual(feedback[4]["event"]["totalPlayedSeconds"], 200)

    def test_history_refused(self):
        wave = self.wave(("s", [track(1)]), YawaveError("400", SERVICE),
                         ("s", [track(2)]), ("s", [track(3)]))
        wave.next()
        self.assertEqual(wave.next()["id"], "2")
        wave.started(track(2))
        self.assertEqual(wave.next()["id"], "3")
        self.assertEqual([len(item[2]) for item in self.api.asked],
                         [0, 1, 0, 0])

    def test_history_survives_lost_connection(self):
        wave = self.wave(("s", [track(1)]), YawaveError("", NETWORK),
                         ("s", [track(2)]))
        wave.next()
        with self.assertRaises(YawaveError):
            wave.next()
        self.assertEqual(wave.next()["id"], "2")
        self.assertEqual(len(self.api.asked[2][2]), 1)

    def test_new_session_when_old_is_over(self):
        wave = self.wave(("s", [track(1)]), (None, []), ("n", [track(2)]))
        wave.next()
        self.assertEqual(wave.next()["id"], "2")
        self.assertEqual([item[0] for item in self.api.asked],
                         [None, "s", None])

    def test_no_repeats(self):
        wave = self.wave(("s", [track(1)]), ("s", [track(1), track(2)]),
                         ("s", [track(2)]))
        self.assertEqual([wave.next()["id"] for _ in range(3)],
                         ["1", "2", "2"])

    def test_unavailable_tracks(self):
        wave = self.wave(("s", [track(n) for n in range(1, 9)]))
        self.api.broken = {"1": YawaveError("", RIGHTS)}
        self.assertEqual(wave.next()["id"], "2")
        self.api.broken = {str(n): YawaveError("", RIGHTS)
                           for n in range(1, 9)}
        with self.assertRaises(YawaveError) as caught:
            wave.next()
        self.assertEqual(caught.exception.kind, RIGHTS)

    def test_connection_does_not_lose_a_track(self):
        wave = self.wave(("s", [track(1), track(2)]))
        self.api.broken = {"1": YawaveError("", NETWORK)}
        with self.assertRaises(YawaveError):
            wave.next()
        self.api.broken = {}
        self.assertEqual(wave.next()["id"], "1")


    def test_unavailable_rest_of_the_batch(self):
        wave = self.wave(("s", [track(1), track(2)]), ("s", [track(3)]))
        self.api.broken = {"2": YawaveError("", RIGHTS)}
        self.assertEqual([wave.next()["id"] for _ in range(2)], ["1", "3"])

    def test_dead_session_is_replaced(self):
        wave = self.wave(("s", [track(1)]), YawaveError("400", SERVICE),
                         YawaveError("400", SERVICE), ("n", [track(2)]))
        wave.next()
        self.assertEqual(wave.next()["id"], "2")
        self.assertEqual([item[0] for item in self.api.asked],
                         [None, "s", "s", None])

    def test_broken_last_track_of_the_batch(self):
        wave = self.wave(("s", [track(1), track(2)]), ("s", [track(3)]))
        self.api.broken = {"2": YawaveError("404", SERVICE)}
        self.assertEqual([wave.next()["id"] for _ in range(2)], ["1", "3"])

    def test_restart_keeps_the_history(self):
        old = self.wave(("s", [track(1), track(2)]), ("s", [track(3)]))
        first = old.next()
        old.started(first)
        old.skipped(first, 5)
        new = Wave(self.api, old, clock=lambda: 0)
        self.assertEqual(new.next()["id"], "3")
        session, played, feedback = self.api.asked[1]
        self.assertEqual((session, played), ("s", ["1:7"]))
        self.assertEqual(feedback[-1]["event"]["type"], "skip")

    def test_song_then_similar(self):
        wave = self.wave(("t", [track(5)]))
        self.api.songs = {"кино": [song(4, "Кино")]}
        found = wave.find("кино")
        self.assertEqual(found["url"], "https://cdn.test/4")
        wave.started(found)
        wave.finished(found)
        self.assertEqual(wave.next()["id"], "5")
        self.assertEqual(self.api.seeds, ["track:4"])
        self.assertEqual(self.api.asked[0][2], [])
        # «Моя волна» после песни не продолжает подборку похожего.
        self.api.batches = [("s", [track(6)])]
        Wave(self.api, wave, clock=lambda: 0).next()
        self.assertEqual((self.api.seeds[-1], self.api.asked[-1][0]),
                         (api.SEED, None))

    def test_song_inside_the_wave(self):
        wave = self.wave(("s", [track(1), track(2)]))
        wave.next()
        self.api.songs = {"кино": [song(4, "Кино")]}
        wave.find("кино")
        self.assertEqual(wave.next()["id"], "2")

    def test_extra_preposition(self):
        wave = self.wave()
        self.api.songs = {
            "в группа крови": [song(1, "Кровь")],
            "группа крови": [song(2, "Группа крови")],
            "в последний раз": [song(3, "В последний раз")],
            "последний раз": [song(4, "Последний раз")],
            "о любви": [song(5, "Любовь")]}
        for text, ident in (("в группа крови", "2"),
                            ("в последний раз", "3"), ("о любви", "5")):
            self.assertEqual(wave.find(text)["id"], ident)
        self.assertIsNone(wave.find("такой нет"))


class LoginTest(unittest.TestCase):
    CODE = {"device_code": "long-device-code", "user_code": "abcd", "interval": 5,
            "expires_in": 300}

    def token(self, *answers):
        self.http = Http(*[
            item if isinstance(item, Exception)
            else (200, {}, json.dumps(item).encode()) for item in answers])
        self.shown = []
        return login.request_token(
            self.http, sleep=lambda _: None, show=self.shown.append)

    def test_waits_for_the_phone(self):
        token = self.token(
            self.CODE, {"error": "authorization_pending"}, OSError("сеть"),
            {"error": "slow_down"}, {"access_token": "y0_secret"})
        self.assertEqual(token, "y0_secret")
        text = "\n".join(self.shown)
        self.assertIn("abcd", text)
        self.assertNotIn("long-device-code", text)
        self.assertNotIn("y0_secret", text)
        self.assertIn(b"scope=music%3Aread", self.http.calls[0][3])

    def test_waits_out_a_server_error(self):
        self.http = Http(
            (200, {}, json.dumps(self.CODE).encode()),
            (502, {}, b"<html>"),
            (200, {}, b'{"access_token": "y0_secret"}'))
        self.assertEqual(login.request_token(
            self.http, sleep=lambda _: None, show=lambda _: None),
            "y0_secret")

    def test_refused_and_expired(self):
        with self.assertRaises(YawaveError):
            self.token(self.CODE, {"error": "access_denied"})
        with self.assertRaises(YawaveError):
            self.token(self.CODE,
                       *[{"error": "authorization_pending"}] * 60)

    @unittest.skipIf(os.name == "nt", "права файлов есть только в POSIX")
    def test_token_file_is_private(self):
        with tempfile.TemporaryDirectory() as folder:
            path = folder + "/token"
            login.save_token("y0_secret", path)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            self.assertEqual(login.read_token(path), "y0_secret")
            self.assertEqual(os.listdir(folder), ["token"])

    def test_no_token(self):
        with tempfile.TemporaryDirectory() as folder:
            for text in (None, "", "два слова"):
                path = folder + "/token"
                if text is not None:
                    Path(path).write_text(text, encoding="utf-8")
                with self.assertRaises(YawaveError) as caught:
                    login.read_token(path)
                self.assertEqual(caught.exception.kind, CONFIG)


class PhraseTest(unittest.TestCase):
    def test_play(self):
        for text in (
                "Включи мою волну.", "Моя волна.", "Поставь мою волну",
                "Запусти мою волну!", "Включи Яндекс.Музыку.",
                "включи мою волну в яндекс музыке", "Яндекс Музыка",
                "Включить мою вагнул.", "включи мою вольну",
                "включи мою вальну", "Включи мою ванну.",
                "Поставь мой валну.", "Включи мои волну",
                "включи, пожалуйста, мою волну", "Моя вольна."):
            self.assertEqual(wants_wave(normalize(text)), (True, True), text)
        self.assertEqual(wants_wave("включи волну"), (True, False))

    def test_not_play(self):
        for text in (
                "", "включи музыку", "включи радио моя волна",
                "включи волну европа плюс", "не включай мою волну",
                "ты включил мою волну", "что такое моя волна",
                "выключи мою волну", "набери мне ванну", "моя больна",
                "волна", "моя музыка"):
            self.assertEqual(
                wants_wave(normalize(text)), (False, False), text)

    def test_next(self):
        for text in ("дальше", "Следующая песня.", "Следующий тряп.",
                     "следующая", "переключи песню", "пропусти",
                     "Следующая песня, пожалуйста.", "дальше, пожалуйста",
                     "поставь следующую песню", "давай другую музыку",
                     "переключи на следующий трек", "пропусти эту песню",
                     "можешь включить следующую песню", "другую"):
            self.assertTrue(wants_next(normalize(text)), text)
        for text in ("следующая станция метро какая", "дальше некуда",
                     "следующий вопрос", "следующий год",
                     "", "пожалуйста", "давай", "включи", "включи музыку",
                     "включи следующую станцию", "переключи радио",
                     "не переключай песню", "ты включил следующую песню",
                     "какая следующая песня"):
            self.assertFalse(wants_next(normalize(text)), text)

    def test_song(self):
        for text, title in (
                ("Включи песню «Группа крови».", "группа крови"),
                ("Можете включить песню «Звезда по имени Солнца»?",
                 "звезда по имени солнца"),
                ("Морти, включи песню, знаешь ли ты?", "знаешь ли ты"),
                ("Мартик, ключи песню, всё идёт по плану.",
                 "все идет по плану"),
                ("Включи трек лесник.", "лесник"),
                ("поставь, пожалуйста, песню улыбнись", "улыбнись"),
                ("Хочу послушать песню белые розы пожалуйста",
                 "белые розы"),
                ("включи мне песню выхода нет", "выхода нет"),
                ("найди композицию тишина", "тишина"),
                ("включи песню", "")):
            self.assertEqual(wants_song(normalize(text)), title, text)

    def test_not_song(self):
        for text in (
                "", "песню", "включи музыку", "включи радио маяк",
                "почему ты не включил песню", "ты включил песню кино",
                "включил песню кино", "не включай песню кино",
                "поставь песню на паузу", "включи следующую песню",
                "включи другую песню", "включи песню погромче",
                "включи песню еще раз", "какая песня играет",
                "включи песню чуть громче", "поставь песню тише, я сплю",
                "включи песню через блютуз", "хочу песню сочинить",
                "включи песни на радио маяк", "поставь песню на стоп",
                "поставь песни лайк", "поставь песню дислайк",
                "включи песню на полную громкость",
                "поставь песню на паузу сейчас",
                "послушай, песня про зайцев, кто поёт",
                "найди песню и скажи кто её поёт",
                "спой песню", "выключи песню", "давай"):
            self.assertIsNone(wants_song(normalize(text)), text)


    def test_mark(self):
        for text, mark in (
                ("Морти, поставь лайк.", LIKE), ("Можете поставь лайк.", LIKE),
                ("Лайк!", LIKE), ("Морти Лай.", LIKE), ("Morty Like.", LIKE),
                ("поставь этой песне лайк", LIKE),
                ("поставь песни лайк", LIKE), ("Молчи, поставь лайк.", LIKE),
                ("Мне нравится.", LIKE), ("Можете мне нравиться?", LIKE),
                ("мне очень нравится эта песня", LIKE),
                ("мне понравилась песня", LIKE),
                ("Морти добав в любимые.", LIKE),
                ("Можете добавлю любимые.", LIKE),
                ("Мортия, добавь вы избранное.", LIKE),
                ("Морти добав вызбранные", LIKE),
                ("сохрани эту песню в любимое", LIKE),
                ("Морти, поставь дизлайк.", DISLIKE),
                ("Морти Дизлай.", DISLIKE), ("Morty dislike.", DISLIKE),
                ("Мне не нравится.", DISLIKE),
                ("Морте, не нравится эта песня.", DISLIKE),
                ("Морти, больше не включай.", DISLIKE),
                ("Мать больше не включая эту песню.", DISLIKE),
                ("никогда не включай этот трек", DISLIKE),
                ("не включай эту песню", DISLIKE),
                ("не ставь больше эту песню", DISLIKE),
                ("Морти, убери лайк.", UNLIKE), ("Морти уберила", UNLIKE),
                ("удали из любимых", UNLIKE), ("побери лайк", UNLIKE),
                ("отменить лайк", UNLIKE), ("удалите лайк", UNLIKE),
                ("отмена лайка", UNLIKE), ("убирай лайк", UNLIKE),
                ("убери лайк с этого трека", UNLIKE),
                ("убери дизлайк", UNDISLIKE), ("сними дизлайк", UNDISLIKE),
                ("отменить дизлайк", UNDISLIKE),
                ("можешь отменить дизлайк", UNDISLIKE),
                ("снимите дизлайк", UNDISLIKE),
                ("отмена дизлайка", UNDISLIKE),
                ("отмени последний дизлайк", UNDISLIKE),
                ("диз лайк", DISLIKE), ("поставь дис лайк", DISLIKE),
                ("поставь песни дислайк", DISLIKE),
                ("поставь ей лайк", LIKE),
                ("поставь лайк текущему треку", LIKE),
                ("поставь лайк этой композиции", LIKE),
                ("добавь этот трек в любимые треки", LIKE),
                ("мне нравится эта музыка", LIKE),
                ("мне она не нравится", DISLIKE),
                ("мне совсем не нравится", DISLIKE),
                ("нет, мне не нравится", DISLIKE),
                ("дизлайк, дальше", DISLIKE),
                ("больше не включай эту музыку", DISLIKE)):
            self.assertEqual(wants_mark(normalize(text))[0], mark, text)

    def test_not_mark(self):
        for text in (
                "", "не ставь лайк", "как поставить лайк", "что такое лайк",
                "тебе нравится эта песня", "маме нравится эта песня",
                "нравится ли тебе песня", "мне нравится группа кино",
                "мне не очень нравится", "я поставил лайк",
                "ты добавил в избранное", "поставь мою любимую песню",
                "моя любимая песня", "любимые", "не включай",
                "не включай радио", "больше не включай музыку",
                "больше не включай радио маяк", "больше не надо",
                "убери", "убери часы", "поставь песню", "добавь громкости",
                "добавь", "сохрани", "включай", "ставь", "дальше",
                "не добавляй в избранное", "больше не включил эту песню",
                "выключи лайк", "включи лайк", "переключи на лайк",
                "сибирская лайка", "лайка", "много лайков",
                "переведи лайк", "ты ставишь лайки", "бери в любимые",
                "ты мне нравишься", "ты мне не нравишься",
                "больше не включайся", "больше не включай экран",
                "не включай песни", "больше не ставь на экран",
                "сейчас не включай песню", "мне нравится музыка",
                "мне нравится, дальше", "поставь лайк и дизлайк",
                "убери лайк и поставь дизлайк"):
            self.assertIsNone(wants_mark(normalize(text))[0], text)

    def test_mark_named(self):
        for text, named in (("поставь лайк", True), ("дизлайк", True),
                            ("добавь в избранное", True),
                            ("мне нравится", False), ("лай", False),
                            ("больше не включай", False)):
            self.assertEqual(wants_mark(text)[1], named, text)


class Player:
    """Клиент micro_player: помнит команды и отдаёт заданный статус."""

    def __init__(self):
        self.sent = []
        self.state = {"state": "idle"}

    def open(self):
        return self

    def ping(self):
        return True

    def play(self, url):
        self.sent.append("play " + url)
        self.state = {"state": "opening", "url": url}

    def stop(self):
        self.sent.append("stop")
        self.state = {"state": "idle"}

    def suspend(self, duration_ms=None, timeout=None):
        self.sent.append("suspend")
        self.state = dict(self.state, state="suspended", suspended=True)
        return True

    def resume(self):
        self.sent.append("resume")
        self.state = dict(self.state, state="playing", suspended=False)
        return True

    def poll(self, now_ms=None):
        return self.state

    def status(self):
        return dict(self.state)


class Catalog:
    stations = [{"name": "Маяк", "url": "http://radio.test/1", "keys": []}]

    def __len__(self):
        return 1


class PlayTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        base = self.folder.name + "/"
        self.player = Player()
        self.radio = RadioModule(
            catalog_loader=lambda *args, **kwargs: Catalog(),
            player_client=self.player, state_path=base + "state",
            unavailable_path=base + "unavailable",
            excluded_path=base + "excluded")
        self.radio.prepare_timeout_ms = 15000
        self.radio.auto_next = True
        self.radio.open()
        self.api = FakeApi(("s", [track(n) for n in range(1, 9)]))
        self.now = 0
        self.connected = True
        self.recents = []
        self.wave = WaveModule(
            self.radio, factory=self.make_wave,
            connected=lambda: self.connected, clock=lambda: self.now)
        self.agent = Agent(names=["Морти"])
        self.agent.attach(radio=self.radio, wave=self.wave)
        self.spoken = []
        self.agent.on(CMD_SPEAK, lambda data: self.spoken.append(
            data["text"]))

    def make_wave(self, previous):
        self.recents.append(list(previous.recent) if previous else [])
        if not self.connected:
            raise YawaveError("", CONFIG)
        return Wave(self.api, previous, clock=lambda: 0)

    def quiet(self, function, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            return function(*args)

    def step(self, count=1):
        for _ in range(count):
            events = self.quiet(self.agent.loop.poll, self.now)
            self.quiet(self.agent.handle, events)

    def say(self, text):
        self.quiet(self.agent.handle, Event(ev.KEYWORD_DETECTED))
        self.quiet(self.agent.handle, Event(ev.ASR_STARTED))
        self.assertEqual(self.agent.state.state, STATE_ASR)
        self.quiet(self.agent.handle, Event(ev.UTTERANCE, text=text))

    def tts_done(self):
        self.quiet(self.agent.handle, Event(ev.TTS_FINISHED))

    def player_says(self, state, **extra):
        self.player.state = dict(self.player.state, state=state, **extra)
        self.step()

    def start(self):
        self.say("включи мою волну")
        self.player_says("playing")
        self.assertEqual(self.agent.state.state, STATE_MEDIA)

    @property
    def last(self):
        return self.player.sent[-1]

    def types(self):
        return [item["event"]["type"] for item in self.wave.wave._feedback]

    def test_tracks_follow_each_other(self):
        self.start()
        self.assertEqual(self.last, "play https://cdn.test/1")
        for number in (2, 3):
            self.player_says("idle", finished=True)
            self.assertEqual(
                self.last, "play https://cdn.test/%d" % number)
            self.assertEqual(self.agent.state.state, STATE_MEDIA)
            self.player_says("opening")
            self.player_says("playing", finished=False)
        self.assertEqual(self.types(), [
            "radioStarted", "trackStarted", "trackFinished",
            "trackStarted", "trackFinished", "trackStarted"])

    def test_skip_by_voice_and_button(self):
        self.start()
        self.now = 30000
        self.say("дальше")
        self.assertEqual(self.last, "play https://cdn.test/2")
        self.assertEqual(self.wave.wave._feedback[-1]["event"]
                         ["totalPlayedSeconds"], 30)
        self.player_says("playing")
        self.quiet(self.agent._radio_next)
        self.step()
        self.assertEqual(self.last, "play https://cdn.test/3")
        self.assertEqual(self.agent.state.state, STATE_MEDIA)

    def test_question_keeps_the_song(self):
        self.start()
        self.quiet(self.agent.handle, Event(ev.KEYWORD_DETECTED))
        self.assertEqual(self.last, "suspend")
        self.step(3)
        self.quiet(self.agent.handle, Event(ev.ASR_STARTED))
        self.quiet(self.agent.handle, Event(ev.UTTERANCE_EMPTY))
        self.assertEqual(self.last, "resume")
        self.step(3)
        self.assertTrue(self.wave.active)
        self.assertEqual(self.types().count("trackStarted"), 1)

    def test_like(self):
        self.start()
        for phrase, call, answer in (
                ("поставь лайк", ("1:7", False, False), "Лайк поставлен"),
                ("мне нравится", ("1:7", False, False), "Лайк поставлен"),
                ("убери лайк", ("1:7", False, True), "Лайк снят")):
            self.say(phrase)
            self.assertEqual(self.api.marks.pop(), call)
            self.assertEqual(self.spoken.pop(), answer)
            self.tts_done()
            self.assertEqual(self.last, "resume")
            self.assertTrue(self.wave.active)
            self.assertEqual(self.agent.state.state, STATE_MEDIA)

    def test_dislike_and_back(self):
        self.start()
        self.say("мне не нравится")
        self.assertEqual(self.api.marks, [("1:7", True, False)])
        self.assertEqual(self.last, "play https://cdn.test/2")
        self.assertEqual(self.spoken, [])
        self.assertEqual(self.types()[-1], "skip")
        self.player_says("playing")
        self.say("убери дизлайк")
        self.assertEqual(self.api.marks[-1], ("1:7", True, True))
        self.assertEqual(self.spoken, ["Дизлайк снят"])
        self.tts_done()
        self.assertEqual(self.last, "resume")
        self.say("убери дизлайк")
        self.assertEqual(self.api.marks[-1], ("2:7", True, True))

    def test_mark_failed(self):
        self.start()
        for kind, answer in (
                (AUTH, "В Яндекс Музыку нужно войти заново"),
                (NETWORK, "Нет связи с Яндекс Музыкой"),
                (SERVICE, "Яндекс Музыка сейчас не отвечает")):
            self.api.mark_error = YawaveError("", kind)
            for phrase in ("лайк", "дизлайк"):
                self.say(phrase)
                self.assertEqual(self.spoken.pop(), answer)
                self.tts_done()
                self.assertEqual(self.last, "resume")
        self.assertEqual(self.wave.track["id"], "1")

    def test_disliked_song_stays_without_connection(self):
        self.start()
        self.api.broken = {"2": YawaveError("", NETWORK)}
        self.say("дизлайк")
        self.assertEqual(self.spoken, [NO_NEXT_TEXT])
        self.tts_done()
        self.assertEqual(self.last, "resume")

    def test_like_while_the_player_restarts(self):
        self.start()
        self.lose_player()
        self.assertEqual(self.wave.intent("поставь лайк").get("text"),
                         LOST_TEXT)

    def test_like_the_found_song(self):
        self.api.songs = {"кино": [song(50, "Кино")]}
        self.say("включи песню кино")
        self.player_says("playing")
        self.say("поставь лайк")
        self.assertEqual(self.api.marks, [("50:7", False, False)])

    def test_like_without_song(self):
        self.say("поставь лайк")
        self.assertEqual(self.spoken, [NO_MARK_TEXT])
        self.tts_done()
        self.assertEqual(self.agent.state.state, STATE_BASE)
        self.quiet(self.radio.start, Catalog.stations[0])
        self.player_says("playing")
        self.say("дизлайк")
        self.assertEqual(self.spoken, [NO_MARK_TEXT] * 2)
        self.tts_done()
        self.assertEqual(self.last, "resume")
        for text in ("мне нравится", "больше не включай", "лай"):
            self.assertIsNone(self.wave.intent(text), text)
        self.assertEqual(self.api.marks, [])

    def test_taste_in_a_dialog_is_for_the_assistant(self):
        self.start()
        self.assertIsNone(self.wave.intent("мне нравится", True))
        self.assertIsNone(self.wave.intent("мне не нравится", True))
        self.assertEqual(self.api.marks, [])
        self.assertIsNotNone(self.quiet(
            self.wave.intent, "поставь лайк", True))

    def test_what_is_playing(self):
        self.start()
        self.say("Что за песня?")
        self.assertEqual(self.spoken, ["Сейчас играет Группа, Песня 1"])
        self.tts_done()
        self.assertEqual(self.last, "resume")

    def test_stop(self):
        for phrase in ("стоп", "выключи мою волну", "Выключи мои вольну",
                       "выключи моя волна"):
            self.api.batches = [("s", [track(1)])]
            self.start()
            self.say(phrase)
            self.assertFalse(self.wave.active)
            self.step(3)
            self.assertEqual(self.last, "stop")
            self.assertEqual(self.agent.state.state, STATE_BASE)

    def test_radio_after_wave(self):
        self.start()
        self.quiet(self.radio.start, Catalog.stations[0])
        self.assertFalse(self.wave.active)
        self.player_says("playing")
        self.assertEqual(self.radio.last_station["name"], "Маяк")

    def test_songs_do_not_become_stations(self):
        self.start()
        self.assertIsNone(self.radio.last_station)
        self.assertIsNone(self.radio.exclude_current())
        self.player_says("error", error="HTTP: код 404", error_kind="http")
        self.assertEqual(self.radio.unavailable["stations"], {})

    def test_broken_track_is_replaced(self):
        self.say("включи мою волну")
        self.player_says("error", error="HTTP: код 403", error_kind="http")
        self.assertEqual(self.last, "play https://cdn.test/2")
        self.assertEqual(self.agent.state.state, STATE_MEDIA)

    def test_old_link_is_renewed_once(self):
        self.start()
        self.player_says("error", error="HTTP: код 410", error_kind="http")
        self.assertEqual(self.player.sent.count("play https://cdn.test/1"),
                         2)
        self.assertNotIn("skip", self.types())
        self.player_says("playing", error=None, error_kind=None)
        self.assertEqual(self.types().count("trackStarted"), 1)
        self.player_says("error", error="HTTP: код 410", error_kind="http")
        self.assertEqual(self.last, "play https://cdn.test/2")

    def test_wake_word_while_loading(self):
        self.say("включи мою волну")
        self.quiet(self.agent.handle, Event(ev.KEYWORD_DETECTED))
        self.assertEqual(self.last, "suspend")
        self.assertTrue(self.wave.active)

    def test_old_news_do_not_touch_the_new_choice(self):
        for text, url in (("дальше", "https://cdn.test/2"),
                          ("включи песню кино", "https://cdn.test/50"),
                          ("включи радио маяк", "http://radio.test/1")):
            self.setUp()
            self.radio.selector = Selector(Catalog.stations)
            self.api.songs = {"кино": [song(50, "Кино")]}
            self.start()
            self.quiet(self.agent.handle, Event(ev.KEYWORD_DETECTED))
            self.quiet(self.agent.handle, Event(ev.ASR_STARTED))
            self.quiet(self.agent.handle, [
                Event(ev.UTTERANCE, text=text),
                Event(ev.RADIO_STOPPED, station="Группа - Песня 1",
                      url="https://cdn.test/1")])
            self.assertTrue(self.last.endswith(" " + url), self.last)
            self.assertEqual(self.radio.station["url"], url)

    def test_late_start_after_stop(self):
        self.start()
        self.quiet(self.agent.handle, Event(ev.KEYWORD_DETECTED))
        self.quiet(self.agent.handle, Event(ev.ASR_STARTED))
        self.quiet(self.agent.handle, [
            Event(ev.UTTERANCE, text="стоп"),
            Event(ev.RADIO_STARTED, url="https://cdn.test/1")])
        self.assertEqual(self.agent.state.state, STATE_BASE)

    def test_late_start_does_not_break_the_conversation(self):
        self.start()
        self.quiet(self.agent.handle, [
            Event(ev.KEYWORD_DETECTED), Event(ev.ASR_STARTED),
            Event(ev.RADIO_STARTED, url="https://cdn.test/1")])
        self.assertEqual(self.agent.state.state, STATE_ASR)
        self.quiet(self.agent.handle, Event(ev.UTTERANCE_EMPTY))
        self.assertEqual(self.last, "resume")

    def lose_player(self):
        self.player.state["service_lost"] = True
        self.step()

    def test_busy_player_is_not_a_restart(self):
        self.start()
        self.lose_player()
        self.player.state = {"state": "playing",
                             "url": "https://cdn.test/1"}
        self.step()
        self.assertEqual(self.player.sent.count("play https://cdn.test/1"),
                         1)
        self.assertTrue(self.wave.active)
        # Песня кончилась, пока плеер доигрывал её хвост.
        self.lose_player()
        self.player.state = {"state": "idle", "finished": True,
                             "url": "https://cdn.test/1"}
        self.step()
        self.assertEqual(self.last, "play https://cdn.test/2")

    def test_player_restarts_while_loading(self):
        self.say("включи мою волну")
        self.lose_player()
        self.player.state = {"state": "idle", "url": None}
        self.step()
        self.assertEqual(self.player.sent, ["play https://cdn.test/1"] * 2)
        self.assertTrue(self.wave.active)

    def test_player_restarts_between_songs(self):
        self.start()
        self.api.broken = {"2": YawaveError("", NETWORK)}
        self.player_says("idle", finished=True)
        self.api.broken = {}
        self.lose_player()
        self.now += 60000
        self.step()
        self.assertEqual(self.last, "play https://cdn.test/1")
        self.player.state = {"state": "idle", "url": None}
        self.step(2)
        self.assertEqual(self.last, "play https://cdn.test/2")

    def test_skip_without_connection_keeps_the_song(self):
        self.start()
        self.api.broken = {"2": YawaveError("", NETWORK)}
        self.quiet(self.agent._radio_next)
        self.step(2)
        self.assertEqual(self.last, "play https://cdn.test/1")
        self.assertEqual(self.spoken, [])
        self.say("дальше")
        self.assertEqual(self.spoken, ["Нет связи с Яндекс Музыкой"])
        self.tts_done()
        self.assertEqual(self.last, "resume")
        self.assertTrue(self.wave.active)

    def test_button_pause_and_play(self):
        self.start()
        self.quiet(self.agent._radio_toggle)
        self.step()
        self.agent.state.state = STATE_BASE
        self.quiet(self.agent._radio_toggle)
        self.step()
        self.assertEqual(self.agent.state.state, STATE_MEDIA)
        self.player_says("idle", finished=True)
        self.assertEqual(self.last, "play https://cdn.test/2")

    def test_song_by_name(self):
        self.api.songs = {"улыбнись": [song(50, "Улыбнись")]}
        self.api.batches = [("t", [track(20)])]
        self.say("Включи песню «Улыбнись».")
        self.assertEqual(self.last, "play https://cdn.test/50")
        self.player_says("playing")
        self.assertEqual(self.agent.state.state, STATE_MEDIA)
        self.player_says("idle", finished=True)
        self.assertEqual(self.last, "play https://cdn.test/20")
        self.assertEqual(self.api.seeds, ["track:50"])

    def test_song_during_the_wave(self):
        self.start()
        self.api.songs = {"кино": [song(50, "Кино")]}
        self.say("включи песню кино")
        self.assertEqual(self.last, "play https://cdn.test/50")
        self.assertEqual(self.types()[-1], "skip")
        self.player_says("playing")
        self.say("дальше")
        self.assertEqual(self.last, "play https://cdn.test/2")

    def test_song_is_not_found(self):
        self.start()
        for phrase, answer in (
                ("включи песню которой нет", "Песня не найдена"),
                ("включи песню", "Скажите название песни")):
            self.say(phrase)
            self.assertEqual(self.spoken.pop(), answer)
            self.tts_done()
            self.assertEqual(self.last, "resume")
            self.assertTrue(self.wave.active)
            self.player_says("playing")

    def test_song_without_account(self):
        self.connected = False
        self.say("включи песню кино")
        self.assertEqual(self.spoken, ["Яндекс Музыка не подключена"])

    def test_gives_up_after_three_broken_tracks(self):
        self.say("включи мою волну")
        for number in range(3):
            self.player_says("error", error="сбой %d" % number,
                             error_kind="http")
        self.step(2)
        self.assertFalse(self.wave.active)
        self.assertEqual(self.spoken, ["Яндекс Музыка сейчас не отвечает"])
        self.tts_done()
        self.assertEqual(self.agent.state.state, STATE_BASE)

    def test_waits_for_connection(self):
        self.start()
        self.api.broken = {"2": YawaveError("", NETWORK)}
        self.player_says("idle", finished=True)
        self.assertEqual(self.agent.state.state, STATE_MEDIA)
        self.now += 1000
        self.step()
        self.assertEqual(self.last, "play https://cdn.test/1")
        self.api.broken = {}
        self.now += 1000
        self.step()
        self.assertEqual(self.last, "play https://cdn.test/2")

    def test_no_connection_at_all(self):
        self.start()
        self.api.broken = {"2": YawaveError("", NETWORK)}
        self.player_says("idle", finished=True)
        for _ in range(4):
            self.now += 10000
            self.step()
        self.step()
        self.assertEqual(self.spoken, ["Нет связи с Яндекс Музыкой"])
        self.assertEqual(self.agent.state.state, STATE_SPEAK)

    def test_does_not_play_over_a_conversation(self):
        self.start()
        self.api.broken = {"2": YawaveError("", NETWORK)}
        self.player_says("idle", finished=True)
        self.api.broken = {}
        self.quiet(self.agent.handle, Event(ev.KEYWORD_DETECTED))
        self.now += 60000
        self.step(3)
        self.assertNotIn("play https://cdn.test/2", self.player.sent)
        self.quiet(self.agent.handle, Event(ev.ASR_STARTED))
        self.quiet(self.agent.handle, Event(ev.UTTERANCE_EMPTY))
        self.step()
        self.assertEqual(self.last, "play https://cdn.test/2")

    def test_not_connected(self):
        self.connected = False
        self.say("включи мою волну")
        self.assertEqual(self.spoken, ["Яндекс Музыка не подключена"])
        self.assertEqual(self.player.sent, [])

    def test_failure_returns_the_radio(self):
        self.quiet(self.radio.start, Catalog.stations[0])
        self.player_says("playing")
        self.api.batches = [YawaveError("", AUTH)]
        self.say("включи мою волну")
        self.assertEqual(self.spoken, ["В Яндекс Музыку нужно войти заново"])
        self.tts_done()
        self.assertEqual(self.last, "resume")
        self.assertEqual(self.agent.state.state, STATE_MEDIA)

    def test_second_start_does_not_repeat(self):
        self.start()
        self.api.batches = [("t", [track(20)])]
        self.say("моя волна")
        self.assertEqual(self.recents, [[], ["1:7"]])
        self.assertEqual(self.last, "play https://cdn.test/20")

    def test_strange_answer_does_not_break_the_agent(self):
        self.start()
        self.api.broken = {"2": KeyError("host")}
        self.player_says("idle", finished=True)
        self.step(2)
        self.assertEqual(self.spoken, ["Яндекс Музыка сейчас не отвечает"])

    def test_plain_wave_without_account_is_radio(self):
        self.connected = False
        self.assertIsNone(self.wave.intent("включи волну"))
        self.assertIsNone(self.wave.intent("дальше"))


if __name__ == "__main__":
    unittest.main()
