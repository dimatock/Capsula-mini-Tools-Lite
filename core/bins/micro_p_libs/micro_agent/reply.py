"""Ответ модели, который озвучивается по мере готовности."""

from micro_agent.phrase import Splitter


class Reply:
    """Поток кусков от модели, собранный во фразы."""

    def __init__(self, pieces):
        self._pieces = iter(pieces)
        self._splitter = Splitter()
        self.phrases = []
        self.done = False
        # Сбои синтеза первой фразы из `phrases` подряд.
        self.failures = 0
        self.failed_ms = 0

    def pull(self):
        """Дождаться следующего куска ответа."""
        if self.done:
            return
        try:
            piece = next(self._pieces)
        except StopIteration:
            self.done = True
            self.phrases.extend(self._splitter.finish())
            return
        self.phrases.extend(self._splitter.feed(piece))

    def first(self):
        """Первая фраза; пустая строка - модель ничего не ответила."""
        self.wait()
        return self.phrases.pop(0) if self.phrases else ""

    def wait(self):
        """Дождаться фразы или конца ответа."""
        while not self.phrases and not self.done:
            self.pull()

    @property
    def empty(self):
        return self.done and not self.phrases

    def close(self):
        """Прервать ответ и закрыть соединение."""
        self.done = True
        self.phrases = []
        close = getattr(self._pieces, "close", None)
        if close is not None:
            close()
