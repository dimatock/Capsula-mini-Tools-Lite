"""Текущая погода через Open-Meteo для инструмента LLM."""

import json

from micro_llm.errors import LlmError
from micro_llm.net import http

CODES = {
    0: "ясно", 1: "преимущественно ясно", 2: "переменная облачность",
    3: "пасмурно", 45: "туман", 48: "изморозь", 51: "лёгкая морось",
    53: "морось", 55: "сильная морось", 56: "ледяная морось",
    57: "сильная ледяная морось", 61: "небольшой дождь", 63: "дождь",
    65: "сильный дождь", 66: "ледяной дождь", 67: "сильный ледяной дождь",
    71: "небольшой снег", 73: "снег", 75: "сильный снег",
    77: "снежная крупа", 80: "небольшой ливень", 81: "ливень",
    82: "сильный ливень", 85: "небольшой снегопад", 86: "снегопад",
    95: "гроза", 96: "гроза с градом", 99: "сильная гроза с градом",
}

DEFINITION = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Узнать фактическую текущую погоду в городе",
        "parameters": {
            "type": "object",
            "properties": {
                "city": {"type": "string", "description": "Город, например Москва"},
            },
            "required": [],
        },
    },
}


def quote(text):
    result = []
    for byte in text.encode("utf-8"):
        char = chr(byte)
        if ("A" <= char <= "Z" or "a" <= char <= "z"
                or "0" <= char <= "9" or char in "-._~"):
            result.append(char)
        else:
            result.append("%{:02X}".format(byte))
    return "".join(result)


class Weather:
    def __init__(self, city="Москва", timeout=10, transport=None):
        self.city = city
        self.timeout = timeout
        self.transport = transport or http

    def _get(self, host, path):
        status, _headers, body = self.transport.get(
            host, path, timeout=self.timeout, limit=32768)
        if status != 200:
            raise LlmError("погодный сервис: HTTP {}".format(status))
        return json.loads(body.decode("utf-8"))

    def get_weather(self, city=None):
        city = (city or self.city).strip()
        if not city:
            raise LlmError("не указан город")
        geo = self._get(
            "geocoding-api.open-meteo.com",
            "/v1/search?name={}&count=1&language=ru&format=json".format(
                quote(city)))
        places = geo.get("results") or []
        if not places:
            return "Город {} не найден".format(city)
        place = places[0]
        data = self._get(
            "api.open-meteo.com",
            "/v1/forecast?latitude={}&longitude={}&current=temperature_2m,"
            "apparent_temperature,weather_code,wind_speed_10m&timezone=auto".format(
                place["latitude"], place["longitude"]))
        current = data.get("current") or {}
        if "temperature_2m" not in current:
            raise LlmError("погодный сервис вернул пустой ответ")
        return (
            "Город: {city}. Сейчас: {description}, температура {temp} °C, "
            "ощущается как {feels} °C, ветер {wind} км/ч."
        ).format(
            city=place.get("name") or city,
            description=CODES.get(current.get("weather_code"), "нет описания"),
            temp=current.get("temperature_2m"),
            feels=current.get("apparent_temperature"),
            wind=current.get("wind_speed_10m"),
        )

    def tool(self):
        return DEFINITION, self.get_weather
