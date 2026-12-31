"""Яндекс Музыка для агента: «моя волна» и «включи песню …».

Очередь треков ведёт `micro_yawave`, звук идёт через `RadioModule`: трек
для него - станция с пометкой `track`, которая когда-нибудь кончается.
Волна активна, пока в радио стоит её трек. Поэтому «стоп», кнопка или
другая станция выключают её сами, без отдельных вызовов.
"""

import time

from micro_agent.core.events import (
    Event, RADIO_FAILED, RADIO_INFO, RADIO_PREPARING, RADIO_STARTED,
    RADIO_STOPPED)
from micro_agent.intent import FILLERS, has_start, is_question
from micro_radio.text import speech_text
from micro_yawave.errors import (
    AUTH, CONFIG, NETWORK, REGION, RIGHTS, YawaveError)

# Событие без перехода: между треками колонка остаётся в режиме музыки.
WAVE_NEXT = "wave_next"
MAX_FAILURES = 3
RETRY_MS = (2000, 5000, 10000)
SILENT_TEXT = "Яндекс Музыка сейчас не отвечает"
NO_TITLE_TEXT = "Скажите название песни"
NOT_FOUND_TEXT = "Песня не найдена"
ERROR_TEXTS = {
    CONFIG: "Яндекс Музыка не подключена",
    AUTH: "В Яндекс Музыку нужно войти заново",
    RIGHTS: "Яндекс Музыка не отдаёт треки, проверьте подписку Плюс",
    REGION: "Яндекс Музыка не работает в этой стране",
    NETWORK: "Нет связи с Яндекс Музыкой",
}
LIKE = "like"
DISLIKE = "dislike"
UNLIKE = "unlike"
UNDISLIKE = "undislike"
MARK_TEXTS = {
    LIKE: "Лайк поставлен",
    UNLIKE: "Лайк снят",
    UNDISLIKE: "Дизлайк снят",
}
NO_MARK_TEXT = "Лайки работают только для песен из Яндекс Музыки"
NO_NEXT_TEXT = "Дизлайк поставлен, но следующая песня не загрузилась"
LOST_TEXT = "Плеер сейчас не отвечает"

PLAY_STEMS = ("включ", "постав", "запусти", "давай", "хочу",
              "послуша", "оставь", "играй")
PAST_ENDINGS = ("л", "ла", "ли")
HELPERS = FILLERS + (
    "в", "мою", "моя", "мой", "мои", "моей", "свою", "музыку", "музыка",
    "музыке", "музыки", "из", "яндекс", "яндекса")
MY_WORDS = ("мою", "моя", "мой", "мои", "моей")
# Так TinyASR пишет «волну» в коротких командах.
WAVE_STEMS = ("волн", "вольн", "вальн", "валн", "валун", "вовн", "вонн")
# А это обычные слова: годятся только вместе с «включи мою».
WAVE_MISHEARD = ("ванну", "вагнул", "больну", "вокруг")
SONG_STEMS = ("включ", "постав", "запусти", "сыграй", "найди", "хочу",
              "послушать", "послушаем", "давай",
              "ключи")      # так TinyASR иногда пишет «включи»
SONG_WORDS = ("песню", "песни", "песня", "песенку", "трек", "композицию")
# С этого TinyASR начинает вместо имени: «Можете включить песню».
SONG_LEADS = FILLERS + ("можете", "может")
NAME_STEMS = ("морт", "март")
# После «поставь песню» это команда, а не название.
NOT_TITLES = (
    "на паузу", "на повтор", "сначала", "заново", "снова", "еще раз",
    "громче", "погромче", "тише", "потише", "дальше", "другую",
    "следующую", "любую", "какую нибудь", "лайк",
)
# «Включи песню чуть громче», «найди песню и скажи, кто поёт».
NOT_TITLE_STEMS = (
    "громк", "громч", "погромч", "тише", "потише", "блют", "радио", "скажи",
    "расскажи", "которую", "сочинить", "написать", "придумать",
)
# Что TinyASR слышит вместо «песня» и «трек» после «следующий».
NEXT_STEMS = ("песн", "тр", "тык", "тейк", "музык", "композ", "мелод")
SKIP_STEMS = ("переключ", "пропуст")
NEXT_HELPERS = FILLERS + (
    "пожалуйста", "эту", "этот", "на", "давай", "можешь", "можете")
LIKE_WORDS = ("лайк", "лаик", "like")
DISLIKE_STEMS = ("дизла", "дисла", "дезла", "dislike")
# Обрывки слова «лайк» в записи TinyASR: годятся, только если играет песня.
LIKE_MISHEARD = ("лай", "лайф")
UNLIKE_MISHEARD = "уберила"
FAVORITE_STEMS = ("любим", "избран", "вызбран")
TASTE_STEMS = ("нравит", "нравят", "понрави")
SET_STEMS = ("постав", "ставь")
ADD_STEMS = ("добав", "сохрани")
BAN_WORDS = ("включай", "включая", "включает", "включать", "включайте",
             "ставь", "ставить")
REMOVE_WORDS = (
    "убери", "уберите", "убрать", "убирай", "побери", "забери", "сними",
    "снимите", "снять", "удали", "удалите", "удалить", "отмени",
    "отмените", "отменить", "отмена")
THIS_WORDS = ("эту", "эта", "этой", "этот", "этому", "этого", "это")
MARK_HELPERS = THIS_WORDS + (
    "а", "ну", "и", "же", "ты", "мне", "нам", "у", "на", "еще", "раз",
    "теперь", "сейчас", "давай", "можешь", "можете", "может", "слушай",
    "ладно", "пожалуйста", "да", "нет", "песню", "песня", "песне", "песни",
    "трек", "трека", "треку", "треки", "композицию", "композиция",
    "композиции", "музыку", "музыка", "музыке", "музыки", "ее", "его",
    "ей", "ему", "она", "он", "в", "вы", "из", "с", "мой", "мои", "моих",
    "мое", "больше", "никогда", "очень", "совсем", "вообще", "последний")
# Имя колонки TinyASR коверкает, но начало остаётся: «Молчи, поставь лайк».
NAME_LETTERS = ("м", "m")
INFO_PHRASES = (
    "что играет", "что сейчас играет", "что это играет", "кто играет",
    "кто поет", "кто это поет", "кто это", "что за песня", "что за песню",
    "что за песни", "что за трек", "что за музыка", "что это за песня",
    "что это за трек", "какая песня", "какая песня играет",
    "какая песня сейчас играет", "какой трек", "какой трек играет",
    "какой трек сейчас играет", "какой трек играет сейчас",
    "какая песня играет сейчас", "что за трек играет",
    "что за песня играет", "что за музыка играет",
    "что за песня сейчас играет", "что сейчас за песня",
    "назови трек", "назови песню",
)


def _starts(word, stems):
    for stem in stems:
        if word.startswith(stem):
            return True
    return False


def _is_past(word):
    """«Включил мою волну» - рассказ, а не просьба."""
    for ending in PAST_ENDINGS:
        if word.endswith(ending):
            return True
    return False


def wants_wave(text):
    """«Включи мою волну» со всеми ослышками TinyASR.

    Возвращает `(просят волну, названа ли она точно)`. Без «мою» или
    «Яндекс» фраза «включи волну» может значить и радиостанцию.
    """
    words = text.split()
    if not words or is_question(text):
        return False, False
    play = mine = wave = misheard = False
    for word in words:
        if _starts(word, PLAY_STEMS):
            if _is_past(word):
                return False, False
            play = True
        elif _starts(word, WAVE_STEMS):
            wave = True
        elif word in WAVE_MISHEARD:
            misheard = True
        elif word not in HELPERS:
            return False, False
        if word in MY_WORDS:
            mine = True
    if "яндекс" in words and has_start(text, ("музык",)):
        return True, True
    if wave and mine:
        return True, True
    if misheard and mine and play:
        return True, True
    return wave and play, False


def wants_song(text):
    """Название из «включи песню группа крови» или `None`.

    Пустая строка - попросили песню, но не сказали какую. Глагол должен
    стоять первым: «почему ты не включил песню» - не просьба.
    """
    words = text.split()
    while words and (words[0] in SONG_LEADS
                     or _starts(words[0], NAME_STEMS)):
        words.pop(0)
    if not words or not _starts(words[0], SONG_STEMS):
        return None
    while words and (words[0] in FILLERS or _starts(words[0], SONG_STEMS)):
        if _is_past(words.pop(0)):
            return None
    if not words or words.pop(0) not in SONG_WORDS:
        return None
    words = [word for word in words if word != "пожалуйста"]
    title = " ".join(words)
    if (title in NOT_TITLES or title.endswith("на паузу")
            or title.startswith("на паузу") or title == "на стоп"):
        return None
    for word in words:
        if _starts(word, NOT_TITLE_STEMS):
            return None
    if len(words) == 1 and _starts(title, DISLIKE_STEMS):
        return None
    return title


def wants_next(text):
    """«Следующая песня», «поставь другой трек», «пропусти», «дальше».

    Слово после «следующая» TinyASR часто коверкает.
    """
    skip = False
    rest = []
    for word in text.split():
        if _starts(word, SKIP_STEMS + ("включ", "постав")):
            if _is_past(word):
                return False
            skip = skip or _starts(word, SKIP_STEMS)
        elif word not in NEXT_HELPERS:
            rest.append(word)
    if not rest:
        return skip
    if len(rest) > 2:
        return False
    if len(rest) == 1:
        return (rest[0] in ("дальше", "другую")
                or rest[0].startswith("следующ")
                or (skip and _starts(rest[0], ("песн", "трек"))))
    return ((rest[0].startswith("следующ") or rest[0].startswith("друг"))
            and _starts(rest[1], NEXT_STEMS))


def wants_mark(text):
    """Отметка из «поставь лайк», «мне не нравится», «убери лайк».

    Возвращает `(отметка, названа ли она прямо)`. «Мне нравится» и
    «больше не включай» без играющей песни значат что-то другое.
    """
    nothing = None, False
    if is_question(text):
        return nothing
    for part in ("диз", "дис"):
        text = text.replace(part + " лайк", "дизлайк")
    words = text.split()
    while words and (words[0] in SONG_LEADS
                     or _starts(words[0], NAME_STEMS)):
        words.pop(0)
    like = dislike = favorite = taste = False
    put = add = ban = remove = False
    strange = misheard = forward = False
    for index, word in enumerate(words):
        if (_starts(word, SET_STEMS + ADD_STEMS) or word in BAN_WORDS):
            if _is_past(word):
                return nothing
            put = put or _starts(word, SET_STEMS)
            add = add or _starts(word, ADD_STEMS)
            ban = ban or word in BAN_WORDS
        elif _starts(word, DISLIKE_STEMS):
            dislike = True
        elif word in LIKE_WORDS or (word == "лайка" and remove):
            like = True
        elif word in LIKE_MISHEARD:
            like = misheard = True
        elif word == UNLIKE_MISHEARD:
            like = remove = misheard = True
        elif _starts(word, FAVORITE_STEMS):
            favorite = True
        elif _starts(word, TASTE_STEMS):
            taste = True
        elif word in REMOVE_WORDS:
            remove = True
        elif word == "дальше" or word.startswith("следующ"):
            forward = True
        elif not (word == "не" or word in MARK_HELPERS
                  or word.startswith("текущ")):
            if index or not _starts(word, NAME_LETTERS):
                return nothing
            strange = True
    named = like or dislike or favorite
    this = False
    for word in words:
        this = this or word in THIS_WORDS
    if has_start(text, ("музык",)) and not this:
        return nothing          # «мне нравится музыка» - не про эту песню
    result = None
    if taste:
        # Чужое первое слово меняет смысл: «маме нравится эта песня».
        if named or strange or put or add or ban or remove:
            return nothing
        if "не" not in words:
            result = LIKE
        elif _dislikes(words):
            result = DISLIKE
        named = False
    elif "не" in words:
        if (ban and not named and not remove and not add
                and "песни" not in words
                and (this or "больше" in words or "никогда" in words)):
            result = DISLIKE
    elif (ban and not put) or (like and dislike):
        return nothing
    elif dislike:
        result = UNDISLIKE if remove else DISLIKE
    elif like or (favorite and (add or remove) and not put):
        result = UNLIKE if remove else LIKE
        named = not misheard
    if result is None or (forward and result != DISLIKE):
        return nothing
    return result, named


def _dislikes(words):
    """Стоит ли «не» прямо перед «нравится»; «не очень» - не дизлайк."""
    after = words[words.index("не") + 1:]
    return bool(after) and _starts(after[0], TASTE_STEMS)


def _ticks():
    ticks = getattr(time, "ticks_ms", None)
    if ticks is not None:
        return int(ticks())
    return int(time.monotonic() * 1000)


def _load_wave(previous):
    from micro_yawave.api import Api
    from micro_yawave.login import read_token
    from micro_yawave.wave import Wave
    return Wave(Api(read_token()), previous)


def _connected():
    from micro_yawave.login import read_token
    try:
        read_token()
    except YawaveError:
        return False
    return True


class WaveModule:
    """Связка очереди волны с радио-модулем агента.

    `ready()` говорит, можно ли включать звук: пока колонка слушает или
    отвечает, следующий трек ждёт.
    """

    def __init__(self, radio, factory=_load_wave, connected=_connected,
                 ready=None, clock=_ticks):
        self.radio = radio
        self.factory = factory
        self.connected = connected
        self.ready = ready or (lambda: True)
        self.clock = clock
        self.wave = None
        self.track = None
        self._since = None      # когда трек зазвучал
        self._failures = 0      # треки подряд, которые не заиграли
        self._retries = 0       # подряд неудачных запросов к Яндексу
        self._renewed = False   # ссылку на этот трек уже просили заново
        self._next_at = None    # отложенный переход к следующему треку
        self._later = []
        self._disliked = None   # последний дизлайк: его могли расслышать зря

    @property
    def active(self):
        return (self.track is not None
                and self.radio.station is self.track)

    # --- фразы и кнопки ----------------------------------------------

    def intent(self, text, talking=False):
        """Событие для фразы про волну или `None`.

        `talking` - идёт диалог: «мне нравится» там говорят помощнику.
        """
        asked, exact = wants_wave(text)
        if asked and (exact or self.active or self.connected()):
            return self.play()
        mark, named = wants_mark(text)
        if mark is not None and self.active:
            if not (talking and has_start(text, TASTE_STEMS)):
                return self.mark(mark)
        elif named:
            lost = self.track is not None and self.radio.lost
            return Event(RADIO_INFO, playing=False,
                         text=LOST_TEXT if lost else NO_MARK_TEXT)
        if not self.active:
            return None
        if wants_next(text):
            return self.skip()
        if text in INFO_PHRASES:
            return self._info()
        return None

    def play(self):
        """Начать новую волну; прежняя музыка смолкает только при успехе."""
        if self.active:
            self._leave(True)
        try:
            # История ушла вместе с первым запросом: к старой волне не
            # возвращаемся, даже если дальше что-то не получилось.
            self.wave = self.factory(self.wave)
            track = self.wave.next()
        except Exception as exc:
            return self._explain(exc)
        self._failures = self._retries = 0
        return self._start(track)

    def song(self, text):
        """Событие для «включи песню …» или `None`.

        После песни играет дальше начатая волна, а если её не было -
        похожая музыка.
        """
        title = wants_song(text)
        if title is None:
            return None
        if not title:
            return Event(RADIO_INFO, playing=False, text=NO_TITLE_TEXT)
        print("WAVE search", title)
        try:
            wave = self.wave if self.active else self.factory(self.wave)
            if wave is not self.wave:
                wave.forget()
            track = wave.find(title)
        except Exception as exc:
            return self._explain(exc)
        if track is None:
            return Event(RADIO_INFO, playing=False, text=NOT_FOUND_TEXT)
        if self.active:
            self._leave(True)
        self.wave = wave
        self._failures = self._retries = 0
        return self._start(track)

    def skip(self):
        """«Дальше»: Яндекс узнает, что трек не подошёл.

        Без связи остаётся прежняя песня, а не тишина.
        """
        self._leave(True)
        self._retries = self._failures = 0
        try:
            track = self.wave.next()
        except Exception as exc:
            if getattr(exc, "kind", None) == NETWORK:
                return self._explain(exc)
            return self._stop(exc)
        return self._start(track)

    def mark(self, mark):
        """Лайк или дизлайк играющей песне; после дизлайка - следующая.

        «Убери дизлайк» относится к песне, которую он выключил.
        """
        dislike = mark in (DISLIKE, UNDISLIKE)
        remove = mark in (UNLIKE, UNDISLIKE)
        key = self.track["key"]
        if mark == UNDISLIKE and self._disliked:
            key = self._disliked
        try:
            self.wave.api.mark(key, dislike, remove)
        except Exception as exc:
            return self._explain(exc)
        print("WAVE mark", mark, key)
        if dislike:
            self._disliked = None if remove else key
        if mark == DISLIKE:
            event = self.skip()
            if event.kind == RADIO_INFO:
                event = Event(RADIO_INFO, playing=True, text=NO_NEXT_TEXT)
            return event
        return Event(RADIO_INFO, playing=True, text=MARK_TEXTS[mark])

    def _info(self):
        text = speech_text(self.track["title"], keep_dash=True)
        artist = speech_text(self.track["artist"], keep_dash=True)
        if artist:
            text = "{}, {}".format(artist, text)
        print("WAVE track", self.track["name"])
        return Event(RADIO_INFO, text="Сейчас играет " + text,
                     station=self.track["name"], playing=True, cache=False)

    # --- ход волны ---------------------------------------------------

    def _start(self, track, renewed=False):
        self._renewed = renewed
        name = track["title"]
        if track["artist"]:
            name = track["artist"] + " - " + name
        station = dict(track)
        station["name"] = name
        station["track"] = True
        self._next_at = None
        self._since = None
        try:
            self.radio.start(station, mark=False)
        except Exception as exc:
            return self._stop(exc)
        self.track = station
        print("WAVE play", name)
        return Event(RADIO_PREPARING, station=station, reason="wave")

    def _leave(self, skipped):
        """Записать в историю, чем закончился текущий трек."""
        since, self._since = self._since, None
        if since is None:
            return
        if skipped:
            self.wave.skipped(self.track, (self.clock() - since) // 1000)
        else:
            self.wave.finished(self.track)

    def _explain(self, exc):
        kind = getattr(exc, "kind", None)
        print("WAVE failed", kind or type(exc).__name__, str(exc))
        return Event(RADIO_INFO, playing=False,
                     text=ERROR_TEXTS.get(kind, SILENT_TEXT))

    def _stop(self, exc):
        """Волна не может продолжаться: выключить и сказать почему."""
        self._later.append(self._explain(exc))
        self.track = None
        self._next_at = None
        try:
            self.radio.stop()
        except Exception as error:
            print("WAVE stop", type(error).__name__, str(error))
        return Event(RADIO_STOPPED)

    def _renew(self):
        """Ссылка устарела за время паузы: та же песня по новой."""
        try:
            track = self.wave.again(self.track)
        except Exception as exc:
            print("WAVE renew", type(exc).__name__, str(exc))
            return self._advance()
        event = self._start(track, renewed=True)
        return Event(WAVE_NEXT) if event.kind == RADIO_PREPARING else event

    def _advance(self):
        """Включить следующий трек или отложить до связи и тишины."""
        if not self.ready():
            self._next_at = self.clock()
            return Event(WAVE_NEXT)
        try:
            track = self.wave.next()
        except Exception as exc:
            if (getattr(exc, "kind", None) != NETWORK
                    or self._retries >= len(RETRY_MS)):
                return self._stop(exc)
            print("WAVE retry", str(exc))
            self._next_at = self.clock() + RETRY_MS[self._retries]
            self._retries += 1
            return Event(WAVE_NEXT)
        self._retries = 0
        event = self._start(track)
        if event.kind == RADIO_PREPARING:
            return Event(WAVE_NEXT)
        return event

    def on_event(self, event):
        """Событие радио о нашем треке; `None` - пусть решает агент."""
        if not self.active:
            return None
        kind = getattr(event, "kind", None)
        if kind == RADIO_STARTED:
            self._failures = 0
            if self._since is None:
                self._since = self.clock()
                if not self._renewed:
                    self.wave.started(self.track)
            return None
        if kind == RADIO_STOPPED:
            self._leave(False)
            return self._advance()
        if kind == RADIO_FAILED and not event.get("service_lost"):
            error = event.get("error") or "-"
            print("WAVE track failed", self.track["name"], error)
            played, self._since = self._since is not None, None
            if (played and not self._renewed
                    and event.get("error_kind") == "http" and self.ready()):
                return self._renew()
            self._failures += 1
            if self._failures >= MAX_FAILURES:
                return self._stop(YawaveError(error))
            return self._advance()
        return None

    def poll(self, now_ms=None):
        """Отложенные переходы и объяснения."""
        events, self._later = self._later, []
        if self._next_at is None:
            return events
        if not self.active:
            self._next_at = None
        elif (self.clock() >= self._next_at and self.ready()
                and not self.radio.lost):
            self._next_at = None
            events.append(self._advance())
        return events
