"""Очередь «Моей волны».

Яндекс отдаёт волну порциями по несколько треков. Когда порция
кончилась, вместе с запросом следующей уходит история: что дослушали, а
что переключили. По ней Яндекс подбирает дальше.
"""

import time

from micro_yawave.api import SEED
from micro_yawave.errors import RIGHTS, SERVICE, YawaveError

RECENT = 30         # столько сыгранных треков просим не повторять
TRIES = 3           # на столько треков подряд просим ссылку
MAX_FEEDBACK = 60
SOURCE = "radio-mobile-user-onyourwave-default"


def iso_time(now):
    """Время события в UTC: `2026-01-01T12:00:00.000Z`."""
    parts = time.gmtime(int(now))
    return "{:04d}-{:02d}-{:02d}T{:02d}:{:02d}:{:02d}.000Z".format(
        parts[0], parts[1], parts[2], parts[3], parts[4], parts[5])


def _begins_with(title, letter):
    """Начинается ли название с предлога: «В последний раз»."""
    return (title[1:2] == " "
            and ord(title[0]) in (ord(letter), ord(letter) - 0x20))


class Wave:
    """Одна волна: сессия Яндекса, остаток порции и история.

    `previous` - прошлая волна: новая не повторяет её треки и продолжает
    ту же сессию, чтобы история не пропала.
    """

    def __init__(self, api, previous=None, clock=None):
        self.api = api
        self.seed = SEED
        self.recent = []
        self._clock = clock or time.time
        self._session = None
        self._queue = []
        self._feedback = []
        self._quiet = False
        if previous is not None:
            self.recent = list(previous.recent)
            if previous.seed == SEED:
                self._session = previous._session
                self._feedback = list(previous._feedback)
                self._quiet = previous._quiet

    def _event(self, kind, track=None, seconds=None):
        event = {"type": kind, "timestamp": iso_time(self._clock())}
        item = {"event": event}
        if track is not None:
            if track.get("found"):
                return      # эту песню выбрала не волна
            event["trackId"] = track["key"]
            if track.get("batch"):
                item["batchId"] = track["batch"]
        else:
            event["from"] = SOURCE
        if seconds is not None:
            event["totalPlayedSeconds"] = int(seconds)
        self._feedback = (self._feedback + [item])[-MAX_FEEDBACK:]

    def started(self, track):
        self._event("trackStarted", track)

    def finished(self, track):
        self._event("trackFinished", track, track.get("seconds") or 0)

    def skipped(self, track, seconds):
        limit = track.get("seconds") or seconds
        self._event("skip", track, min(max(0, seconds), limit))

    def _continue(self):
        """Следующая порция текущей сессии вместе с историей."""
        feedback = [] if self._quiet else self._feedback
        # Историю могут не принять, но музыка важнее рекомендаций.
        for history in ([feedback, []] if feedback else [[]]):
            try:
                answer = self.api.tracks(
                    self._session, self.recent, history)
            except YawaveError as exc:
                if exc.kind != SERVICE:
                    raise
                self._quiet = True
                continue
            self._feedback = []
            return answer
        return None, []     # сессия негодная, нужна новая

    def _refill(self):
        tracks = []
        if self._session:
            self._session, tracks = self._continue()
        if not tracks:
            self._feedback = []
            self._quiet = False
            self._session, tracks = self.api.tracks(
                None, self.recent, (), self.seed)
            self._event("radioStarted")
        fresh = [track for track in tracks
                 if track["key"] not in self.recent]
        # Повтор лучше тишины.
        self._queue = fresh or tracks
        if not self._queue:
            raise YawaveError("волна пуста", SERVICE)

    def _first_playable(self, tracks):
        """Первый трек, на который дают ссылку; остальные отбросить."""
        error = None
        for _ in range(TRIES):
            if not tracks:
                break
            try:
                url = self.api.link(tracks[0]["id"])
            except YawaveError as exc:
                if exc.kind not in (RIGHTS, SERVICE):
                    raise       # трек останется первым в очереди
                error = exc
                url = None
            track = dict(tracks.pop(0))
            self.recent = (self.recent + [track["key"]])[-RECENT:]
            if url:
                track["url"] = url
                return track
        raise error or YawaveError("нет треков", SERVICE)

    def next(self):
        """Следующий трек с готовой ссылкой `url`."""
        fresh = not self._queue
        if fresh:
            self._refill()
        try:
            return self._first_playable(self._queue)
        except YawaveError as exc:
            if self._queue or fresh or exc.kind not in (RIGHTS, SERVICE):
                raise
        # Недоступным оказался лишь остаток порции, а не вся волна.
        self._refill()
        return self._first_playable(self._queue)

    def forget(self):
        """Не продолжать прошлую сессию: дальше будет похожее на песню."""
        self._session = None
        self._feedback = []

    def again(self, track):
        """Тот же трек с новой ссылкой: старая могла устареть."""
        track = dict(track)
        track["url"] = self.api.link(track["id"])
        return track

    def find(self, text):
        """Песня по названию или `None`, если ничего не нашлось.

        Начатая волна продолжится после неё, а новая начнётся с похожего.
        """
        head, _, rest = text.partition(" ")
        tracks = self.api.search(text)
        if len(head) == 1 and rest and not (
                tracks and _begins_with(tracks[0]["title"], head)):
            # «Включи песню в группа крови»: лишний предлог добавил TinyASR.
            tracks = self.api.search(rest) or tracks
        if not tracks:
            return None
        track = self._first_playable(tracks)
        track["found"] = True
        if not self._session and not self._queue:
            self.seed = "track:" + track["id"]
        return track
