import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))

from micro_llm.engines.openai import OpenAiEngine
from micro_weather import Weather, quote


class Transport:
    def __init__(self, replies):
        self.replies = list(replies)
        self.payloads = []

    def post(self, host, path, body, **options):
        self.payloads.append(json.loads(body.decode("utf-8")))
        return 200, {}, json.dumps(self.replies.pop(0)).encode("utf-8")


class WeatherTransport:
    def get(self, host, path, **options):
        if host.startswith("geocoding"):
            data = {"results": [{"name": "Москва", "latitude": 55.75,
                                 "longitude": 37.62}]}
        else:
            data = {"current": {"temperature_2m": -4.2,
                                "apparent_temperature": -8.1,
                                "weather_code": 73,
                                "wind_speed_10m": 12.5}}
        return 200, {}, json.dumps(data).encode("utf-8")


class WeatherTest(unittest.TestCase):
    def test_weather_result(self):
        weather = Weather(transport=WeatherTransport())
        result = weather.get_weather()
        self.assertIn("Москва", result)
        self.assertIn("снег", result)
        self.assertIn("-4.2", result)

    def test_quote_unicode(self):
        self.assertEqual(quote("Санкт Петербург"), "%D0%A1%D0%B0%D0%BD%D0%BA%D1%82%20%D0%9F%D0%B5%D1%82%D0%B5%D1%80%D0%B1%D1%83%D1%80%D0%B3")

    def test_tool_round_trip(self):
        transport = Transport([
            {"choices": [{"message": {"content": None, "tool_calls": [{
                "id": "call1", "type": "function", "function": {
                    "name": "get_weather", "arguments": '{"city":"Москва"}'},
            }]}, "finish_reason": "tool_calls"}]},
            {"choices": [{"message": {"content": "В Москве снег, минус четыре."},
                          "finish_reason": "stop"}]},
        ])
        weather = Weather(transport=WeatherTransport())
        engine = OpenAiEngine()
        engine.open(model="test", api_key="key", url="https://example.test/v1",
                    transport=transport, tools=[weather.tool()])
        answer = engine.complete([{"role": "user", "content": "Какая погода?"}])
        self.assertEqual(answer, "В Москве снег, минус четыре.")
        self.assertEqual(len(transport.payloads), 2)
        self.assertEqual(transport.payloads[0]["tools"][0]["function"]["name"],
                         "get_weather")
        messages = transport.payloads[1]["messages"]
        self.assertEqual(messages[-1]["role"], "tool")
        self.assertEqual(messages[-1]["tool_call_id"], "call1")
        self.assertIn("снег", messages[-1]["content"])


if __name__ == "__main__":
    unittest.main()
