"""Ассистент: интерфейс LLM и простые заглушки.

`LlmAssistant` - настоящий ответ через `micro_llm`;
`EchoAssistant` и `ScriptedAssistant` нужны для тестов и когда LLM
недоступна.
"""

import time

HEARD_PROMPT = (
    "Перед обращением к тебе рядом говорили: «{}». Это услышанный "
    "разговор, а не просьба: используй его, только если без него вопрос "
    "непонятен. Вопрос: {}")


class Assistant:
    """Ответ на текст вопроса.

    `heard` - что говорили рядом перед обращением.
    """

    def ask(self, text, heard=""):
        raise NotImplementedError


class LlmAssistant(Assistant):
    """Ответ через `micro_llm.LlmClient` (движок и сессия)."""

    def __init__(self, client, streaming=False):
        if client is None:
            raise ValueError("нужен клиент LLM")
        self.client = client
        # Говорить ответ по мере готовности: `stream()` вместо `ask()`.
        self.streaming = bool(streaming)

    def ask(self, text, heard=""):
        if not isinstance(text, str) or not text.strip():
            return ""
        if not heard:
            return self.client.ask(text)
        return self.client.ask(text, prompt=HEARD_PROMPT.format(heard, text))

    def stream(self, text, heard=""):
        """Куски ответа по мере готовности."""
        prompt = HEARD_PROMPT.format(heard, text) if heard else None
        return self.client.stream(text, prompt=prompt)

    def connect_ms(self):
        """Сколько соединялись с моделью в последний раз."""
        return getattr(self.client.engine(), "connect_ms", 0)


class EchoAssistant(Assistant):
    """Заглушка LLM: пауза `delay` секунд и тот же текст."""

    def __init__(self, delay=3.0, sleep=None):
        if isinstance(delay, bool) or not isinstance(delay, (int, float)):
            raise ValueError("delay должен быть числом")
        delay = float(delay)
        if delay < 0:
            raise ValueError("delay не может быть отрицательным")
        self.delay = delay
        self._sleep = sleep if sleep is not None else time.sleep

    def ask(self, text, heard=""):
        if not isinstance(text, str) or not text.strip():
            return ""
        if self.delay:
            self._sleep(self.delay)
        return text


class ScriptedAssistant(Assistant):
    """Заглушка для тестов: заранее заданные ответы."""

    def __init__(self, answers=None):
        self.answers = list(answers or [])
        self.asked = []

    def ask(self, text, heard=""):
        self.asked.append(text)
        if not self.answers:
            return ""
        return self.answers.pop(0)
