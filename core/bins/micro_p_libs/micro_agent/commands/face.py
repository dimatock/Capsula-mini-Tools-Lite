"""Команда показа смайла на дисплее."""

from micro_agent.commands.base import Command

# Порядок важен: более конкретные фразы раньше общих.
FACE_WORDS = (
    ("flat", ("спи", "спать", "сон")),
    ("wink", ("подмигни", "подмигнуть")),
    ("smile", ("улыбнись", "улыбка")),
    ("wide", ("удивись", "удиви", "удивление")),
    ("narrow", ("грустно", "грусть", "грустный")),
    ("eyes", ("глаза",)),
    ("calm", ("спокойно", "спокойный")),
    ("round", ("круглый", "круг")),
    ("big", ("большой", "широко")),
    ("round", ("смайлик", "смайл", "лицо")),
)
# Другие слова во фразе значат, что это не просьба показать смайл.
HELPERS = (
    "покажи", "сделай", "изобрази", "нарисуй", "поставь", "включи",
    "давай", "можешь", "пора", "иди", "ложись", "мне", "нам", "всем",
    "теперь", "еще", "а", "ну", "и", "пожалуйста",
    "лицо", "лицом", "смайл", "смайлик", "глаза",
)
MIN_STEM = 5


def _is_face(text, words):
    """Вся фраза - слова этого смайла и вспомогательные слова."""
    found = False
    for item in text.split():
        match = False
        for word in words:
            if item == word or (len(word) >= MIN_STEM
                                and item.startswith(word)):
                match = True
        if match:
            found = True
        elif item not in HELPERS:
            return False
    return found


class FaceCommand(Command):
    name = "face"
    order = 40
    ack_text = "смайл на экране"

    def __init__(self):
        self.face = None

    def matches(self, text):
        text = text.replace("спокойной ночи", "спи")
        for name, words in FACE_WORDS:
            if _is_face(text, words):
                self.face = name
                return True
        return False

    def run(self, context):
        return context.show_face(self.face)
