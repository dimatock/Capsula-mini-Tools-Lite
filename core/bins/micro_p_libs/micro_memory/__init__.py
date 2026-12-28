"""Долговременная память колонки через REST API memd."""

import json

from micro_llm.errors import LlmError
from micro_llm.net import http

SEARCH = {
    "type": "function",
    "function": {
        "name": "memory_search",
        "description": "Найти сохранённые факты и предпочтения пользователя в долговременной памяти",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Что найти"}},
            "required": ["query"],
        },
    },
}
GET = {
    "type": "function",
    "function": {
        "name": "memory_get",
        "description": "Прочитать заметку полностью и получить текущую rev перед обновлением",
        "parameters": {
            "type": "object",
            "properties": {"name": {"type": "string", "description": "Имя заметки"}},
            "required": ["name"],
        },
    },
}
SAVE = {
    "type": "function",
    "function": {
        "name": "memory_save",
        "description": "Сохранить устойчивый факт или предпочтение пользователя; не сохранять весь разговор",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Короткий стабильный slug латиницей"},
                "title": {"type": "string", "description": "Короткое название"},
                "description": {"type": "string", "description": "Вопрос, на который отвечает заметка"},
                "body": {"type": "string", "description": "Сам факт, без секретов"},
                "rev": {"type": "integer", "description": "Текущая rev существующей заметки"},
            },
            "required": ["name", "title", "description", "body"],
        },
    },
}
FORGET = {
    "type": "function",
    "function": {
        "name": "memory_forget",
        "description": "Удалить сохранённую заметку по явной просьбе пользователя",
        "parameters": {
            "type": "object",
            "properties": {"name": {"type": "string", "description": "Имя заметки"}},
            "required": ["name"],
        },
    },
}


def _key(path):
    try:
        handle = open(path)
    except OSError:
        return None
    try:
        for line in handle:
            name, separator, value = line.strip().partition("=")
            if separator and name == "SPEAKERS_MEMD_TOKEN":
                return value.strip().strip('"').strip("'")
    finally:
        handle.close()
    return None


class Memory:
    def __init__(self, token=None, key_file="/home/.env", timeout=15,
                 transport=None):
        self.token = token or _key(key_file)
        self.timeout = timeout
        self.transport = transport or http

    def call(self, name, arguments):
        if not self.token:
            raise LlmError("нет SPEAKERS_MEMD_TOKEN")
        body = json.dumps(arguments).encode("utf-8")
        status, _headers, payload = self.transport.post(
            "mem.lab.tokarev.dev", "/api/tools/" + name, body,
            headers={"Authorization": "Bearer " + self.token,
                     "Content-Type": "application/json"},
            timeout=self.timeout)
        if status != 200:
            raise LlmError("память: HTTP {}".format(status))
        result = json.loads(payload.decode("utf-8"))
        return result.get("content") or "Память вернула пустой ответ"

    def memory_search(self, query):
        return self.call("memory_search", {"query": query, "limit": 5})

    def memory_get(self, name):
        return self.call("memory_get", {"name": name})

    def memory_save(self, name, title, description, body, rev=None):
        arguments = {
            "name": name, "title": title, "description": description,
            "body": body, "type": "user",
        }
        if rev is not None:
            arguments["rev"] = rev
        return self.call("memory_save", arguments)

    def memory_forget(self, name):
        return self.call("memory_forget", {"name": name})

    def tools(self):
        return [
            (SEARCH, self.memory_search),
            (GET, self.memory_get),
            (SAVE, self.memory_save),
            (FORGET, self.memory_forget),
        ]
