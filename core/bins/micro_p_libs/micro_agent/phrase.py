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
# Предложение длиннее режем по запятой. Начало ответа - раньше: синтез
# тратит около 15 мс на букву, и всё это время колонка молчит.
FIRST_LONG = 60
LONG_CHARS = 160
# Пока звучит фраза, синтез успевает подготовить во столько раз длиннее.
AHEAD = 3
SOFT_ENDS = ",;:—-"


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
    # `lstrip("«")` в MicroPython режет по байтам, а не по буквам.
    while word and word[0] in "«(\"'":
        word = word[1:]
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
        self._soft = None       # последнее место, где можно разрезать
        self._least = FIRST_CHARS
        self._long = FIRST_LONG
        self._rest = False      # предложение начато прошлой фразой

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
            self._soft = None
            if _has_words(phrase):
                ready.append(phrase)
                self._long = max(FIRST_LONG, min(
                    LONG_CHARS, AHEAD * len(phrase)))
                self._least = min(NEXT_CHARS, self._long // 2)
                self._rest = phrase[-1] in SOFT_ENDS

    def finish(self):
        """Ответ закончился: остаток - последняя фраза."""
        rest, self._text = " ".join(self._text.split()), ""
        self._scan = 0
        return [rest] if _has_words(rest) else []

    def _cut(self):
        """Где кончается готовая фраза; `None` - ещё неизвестно."""
        text = self._text
        index = self._scan
        cut = None
        while cut is None and index + 1 < len(text):
            char = text[index]
            index += 1
            if char in SOFT_ENDS:
                if self._is_soft(index):
                    if index <= self._long:
                        self._soft = index
                    else:
                        cut = self._soft or index
            elif char in ENDS:
                end = index
                while end < len(text) and text[end] in CLOSERS:
                    end += 1
                if end >= len(text):
                    index -= 1      # что дальше, ещё неизвестно
                    break
                # Конец начатого предложения не держим, даже короткий:
                # модель может надолго замолчать.
                if (text[end] == " " and (
                        self._rest or self._is_enough(end)) and not (
                        char == "." and _is_short(text[:index - 1]))):
                    cut = end if end <= self._long else self._soft or end
            if cut is None and index > self._long:
                cut = self._soft
        self._scan = index
        return cut

    def _is_enough(self, end):
        return len(self._text[:end].strip()) >= self._least

    def _is_soft(self, end):
        """Знак перед `end` делит предложение, а не слово или число."""
        text = self._text
        if text[end] != " " or not self._is_enough(end):
            return False
        if text[end - 1] not in "—-":
            return True
        # «10 - 12 градусов» не режем.
        return text[end - 2] == " " and not text[end - 3].isdigit()
