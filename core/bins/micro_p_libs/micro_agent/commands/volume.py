"""Команды громкости: выше и ниже."""

from micro_agent.commands.base import Command
from micro_agent.intent import has_start, has_word, is_question

UP_WORDS = ("выше", "больше", "побольше", "громче", "погромче", "плюс",
            "прибав", "увелич", "вверх")
DOWN_WORDS = ("ниже", "меньше", "поменьше", "тише", "потише", "минус",
              "убав", "уменьш", "вниз")
SOUND_WORDS = ("громк", "звук")
LOUDNESS_WORDS = ("громче", "погромче", "тише", "потише")


def _volume(text):
    if text in ("плюс", "минус"):
        return True
    if is_question(text):
        return False
    if has_start(text, SOUND_WORDS):
        return True
    for word in LOUDNESS_WORDS:
        if has_word(text, word):
            return True
    return False


class VolumeUp(Command):
    name = "volume.up"
    order = 20
    ack_text = "громкость повышена"

    def matches(self, text):
        return _volume(text) and has_start(text, UP_WORDS) \
            and not has_start(text, DOWN_WORDS)

    def run(self, context):
        return context.volume_up()


class VolumeDown(Command):
    name = "volume.down"
    order = 21
    ack_text = "громкость понижена"

    def matches(self, text):
        return _volume(text) and has_start(text, DOWN_WORDS) \
            and not has_start(text, UP_WORDS)

    def run(self, context):
        return context.volume_down()
