"""Фразы: закончил ли человек мысль и где резать ответ для озвучки."""

from micro_agent.intent import normalize

# После этих слов ждут продолжения: «включи…», «какая погода в…».
OPEN_WORDS = (
    # предлоги
    "в", "во", "на", "с", "со", "к", "ко", "о", "об", "обо", "от", "до",
    "из", "за", "под", "над", "при", "про", "для", "без", "у", "по",
    "через", "между", "перед", "после", "около", "кроме", "вместо",
    # союзы и частицы
    "и", "а", "но", "или", "что", "чтобы", "если", "когда", "как", "потому",
    "поэтому", "который", "которая", "которое", "которые", "не", "ни", "ли",
    "же", "тоже", "то", "чем", "где", "куда",
    # слова, за которыми следует предмет
    "мой", "моя", "мое", "мои", "мою", "этот", "эта", "эту", "эти", "этой",
    "очень", "самый", "самая", "самое", "более", "какой", "какая", "какое",
    "какие", "какую", "сколько", "почему", "зачем", "еще", "мне", "нам",
    # просьбы без предмета
    "включи", "включить", "поставь", "поставить", "найди", "запусти",
    "сыграй", "скажи", "расскажи", "покажи", "напомни", "запомни",
    "переведи", "добавь", "сделай", "открой", "хочу", "можешь", "можно",
    "давай", "нужно", "надо", "будет", "есть", "песню", "трек",
    "композицию", "группу", "радио", "станцию", "громкость", "слушай",
    "послушай", "приготовить", "английский", "такой", "такая", "такое",
    "такие", "стоит", "был", "была", "было", "были",
    # заминки
    "ну", "э", "ээ", "эм", "мм", "короче", "значит", "типа", "вот", "так",
)
OPEN_PAIRS = ("какая завтра", "какая сегодня", "какой завтра",
              "какой сегодня")
# Многоточия здесь нет: TinyASR ставит его и после законченных фраз.
OPEN_ENDS = (",", "-", "—", ":", ";")

ENDS = ".!?…"
CLOSERS = "»\"')"
SHORTS = ("т", "е", "д", "п", "г", "к", "н", "э", "ул", "руб", "тыс", "млн",
          "млрд", "стр", "см", "рис", "др", "пр", "гр", "им", "обл", "мин",
          "сек", "час")
# Первую фразу говорим сразу, дальше склеиваем короткие предложения:
# так речь ровнее, а синтез успевает.
FIRST_CHARS = 12
NEXT_CHARS = 60
# Предложение длиннее режем по запятой.
LONG_CHARS = 160


def is_finished(text, names=()):
    """Можно ли отвечать, не дожидаясь долгой тишины."""
    raw = text.strip()
    if not raw:
        return False
    for end in OPEN_ENDS:
        if raw.endswith(end):
            return False
    value = normalize(raw)
    if not value:
        return False
    for name in names:
        # Сказали только имя: вопрос впереди.
        if name and (value == name or value.endswith(" " + name)):
            return False
    words = value.split()
    return (words[-1] not in OPEN_WORDS
            and " ".join(words[-2:]) not in OPEN_PAIRS)


def _is_short(text):
    """Кончается ли `text` сокращением, инициалом или номером пункта."""
    word = text.split()[-1] if text.split() else ""
    word = word.lstrip("«(\"'")
    if word in SHORTS or (word.isdigit() and word == text.strip()):
        return True
    return len(word) == 1 and 0x410 <= ord(word) <= 0x42F


def _has_words(text):
    """Есть ли что произнести: на одних знаках синтез ошибается."""
    for char in text:
        code = ord(char)
        if (0x30 <= code <= 0x39 or 0x41 <= code <= 0x5A
                or 0x61 <= code <= 0x7A or 0xC0 <= code < 0x2000
                or 0x3040 <= code < 0xD800):
            return True
    return False


class Splitter:
    """Собирает из кусков ответа фразы для озвучки."""

    def __init__(self):
        self._text = ""
        self._scan = 0
        self._least = FIRST_CHARS

    def feed(self, piece):
        """Добавить кусок; вернуть готовые фразы."""
        self._text += piece
        ready = []
        while True:
            cut = self._cut()
            if cut is None:
                return ready
            phrase = " ".join(self._text[:cut].split())
            self._text = self._text[cut:]
            self._scan = 0
            if _has_words(phrase):
                ready.append(phrase)
                self._least = NEXT_CHARS

    def finish(self):
        """Ответ закончился: остаток - последняя фраза."""
        rest, self._text = " ".join(self._text.split()), ""
        self._scan = 0
        return [rest] if _has_words(rest) else []

    def _cut(self):
        text = self._text
        index = self._scan
        while index + 1 < len(text):
            char = text[index]
            index += 1
            if char not in ENDS:
                continue
            end = index
            while end < len(text) and text[end] in CLOSERS:
                end += 1
            if end >= len(text):
                index -= 1      # что дальше, ещё неизвестно
                break
            if text[end] != " " or (
                    char == "." and _is_short(text[:index - 1])):
                continue
            if len(text[:end].strip()) >= self._least:
                return end
        self._scan = index
        if len(text) > LONG_CHARS:
            cut = max(text.rfind(mark, 0, LONG_CHARS) for mark in (
                ", ", "; ", ": ", " - ", " — "))
            if cut >= self._least:
                return cut + 1
        return None
