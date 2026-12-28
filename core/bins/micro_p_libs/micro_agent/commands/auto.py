"""Команды включения и выключения авто-яркости."""

from micro_agent.commands.base import Command
from micro_agent.intent import has_start, is_question

# Только прямые просьбы: «автояркость включена», «забыл выключить
# автояркость» и «не включай автояркость» - не команды.
ON_WORDS = ("включи", "вкл", "вруби", "активируй")
OFF_WORDS = ("выключи", "выкл", "отключи", "выруби")


def _auto(text, words):
    if is_question(text):
        return False
    if not (has_start(text, ("автояркост", "авто яркост"))
            or (has_start(text, ("автоматическ",))
                and has_start(text, ("яркост",)))):
        return False
    items = text.split()
    for index, item in enumerate(items):
        if item in words and items[index - 1:index] != ["не"]:
            return True
    return False


class AutoBrightnessOn(Command):
    name = "auto.on"
    order = 50
    ack_text = "автояркость включена"

    def matches(self, text):
        return _auto(text, ON_WORDS) and not _auto(text, OFF_WORDS)

    def run(self, context):
        return context.set_auto(True)


class AutoBrightnessOff(Command):
    name = "auto.off"
    order = 51
    ack_text = "автояркость выключена"

    def matches(self, text):
        return _auto(text, OFF_WORDS)

    def run(self, context):
        return context.set_auto(False)
