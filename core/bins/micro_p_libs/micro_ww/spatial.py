"""Подавление своего динамика: передние микрофоны минус задние.

Микрофоны стоят вокруг динамика: `aux0` и `aux3` сзади, `aux1` и
`aux2` спереди. Музыка из динамика приходит на все почти одинаково и
вычитается, голос перед колонкой - остаётся.
"""

from array import array

CHANNELS = 4
# Доля задних: на замерах подавляла музыку примерно на 12 дБ.
REAR = 0.835
SCALE = 1024


def front_minus_rear(raw, rear=REAR):
    """Моно из окна `s16le` на 4 канала; `rear` - доля задних.

    Передние складываются, а не усредняются: после вычитания голос
    остаётся примерно на уровне обычного моно.
    """
    data = array("h", raw)
    count = len(data) // CHANNELS
    result = array("h", bytes(count * 2))
    # Целые числа: дробные в MicroPython занимают кучу.
    factor = int(rear * SCALE)
    place = 0
    for index in range(count):
        value = data[place + 1] + data[place + 2] - (
            (data[place] + data[place + 3]) * factor // SCALE)
        if value > 32767:
            value = 32767
        elif value < -32768:
            value = -32768
        result[index] = value
        place += CHANNELS
    return bytes(result)
