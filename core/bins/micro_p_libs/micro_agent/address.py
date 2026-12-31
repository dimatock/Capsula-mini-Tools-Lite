"""Где в распознанной фразе имя помощника и что сказано после него.

Имя короткое, и распознавание часто пишет его иначе («марти», «можете»).
Поэтому главное - время: ключевая фраза срабатывает почти сразу после
имени, а буквы только помогают выбрать между соседними словами.
"""

from micro_agent.intent import normalize

# Через сколько секунд после начала имени срабатывает ключевая фраза:
# на стенде 0,33-0,84 у моделей разных поколений, чаще около 0,55.
NAME_BEFORE = 0.55
# Слово, похожее на имя, ищем в этих пределах от ожидаемого места.
NEAR_SIMILAR = 0.7
# Непохожее слово считаем именем, только если оно точно на месте.
NEAR_ANY = 0.25
# Имя не нашлось: команда - то, что началось не раньше.
AFTER_WAKE = 0.25
# Столько букв после имени в том же слове - уже команда («мортистоп»).
GLUED_LETTERS = 3


def _distance(left, right):
    """Расстояние Левенштейна."""
    row = list(range(len(right) + 1))
    for i, a in enumerate(left):
        previous = row[0]
        row[0] = i + 1
        for j, b in enumerate(right):
            current = row[j + 1]
            row[j + 1] = min(row[j] + 1, current + 1,
                             previous + (0 if a == b else 1))
            previous = current
    return row[-1]


def _similar(word, names):
    """0 - имя, больше - хуже; None - не похоже."""
    best = None
    for name in names:
        if not name or not word:
            continue
        value = min(_distance(word, name),
                    _distance(word[:len(name)], name) + 0.5)
        limit = len(name) // 2 + (1 if word[0] == name[0] else 0)
        if value <= limit and (best is None or value < best):
            best = value
    return best


def _glued(word, names):
    """Конец слова, если имя слилось с командой."""
    for name in names:
        rest = word[len(name):]
        if (name and len(rest) >= GLUED_LETTERS
                and _distance(word[:len(name)], name) <= 1):
            return rest
    return ""


def _has_letters(word):
    # `strip("—")` в MicroPython режет по байтам и портит буквы.
    return bool(normalize(word).replace("—", "").replace("–", "").strip())


def split_words(words, wake, names):
    """Слова `(начало, конец, текст)` → `(до имени, после имени)`.

    `wake` - секунда записи, на которой сработала ключевая фраза;
    `names` - нормализованные имена, из многословных берётся последнее
    слово.
    """
    phrases = [name.split() for name in names if name and name.split()]
    names = [phrase[-1] for phrase in phrases]
    words = [item for item in words if _has_letters(item[2])]
    place = wake - NAME_BEFORE
    chosen = None
    best = None
    for index, (start, _end, text) in enumerate(words):
        away = abs(start - place)
        if away > NEAR_SIMILAR:
            continue
        value = _similar(normalize(text), names)
        if value is None:
            if away > NEAR_ANY:
                continue
            value = 10
        # Буква стоит столько же, сколько 0,2 с.
        score = value + away * 5
        if best is None or score < best:
            chosen, best = index, score
    if chosen is None:
        after = [item for item in words if item[0] >= wake - AFTER_WAKE]
        before = words[:len(words) - len(after)]
        return _join(before), _join(after)
    glued = _glued(normalize(words[chosen][2]), names)
    after = _join(words[chosen + 1:])
    first = chosen
    for phrase in phrases:
        # «Окей, Валера»: первое слово тоже относится к имени.
        count = len(phrase) - 1
        if (chosen - count < first and chosen >= count and all(
                _distance(normalize(words[chosen - count + i][2]),
                          phrase[i]) <= 1 for i in range(count))):
            first = chosen - count
    return (_join(words[:first]),
            (glued + " " + after).strip() if glued else after)


def _join(words):
    return " ".join(item[2] for item in words).strip()


def cut_name(text, names):
    """То же без времени: всё после имени; имени нет - фраза целиком."""
    names = [name.split()[-1] for name in names if name and name.split()]
    words = text.split()
    for index, word in enumerate(words):
        value = _similar(normalize(word), names)
        if value is not None and value <= 1:
            return " ".join(words[index + 1:])
    return text
