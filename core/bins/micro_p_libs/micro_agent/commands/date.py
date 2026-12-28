"""Команда показа даты на дисплее."""

from micro_agent.commands.base import Command

DATE_WORDS = ("дата", "дату", "число")
# Другие слова во фразе значат, что это вопрос для LLM.
HELPERS = (
    "покажи", "скажи", "какая", "какое", "сегодня", "сейчас", "сегодняшняя",
    "сегодняшнюю", "сегодняшнее", "текущая", "текущую", "у", "нас", "мне",
    "на", "экране", "дисплее", "а", "ну", "пожалуйста",
)


class DateCommand(Command):
    name = "date"
    order = 30
    ack_text = "дата на экране"

    def matches(self, text):
        found = False
        for word in text.split():
            if word in DATE_WORDS:
                found = True
            elif word not in HELPERS:
                return False
        return found

    def run(self, context):
        return context.show_date()
