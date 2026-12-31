"""Выбор станции: текст, next, random и история.

Селектор не ходит в сеть и не запускает плеер. Он только принимает
решение по каталогу и возвращает кандидатов. Контроллер радио
помечает станцию проигранной через `mark_played()`.
"""

import random

from micro_radio.quality import base_name
from micro_radio.search import Search
from micro_radio.text import (
    has_frequency, normalize, respell, translit)

CHOOSE_SCORE = 0.75
MAYBE_SCORE = 0.45
AMBIGUITY = 0.08
RECENT_SKIP = 3
HISTORY_MAX = 20
# Сколько запасных потоков пробовать, если выбранный не открылся.
ALTERNATES = 2


def _same_family(first, second):
    keys_first = first.get("keys") or []
    keys_second = second.get("keys") or []
    for key in keys_first:
        if key in keys_second:
            return True
    if keys_first and keys_second:
        return base_name(keys_first[0]) == base_name(keys_second[0])
    return False


def _whole(query, station):
    """Название начинается с запроса, и слово не оборвано."""
    for value in (query, translit(query)):
        for key in station.get("keys") or ():
            if value and (key == value or key.startswith(value + " ")):
                return True
    return False


class Selector:
    """Детерминированный выбор станции из каталога."""

    def __init__(self, stations, search=None):
        self.stations = list(stations)
        self.search = search if search is not None else Search(self.stations)
        self.current = None
        self.history = []

    # --- состояние --------------------------------------------------

    def mark_played(self, station, now=None):
        if not station:
            return None
        self.current = station
        self.history.append({
            "url": station.get("url"),
            "name": station.get("name"),
            "at": int(now or 0),
        })
        if len(self.history) > HISTORY_MAX:
            self.history = self.history[-HISTORY_MAX:]
        return station

    def recent(self, limit=RECENT_SKIP):
        result = []
        for item in reversed(self.history):
            url = item.get("url")
            if url and url not in result:
                result.append(url)
            if len(result) >= limit:
                break
        return result

    def reset(self):
        self.current = None
        self.history = []

    # --- выбор по тексту --------------------------------------------

    def _find(self, texts, limit):
        """Лучший результат среди вариантов запроса: `(запрос, список)`.

        Последний вариант - само название. Остальные точнее («радио
        маяк»), но годятся, только если название совпало целиком.
        """
        texts = [texts] if isinstance(texts, str) else list(texts)
        spelled = respell(texts[-1]) if texts else ""
        exact = texts[:-1]
        if spelled:
            exact.append(spelled)
        best = ("", [])
        for text in exact:
            results = self.search.search(text, limit=limit, close=False)
            if not results or not _whole(normalize(text),
                                         results[0]["station"]):
                continue
            if not best[1] or results[0]["score"] > best[1][0]["score"]:
                best = (normalize(text), results)
            if results[0]["match"] == "exact":
                return best
        if texts:
            results = self.search.search(
                texts[-1], limit=limit, close=not best[1])
            if results and (not best[1] or results[0]["score"]
                            > best[1][0]["score"]):
                best = (normalize(texts[-1]), results)
        return best

    @staticmethod
    def _same_request(query, best, item):
        """Другой поток того же, что просили, а не похожее название.

        «Радио Шоколад Нижний Новгород 96.4 FM» - то же «Радио Шоколад»,
        а «DFM Deep» - уже не DFM. По слову («джаз») подходит любая.
        """
        if item["station"].get("excluded"):
            return False
        if _same_family(best["station"], item["station"]):
            return True
        if best["match"] == "token":
            return item["match"] == "token"
        return (_whole(query, item["station"])
                and has_frequency(item["station"].get("name", "")))

    def choose(self, text, limit=10):
        """Выбрать станцию; `text` - запрос или его варианты.

        `whole` - запрос совпал с началом названия по целым словам,
        `alternates` - запасные потоки той же станции.
        """
        query, results = self._find(text, limit)
        if not results:
            return {
                "station": None,
                "score": 0.0,
                "match": None,
                "candidates": [],
                "clarify": True,
            }
        best = results[0]
        candidates = results[:3]
        score = best["score"]
        clarify = False
        if score < MAYBE_SCORE:
            return {
                "station": None,
                "score": score,
                "match": best["match"],
                "candidates": candidates,
                "clarify": True,
            }
        if len(results) > 1 and best["match"] != "token":
            second = results[1]
            if (score - second["score"] < AMBIGUITY
                    and not _same_family(
                        best["station"], second["station"])):
                clarify = True
        same = [item["station"] for item in results[1:]
                if self._same_request(query, best, item)]
        # Помеченную недоступной тоже пробуем: пометку снимает только
        # успешный запуск, а ошибка могла быть разовой.
        return {
            "station": best["station"],
            "whole": _whole(query, best["station"]),
            "alternates": same[:ALTERNATES],
            "score": score,
            "match": best["match"],
            "candidates": candidates,
            "clarify": clarify,
        }

    # --- последовательный выбор --------------------------------------

    def _available(self):
        base = [item for item in self.stations
                if not item.get("excluded")]
        if not base:
            return []
        available = [item for item in base
                     if not item.get("unavailable")]
        return available if available else base

    def first(self):
        if not self.stations:
            return None
        pool = self._available()
        if not pool:
            return None
        recent = set(self.recent())
        for station in pool:
            if station.get("url") not in recent:
                return station
        return pool[0]

    def next(self):
        if not self.stations:
            return None
        pool = self._available()
        if not pool:
            return None
        skip = set(self.recent())
        if self.current is not None:
            skip.add(self.current.get("url"))
        start = 0
        if self.current is not None:
            url = self.current.get("url")
            for index, station in enumerate(pool):
                if station.get("url") == url:
                    start = (index + 1) % len(pool)
                    break
        count = len(pool)
        for offset in range(count):
            station = pool[(start + offset) % count]
            if station.get("url") not in skip:
                return station
        return pool[start]

    def random(self, seed=None):
        if not self.stations:
            return None
        pool_stations = self._available()
        if not pool_stations:
            return None
        skip = set(self.recent())
        if self.current is not None:
            skip.add(self.current.get("url"))
        pool = [item for item in pool_stations
                if item.get("url") not in skip]
        if not pool:
            pool = list(pool_stations)
        if seed is not None:
            random.seed(seed)
        return pool[random.randrange(len(pool))]
