import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))

from micro_memory import Memory


class Transport:
    def __init__(self):
        self.calls = []

    def post(self, host, path, body, **options):
        self.calls.append((host, path, json.loads(body.decode("utf-8")), options))
        return 200, {}, b'{"ok":true,"content":"result"}'


class MemoryTest(unittest.TestCase):
    def test_calls(self):
        transport = Transport()
        memory = Memory(token="test-token", transport=transport)
        self.assertEqual(memory.memory_search("предпочтения"), "result")
        self.assertEqual(memory.memory_get("favorite-city"), "result")
        memory.memory_save("favorite-city", "Город", "Какой любимый город?",
                           "Любимый город — Санкт-Петербург.", rev=3)
        memory.memory_forget("favorite-city")
        self.assertEqual([call[1] for call in transport.calls], [
            "/api/tools/memory_search", "/api/tools/memory_get",
            "/api/tools/memory_save", "/api/tools/memory_forget",
        ])
        self.assertEqual(transport.calls[0][2]["query"], "предпочтения")
        self.assertEqual(transport.calls[2][2]["type"], "user")
        self.assertEqual(transport.calls[2][2]["rev"], 3)
        self.assertEqual(transport.calls[0][3]["headers"]["Authorization"],
                         "Bearer test-token")

    def test_tools(self):
        memory = Memory(token="test-token", transport=Transport())
        self.assertEqual([item[0]["function"]["name"] for item in memory.tools()],
                         ["memory_search", "memory_get", "memory_save", "memory_forget"])


if __name__ == "__main__":
    unittest.main()
