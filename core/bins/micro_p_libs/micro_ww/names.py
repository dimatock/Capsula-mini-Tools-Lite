"""Имя помощника по имени файла модели ключевого слова.

Имя модели обычно выглядит как `<префикс>_<имя>.json`; берём последний
кусок после `_`. Например, `hey_jarvis.json` даёт `Jarvis`,
`окей_валера.json` даёт `Валера`, `hola_amigo_alice.json` даёт
`Alice`.
"""

_SUFFIXES = (".json", ".tflite")

_UPPER = {
    "а": "А", "б": "Б", "в": "В", "г": "Г", "д": "Д", "е": "Е",
    "ё": "Ё", "ж": "Ж", "з": "З", "и": "И", "й": "Й", "к": "К",
    "л": "Л", "м": "М", "н": "Н", "о": "О", "п": "П", "р": "Р",
    "с": "С", "т": "Т", "у": "У", "ф": "Ф", "х": "Х", "ц": "Ц",
    "ч": "Ч", "ш": "Ш", "щ": "Щ", "ъ": "Ъ", "ы": "Ы", "ь": "Ь",
    "э": "Э", "ю": "Ю", "я": "Я",
}


def _capitalize(text):
    """Первая буква заглавная; кириллицу MicroPython не поднимает."""
    if not text:
        return text
    first = text[0]
    upper = _UPPER.get(first)
    if upper is None:
        upper = first.upper()
    return upper + text[1:]


def _parts(path):
    """Куски имени файла модели между `_`, без папки и расширения."""
    if not isinstance(path, str):
        return []
    name = path.strip().replace("\\", "/").split("/")[-1]
    lower = name.lower()
    for suffix in _SUFFIXES:
        if lower.endswith(suffix):
            name = name[:-len(suffix)]
            break
    return [part.strip() for part in name.split("_")]


def model_name(path):
    """Имя из пути к модели; пустая строка, если не разобрать."""
    parts = _parts(path)
    return _capitalize(parts[-1]) if parts else ""


def model_phrase(path):
    """Вся ключевая фраза: `эй_железяка.json` - «эй железяка».

    Числовой префикс обучения (`20261228135801_Морти`) не входит.
    """
    return " ".join(part for part in _parts(path)
                    if part and not part.isdigit())
