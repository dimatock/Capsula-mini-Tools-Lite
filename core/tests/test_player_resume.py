"""Плеер: песня продолжается с места паузы и обрыва, а не сначала."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))

from micro_player.config import PlayerConfig
from micro_player.errors import NetworkError, PlayerError
from micro_player.player import PIPE_BYTES, Player
from micro_player.resolver import BufferedSource, MediaOpener
from micro_player.service import PlayerService
from micro_player.source import http as http_source
from micro_player.source.http import HttpSource

DATA = bytes(range(256)) * 40


class Response:
    """Ответ сервера; `fail_after` - на каком байте рвётся связь."""

    waiting = False

    def __init__(self, status=200, start=0, length=True, fail_after=None,
                 headers=None):
        self.status = status
        self.data = DATA[start:]
        self.fail_after = fail_after
        self.headers = dict(headers or {})
        if length:
            self.headers["content-length"] = str(len(self.data))
        self.sent = 0

    def header(self, name, default=None):
        return self.headers.get(name, default)

    def content_type(self):
        return "audio/mpeg"

    def finite(self):
        return "content-length" in self.headers

    def set_timeout(self, seconds):
        pass

    def set_nonblocking(self, flag=True):
        pass

    def read(self, size):
        if self.fail_after is not None and self.sent >= self.fail_after:
            raise NetworkError("HTTP: короткий ответ")
        part = self.data[self.sent:self.sent + size]
        self.sent += len(part)
        return part

    def close(self):
        pass


class SourceTest(unittest.TestCase):
    def setUp(self):
        self.asked = []
        self.now = 0
        self.answers = []
        test = self

        class Connect:
            def __init__(self, url, headers=None, timeout=None):
                test.asked.append(headers.get("Range"))

            def step(self):
                return test.answers.pop(0)

            def close(self):
                pass

        old = http_source.HttpConnect
        http_source.HttpConnect = Connect
        self.addCleanup(setattr, http_source, "HttpConnect", old)

    def source(self, response, **options):
        return HttpSource("http://a.test/1", PlayerConfig(),
                          response=response, clock=lambda: self.now,
                          **options)

    def read_all(self, source):
        data = b""
        for _ in range(200):
            part = source.read(1000)
            data += part
            self.now += 500
            if not part and not source.reconnecting:
                return data
        self.fail("источник не закончился")

    def test_file_continues_after_a_break(self):
        self.answers = [Response(206, start=3000, fail_after=2000),
                        Response(206, start=5000)]
        source = self.source(Response(fail_after=3000))
        self.assertEqual(self.read_all(source), DATA)
        self.assertEqual(self.asked, ["bytes=3000-", "bytes=5000-"])

    def test_expired_link_is_reported_at_once(self):
        self.answers = [Response(403)]
        source = self.source(Response(fail_after=3000))
        with self.assertRaises(PlayerError) as caught:
            self.read_all(source)
        self.assertEqual(caught.exception.kind, "http")
        self.assertEqual(len(self.asked), 1)

    def test_server_without_range(self):
        self.answers = [Response(200)]
        source = self.source(Response(fail_after=3000))
        self.assertEqual(self.read_all(source), DATA[:3000] + DATA)
        self.assertEqual(source.position(), len(DATA))

    def test_live_stream_has_no_position(self):
        for response in (
                Response(length=False),
                Response(headers={"icy-metaint": "16000"})):
            source = self.source(response)
            source.read(1000)
            self.assertIsNone(source.position())

    def test_playlist_entry_has_no_position(self):
        source = self.source(Response())
        self.assertIsNone(
            BufferedSource(source, b"", seekable=False).position())

    def test_position_does_not_count_the_unread_prefix(self):
        source = self.source(Response(206, start=100), offset=100)
        prefix = source.read(1000)
        wrapped = BufferedSource(source, prefix)
        self.assertEqual(wrapped.position(), 100)
        wrapped.read(300)
        self.assertEqual(wrapped.position(), 400)


class Decoder:
    format = "mp3"

    def rate(self):
        return 1000

    def channels(self):
        return 1


class PositionTest(unittest.TestCase):
    def player(self, fmt="mp3", read=9000):
        player = Player(PlayerConfig(latency_msec=0))
        player._format = fmt
        player._rate, player._channels = 1000, 1
        player._source = type("S", (), {"position": lambda self: read})()
        # Обложка в начале и переменный битрейт: байты не идут ровно.
        player._marks = [(0, 1000), (4000, 3000), (80000, 5000),
                         (120000, 7000)]
        return player

    def test_counts_only_what_was_heard(self):
        player = self.player()
        self.assertEqual(player.position(), 1000)
        player._played_bytes = PIPE_BYTES + 3999
        self.assertEqual(player.position(), 1000)
        player._played_bytes = PIPE_BYTES + 90000
        self.assertEqual(player.position(), 5000)

    def test_old_marks_are_dropped(self):
        player = self.player()
        player._played_bytes = PIPE_BYTES + 90000
        player._mark()
        self.assertEqual(player._marks[0], (80000, 5000))
        self.assertEqual(player._marks[-1], (PIPE_BYTES + 90000, 9000))
        self.assertEqual(player.position(), 5000)

    def test_only_mp3_files(self):
        self.assertIsNone(self.player(fmt="flac").position())
        self.assertIsNone(self.player(read=None).position())


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.opened = []
        test = self

        class Opener:
            def __init__(self, url, config, offset=0):
                test.opened.append((url, offset))
                self.result = None
                test.opener = self

            def step(self, now):
                return self.result

            def close(self):
                pass

        class FakePlayer:
            place = 5000
            state = {"state": "playing", "format": "mp3"}

            def open(self, *args, **kwargs):
                pass

            def pump(self, now):
                pass

            def stop(self):
                pass

            def position(self):
                return self.place

            def suspend(self, close_source=True):
                return True

            def resume(self):
                return True

            def status(self):
                return dict(self.state)

        self.player = FakePlayer()
        self.service = PlayerService(
            opener_factory=Opener, sink_factory=lambda config: None,
            player_factory=lambda config, sink: self.player)

    def play(self):
        self.service.play("http://a.test/1")
        self.opener.result = (None, None)
        self.service.pump(0)

    def test_song_continues(self):
        self.play()
        self.assertTrue(self.service.suspend())
        self.assertTrue(self.service.resume())
        self.assertEqual(self.opened[-1], ("http://a.test/1", 5000))

    def test_pause_while_opening(self):
        self.play()
        self.service.suspend()
        self.service.resume()
        self.assertTrue(self.service.suspend())
        self.service.pump(0)
        self.assertEqual(self.service.status()["state"], "suspended")
        self.service.resume()
        self.assertEqual(self.opened[-1], ("http://a.test/1", 5000))

    def test_new_song_starts_from_the_beginning(self):
        self.play()
        self.service.suspend()
        self.service.play("http://a.test/2")
        self.assertEqual(self.opened[-1], ("http://a.test/2", 0))

    def test_finished_song_is_not_paused(self):
        self.play()
        self.player.state = {"state": "idle", "finished": True}
        self.assertFalse(self.service.suspend())

    def test_radio_does_not_inherit_the_song_profile(self):
        self.play()
        first = self.service.config
        first.apply_profile("file")
        self.service.play("http://a.test/2")
        self.assertIsNot(self.service.config, first)
        self.assertEqual(self.service.config.as_dict(),
                         self.service.base_config.as_dict())

    def test_live_stream_keeps_the_connection(self):
        self.play()
        self.player.place = None
        self.service.suspend()
        self.assertEqual(self.service.mode, "keep")
        self.service.resume()
        self.assertEqual(len(self.opened), 1)

    def test_prepared_stream_is_not_paused(self):
        self.service.prepare("http://a.test/1")
        self.assertFalse(self.service.suspend())


class OpenerTest(unittest.TestCase):
    def test_offset_goes_to_the_server(self):
        opener = MediaOpener("http://a.test/1", offset=700)
        opener._begin_candidate(opener._candidates[0], 0)
        self.assertEqual(
            opener._current["connect"].headers["Range"], "bytes=700-")
        opener.close()


if __name__ == "__main__":
    unittest.main()
