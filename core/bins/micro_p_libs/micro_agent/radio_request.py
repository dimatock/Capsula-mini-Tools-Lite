"""Просьба включить станцию: что из фразы искать в каталоге.

Распознавание речи пишет слово «радио» по-разному: слитно с названием
(«радиошоколад»), латиницей («RadioJazz»), «ради джаз», а «включи» - как
«включить» или «в кучи». Модуль только разбирает нормализованный текст;
станцию ищет `micro_radio`.
"""

# Насколько ясно, что просят радио.
SURE = "sure"       # сказано «включи радио …»
LIKELY = "likely"   # «ради джаз»: нужна станция с таким словом
MAYBE = "maybe"     # «включи Европу Плюс»: нужна именно такая станция

VERBS = (
    "включи", "включите", "включить", "включай", "включайте", "включим",
    "поставь", "поставьте", "поставить", "ставь",
    "вруби", "врубай", "врубить", "запусти", "запустите", "запустить",
    "переключи", "переключить", "переключись",
    "послушать", "слушать", "послушаем",
)
# Только вместе со словом «радио» или «станция».
RADIO_VERBS = ("найди", "смени", "сменить", "поменяй")
CHANGE_VERBS = ("смени", "сменить", "поменяй")
POLITE = (
    "а", "ну", "и", "слушай", "можешь", "можно", "пожалуйста",
)
WISHES = ("хочу", "хотим", "хочется", "давай")
FILLERS = (
    "мне", "нам", "пожалуйста", "ка", "сейчас", "теперь", "снова", "опять",
)
# С этими словами просят о другом: «давай без радио», «радио на паузу».
OTHER = ("не", "без", "паузу", "паузе")
MARKERS = ("радио", "radio")
MARKER_STEMS = ("радиостанц", "радиоволн")
STATION = "станци"
# «Станция метро», «зарядная станция».
OTHER_STATIONS = ("метро", "заряд", "заправ", "космич", "ближайш")
# Начинаются с «радио», но название к нему не приклеено.
NOT_STATIONS = (
    "радиоприемник", "радиоуправ", "радиотех", "радиоактив", "радионян",
    "радиолюбит", "радиоспектак", "радиопостанов", "радиотелефон",
    "радиошоу", "радиосказк", "радиоканал", "радиоперед", "радиопьес",
    "радиодетал", "радиомикрофон", "радиоточк", "радиоэфир", "радиосигнал",
    "радиочастот", "радиосвяз", "радиоэлектр", "радиоведущ",
)
MISHEARD = ("ради", "рады")
FM_WORDS = ("эфэм", "эфем", "фэм")
# Короче - это окончание или обрывок, а не название.
GLUED_LETTERS = 3


def _starts(word, stems):
    for stem in stems:
        if word.startswith(stem):
            return True
    return False


def _marker(word):
    """`(это слово «радио», приклеенное к нему название)`."""
    if word in MARKERS or _starts(word, MARKER_STEMS):
        return True, ""
    for marker in MARKERS:
        if (word.startswith(marker)
                and len(word) >= len(marker) + GLUED_LETTERS
                and not _starts(word, NOT_STATIONS)):
            return True, word[len(marker):].strip("-")
    return False, ""


def _spell(words):
    """«Эф эм» и «эфэм» → «фм»."""
    result = []
    for word in words:
        if word in FM_WORDS:
            word = "фм"
        elif word == "эм" and result and result[-1] == "эф":
            result.pop()
            word = "фм"
        result.append(word)
    return result


def _misheard_verb(words):
    """Сколько слов занимает «включи», записанное с ошибкой."""
    if len(words) > 1 and words[0] == "в" and words[1].startswith("куч"):
        return 2
    # «Включерать», но не «включайся», «включил» или «включено».
    if (words[0].startswith("включ") and words[0][5:6] in ("а", "е")
            and not _starts(words[0], ("включен", "включал", "включае",
                                       "включат", "включайс"))):
        return 1
    return 0


def parse(text):
    """Разобрать нормализованную фразу; не просьба о станции - None.

    Ответ - словарь: `query` - слова названия (пусто - станция не
    названа), `queries` - варианты для поиска от точного к общему,
    `level` - насколько ясно, что просят радио, `change` - просили
    другую станцию.
    """
    words = text.split()
    for word in words:
        if word in OTHER:
            return None
    while words and words[0] in POLITE:
        words = words[1:]
    wish = bool(words) and words[0] in WISHES
    if wish:
        words = words[1:]
    if not words:
        return None
    verb = words[0]
    known = verb in VERBS
    if known or verb in RADIO_VERBS:
        words = words[1:]
    else:
        count = _misheard_verb(words)
        words = words[count:]
        if not count:
            # «Радио Маяк», «давай радио Маяк».
            if not _marker(verb)[0]:
                return None
            verb = ""
    words = _spell([word for word in words if word not in FILLERS])
    moved = bool(words) and words[0] == "на"
    if moved:
        words = words[1:]
    level = None
    named = []
    query = []
    for index, word in enumerate(words):
        found, rest = _marker(word)
        if found and level != SURE:
            level = SURE
            named.append("радио")
            if rest:
                named.append(rest)
                query.append(rest)
            continue
        if level is None and word.startswith(STATION):
            level = SURE
            for item in words:
                if _starts(item, OTHER_STATIONS):
                    return None
            continue
        if index == 0 and word in MISHEARD and len(words) > 1:
            level = LIKELY
            continue
        named.append(word)
        query.append(word)
    if query and query[0] == "на":          # «переключи радио на …»
        named.remove("на")
        query = query[1:]
    if level is None:
        # «Поставь на максимум» - не о станции «Максимум».
        if not known or not query or (moved and not _starts(
                verb, ("переключ",))):
            return None
        level = MAYBE
    elif not verb and (query or not wish):
        if not query:
            return None
        level = MAYBE
    query = " ".join(query)
    named = " ".join(named)
    queries = [query]
    if query and named != query:
        queries.insert(0, named)
    return {"query": query, "queries": queries, "level": level,
            "change": verb in CHANGE_VERBS}
