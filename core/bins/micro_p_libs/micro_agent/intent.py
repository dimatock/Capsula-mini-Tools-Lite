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
    """Убрать имя помощника в начале нормализованной фразы."""
    for name in names:
        if name and text.startswith(name + " "):
            return text[len(name) + 1:]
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


# С этих слов начинается вопрос или рассказ, а не прямая команда.
QUESTION_WORDS = (
    "как", "какой", "какая", "какое", "какие", "сколько", "что", "кто",
    "где", "куда", "откуда", "когда", "почему", "зачем", "чем", "чей",
    "расскажи", "объясни", "напомни", "запомни", "придумай", "напиши",
)
LEAD_WORDS = ("а", "ну", "и", "слушай", "скажи", "пожалуйста")


def is_question(text):
    """Начинается ли нормализованная фраза как вопрос."""
    for word in text.split():
        if word not in LEAD_WORDS:
            return word in QUESTION_WORDS
    return False
