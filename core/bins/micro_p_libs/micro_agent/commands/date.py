"""Команда показа даты на дисплее."""

from micro_agent.commands.base import Command
from micro_agent.intent import FILLERS, only_words

DATE_WORDS = ("дата", "дату", "число")
# Другие слова во фразе значат, что это вопрос для LLM.
HELPERS = FILLERS + (
    "показывай", "выведи", "вывести", "отобрази", "напиши", "дай",
    "скажи", "подскажи", "назови", "напомни", "какая", "какое", "какой",
    "сегодня", "сегодняшняя", "сегодняшнюю", "сегодняшнее",
    "текущая", "текущую", "текущее", "месяца", "время",
)


class DateCommand(Command):
    name = "date"
    order = 30
    ack_text = "дата на экране"

    def matches(self, text):
        return only_words(text, DATE_WORDS, (), HELPERS)

    def run(self, context):
        return context.show_date()
