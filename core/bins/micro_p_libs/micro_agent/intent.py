"""Нормализация короткого текста для прямых команд."""

PUNCTUATION = ".,!?;:…---\"'()[]{}«»/\\"


def _lower_char(char):
    """Опустить кириллицу: MicroPython `str.lower()` её не трогает."""
    code = ord(char)
    if 0x410 <= code <= 0x42F:      # А…Я
        return chr(code + 0x20)
    if code == 0x401:               # Ё
        return "ё"
    return char


def normalize(text):
    """Строчные, без пунктуации, ё → е, один пробел между словами."""
    if not isinstance(text, str):
        return ""
    value = "".join(_lower_char(char) for char in text.lower())
    value = value.replace("ё", "е")
    chars = []
    for char in value:
        chars.append(" " if char in PUNCTUATION else char)
    return " ".join("".join(chars).split())


def strip_name(text, names):
    """Убрать имя помощника в начале и в конце нормализованной фразы."""
    for name in names:
        if name and text == name:
            return ""
        if name and text.startswith(name + " "):
            text = text[len(name) + 1:]
            break
    for name in names:
        if name and text.endswith(" " + name):
            return text[:-len(name) - 1]
    return text


def has_word(text, word):
    return word in text.split()


def has_any(text, words):
    for word in words:
        if word in text:
            return True
    return False


def has_start(text, stems):
    """Есть ли слово, которое начинается с одной из основ."""
    text = " " + text
    for stem in stems:
        if " " + stem in text:
            return True
    return False


def only_words(text, words, stems, helpers):
    """Вся фраза - искомые слова (или их основы) и вспомогательные."""
    found = False
    for item in text.split():
        if item in words or has_start(item, stems):
            found = True
        elif item not in helpers:
            return False
    return found


# Слова, которые не меняют смысл короткой команды.
FILLERS = (
    "а", "ну", "и", "ка", "же", "ты", "мне", "нам", "нас", "у", "на",
    "еще", "раз", "теперь", "сейчас", "давай", "можешь", "слушай", "ладно",
    "пожалуйста", "покажи", "показать", "экран", "экране", "дисплей",
    "дисплее",
)

# С этих слов начинается вопрос или рассказ, а не прямая команда.
QUESTION_WORDS = (
    "как", "какой", "какая", "какое", "какие", "сколько", "что", "кто",
    "где", "куда", "откуда", "когда", "почему", "зачем", "чем", "чей",
    "расскажи", "объясни", "напомни", "запомни", "придумай", "напиши",
)
LEAD_WORDS = ("а", "ну", "и", "слушай", "скажи", "подскажи", "пожалуйста")


def is_question(text):
    """Похожа ли нормализованная фраза на вопрос."""
    words = text.split()
    if "ли" in words:
        return True
    for index, word in enumerate(words):
        if word not in LEAD_WORDS:
            # «Что-то тихо, сделай громче» - не вопрос.
            return (word in QUESTION_WORDS
                    and words[index + 1:index + 2] != ["то"])
    return False
