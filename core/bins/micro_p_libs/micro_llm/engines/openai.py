"""OpenAI-совместимый движок: чат через REST.

Настройки берутся только из окружения или `/home/.env`:

- `OAI_LLM_API` - ключ;
- `OAI_LLM_URL` - полный адрес с префиксом, например
  `https://api.openai.com/v1`;
- `OAI_LLM_MODEL` - имя модели.

Значений по умолчанию нет. Если чего-то не хватает или запрос не
удался, движок возвращает текст ошибки как ответ и помечает
`last_error`; клиент такой ответ не пишет в историю.
"""

import json
import time

from micro_llm.engine.base import Engine, check_messages
from micro_llm.errors import LlmError
from micro_llm.net import http, sse

KEY_NAMES = ("OAI_LLM_API",)
URL_NAMES = ("OAI_LLM_URL",)
MODEL_NAMES = ("OAI_LLM_MODEL",)
DEFAULT_KEY_FILE = "/home/.env"

DEFAULT_MAX_TOKENS = 400
DEFAULT_TEMPERATURE = 0.7
DEFAULT_TIMEOUT = 20.0
DEFAULT_RETRY_DELAY = 0.5
MAX_TOKENS = 384000
MAX_ERROR_BYTES = 64 * 1024

ENDPOINT = "/chat/completions"

_ERROR_HINTS = {
    400: "неверный запрос",
    401: "ключ не принят",
    402: "недостаточно средств",
    403: "доступ запрещён",
    404: "адрес не найден",
    422: "неверные параметры",
    429: "превышен лимит",
    500: "ошибка сервиса",
    502: "шлюз недоступен",
    503: "сервис перегружен",
}


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise LlmError("{} должен быть непустой строкой".format(name))
    return value.strip()


def _number(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LlmError("{} должен быть числом".format(name))
    value = float(value)
    if value < low or value > high:
        raise LlmError("{} должен быть в {}…{}".format(name, low, high))
    return value


def _integer(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, int):
        raise LlmError("{} должен быть целым числом".format(name))
    if value < low or value > high:
        raise LlmError("{} должен быть в {}…{}".format(name, low, high))
    return value


def _file_value(path, names):
    try:
        handle = open(path, "r")
    except OSError:
        return None
    try:
        for line in handle:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            if name.strip() in names:
                value = value.strip().strip('"').strip("'")
                if value:
                    return value
    finally:
        handle.close()
    return None


def _env_value(names):
    try:
        import os
    except ImportError:
        return None
    for name in names:
        value = os.getenv(name)
        if value and value.strip():
            return value.strip()
    return None


def _pick(options, option, names, key_file):
    """Опция, окружение, файл; None, если нигде нет."""
    value = options.get(option)
    if value is not None:
        return _text(value, option)
    value = _env_value(names)
    if value:
        return value
    if key_file is not None:
        value = _file_value(key_file, names)
        if value:
            return value
    return None


def parse_url(text):
    """Разобрать полный URL: `(host, port, path, secure)`."""
    value = _text(text, "url")
    if "://" not in value:
        raise LlmError(
            "URL должен начинаться с http:// или https://")
    scheme, rest = value.split("://", 1)
    scheme = scheme.lower()
    if scheme not in ("http", "https"):
        raise LlmError("URL: схема только http или https")
    if "?" in rest or "#" in rest:
        raise LlmError("URL не должен содержать ? или #")
    if "/" in rest:
        hostpart, path = rest.split("/", 1)
        path = "/" + path
    else:
        hostpart, path = rest, ""
    if not hostpart:
        raise LlmError("URL без хоста")
    if "@" in hostpart:
        raise LlmError("URL с логином не поддерживается")
    if any(char in hostpart for char in (" ", "\t")):
        raise LlmError("URL: пробел в хосте")

    port = None
    if hostpart.startswith("["):
        end = hostpart.find("]")
        if end < 0:
            raise LlmError("URL: незакрытая скобка IPv6")
        host = hostpart[1:end]
        tail = hostpart[end + 1:]
        if tail:
            if not tail.startswith(":"):
                raise LlmError("URL: лишние символы после IPv6")
            port = tail[1:]
    else:
        if hostpart.count(":") > 1:
            raise LlmError("URL: лишние двоеточия")
        if ":" in hostpart:
            host, port = hostpart.split(":", 1)
        else:
            host = hostpart
    if not host:
        raise LlmError("URL без хоста")
    if port:
        try:
            port = int(port)
        except ValueError:
            raise LlmError("URL: порт не число")
        if port < 1 or port > 65535:
            raise LlmError("URL: порт вне 1…65535")
    else:
        port = 443 if scheme == "https" else 80

    path = path.rstrip("/")
    if any(char in path for char in (" ", "\t")):
        raise LlmError("URL: пробел в пути")
    if not path.endswith(ENDPOINT):
        path += ENDPOINT
    if not path.startswith("/"):
        path = "/" + path
    return host, port, path, scheme == "https"


def _network_error(exc):
    return str(exc).startswith("сеть:")


def _failure(exc):
    text = str(exc)
    if text.startswith("OpenAI:"):
        return text
    return "OpenAI: " + text


def _chunk(text):
    """`(delta, finish_reason)` из события `chat.completion.chunk`."""
    try:
        data = json.loads(text)
    except Exception:
        return {}, None
    if not isinstance(data, dict):
        return {}, None
    if data.get("error"):
        raise LlmError("OpenAI: " + (
            _error_text(text.encode("utf-8")) or "ошибка сервиса"))
    choices = data.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return {}, None
    return choices[0].get("delta") or {}, choices[0].get("finish_reason")


def _find_call(calls, numbers, index, ident):
    """Место вызова в `calls` или `None`, если это новый вызов."""
    for place in range(len(calls) - 1, -1, -1):
        known = calls[place].get("id")
        if ident and known and ident != known:
            continue
        if ident and ident == known or index in (None, numbers[place]):
            return place
    return None


def _merge_calls(calls, numbers, parts):
    """Собрать вызовы инструментов: аргументы приходят кусками.

    `numbers` - номера вызовов. Сервисы нумеруют их по-разному: с нуля,
    с единицы, все одинаково или никак, тогда вызов узнаётся по `id`.
    """
    for part in parts:
        index = part.get("index")
        ident = part.get("id")
        place = _find_call(calls, numbers, index, ident)
        if place is None:
            place = len(calls)
            numbers.append(index)
            calls.append({"type": "function",
                          "function": {"name": "", "arguments": ""}})
        call = calls[place]
        for name, value in part.items():
            if name == "function":
                for key, text in (value or {}).items():
                    if isinstance(text, str):
                        call["function"][key] = (
                            call["function"].get(key) or "") + text
            elif name != "index" and value:
                # Незнакомые поля сервис ждёт обратно как есть.
                call[name] = value


def _error_text(body):
    try:
        data = json.loads(body.decode("utf-8"))
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    error = data.get("error")
    if isinstance(error, dict):
        for name in ("message", "type", "code"):
            value = error.get(name)
            if isinstance(value, str) and value:
                return value
    for name in ("message", "error"):
        value = data.get(name)
        if isinstance(value, str) and value:
            return value
    return ""


class OpenAiEngine(Engine):
    """OpenAI-совместимый чат: `messages` → текст ответа."""

    name = "openai"
    version = "1"

    def __init__(self):
        Engine.__init__(self)
        self.model_name = None
        self.host = None
        self.port = None
        self.path = None
        self.secure = True
        self.max_tokens = DEFAULT_MAX_TOKENS
        self.temperature = DEFAULT_TEMPERATURE
        self.reasoning_effort = ""
        self.timeout = DEFAULT_TIMEOUT
        self.retries = 1
        self.retry_delay = DEFAULT_RETRY_DELAY
        self.calls = 0
        self.last_finish = None
        self.last_usage = None
        self._api_key = None
        self._config_error = None
        self._transport = http
        self._tools = []
        self._handlers = {}
        # Сколько мс заняло соединение для последнего ответа.
        self.connect_ms = 0

    def open(self, model=None, **options):
        self.last_error = None
        self._config_error = None
        self.calls = 0
        self.last_finish = None
        self.last_usage = None
        self._opened = True

        try:
            self.max_tokens = _integer(
                options.get("max_tokens", DEFAULT_MAX_TOKENS),
                "max_tokens", 1, MAX_TOKENS)
            self.temperature = _number(
                options.get("temperature", DEFAULT_TEMPERATURE),
                "temperature", 0, 2)
            self.timeout = _number(
                options.get("timeout", DEFAULT_TIMEOUT), "timeout", 1, 120)
            self.reasoning_effort = str(
                options.get("reasoning_effort") or "").strip()
            self.retries = _integer(
                options.get("retries", 1), "retries", 0, 5)
            self.retry_delay = _number(
                options.get("retry_delay", DEFAULT_RETRY_DELAY),
                "retry_delay", 0, 10)
            self._transport = options.get("transport") or http
            self._tools = []
            self._handlers = {}
            for definition, handler in options.get("tools") or []:
                name = definition.get("function", {}).get("name")
                if not name or not callable(handler):
                    raise LlmError("tools: нужны описание и обработчик")
                self._tools.append(definition)
                self._handlers[name] = handler
        except LlmError as exc:
            self._config_error = _failure(exc)
            return self

        key_file = options.get("key_file", DEFAULT_KEY_FILE)
        problems = []
        try:
            key = options.get("api_key")
            if key is None:
                key = _pick({}, "api_key", KEY_NAMES, key_file)
            self._api_key = _text(key, "api_key") if key else None
        except LlmError as exc:
            self._api_key = None
            problems.append(str(exc))
        if not self._api_key:
            problems.append("нет OAI_LLM_API")

        url = _pick(options, "url", URL_NAMES, key_file)
        if not url:
            problems.append("нет OAI_LLM_URL")
        else:
            try:
                self.host, self.port, self.path, self.secure = parse_url(url)
            except LlmError as exc:
                problems.append(str(exc))

        value = model if model is not None else _pick(
            options, "model", MODEL_NAMES, key_file)
        if not value:
            problems.append("нет OAI_LLM_MODEL")
        else:
            try:
                self.model_name = _text(value, "model")
            except LlmError as exc:
                problems.append(str(exc))

        if problems:
            self._config_error = "OpenAI: " + "; ".join(problems)
        return self

    def capabilities(self):
        return {
            "stream": True,
            "system": True,
            "tools": True,
        }

    def model(self):
        return self.model_name or ""

    def cache_tag(self):
        return "{}:{}:{}".format(self.name, self.version, self.model_name)

    def _payload(self, messages):
        payload = {
            "model": self.model_name,
            "messages": messages,
            "stream": False,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
        }
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        if self._tools:
            payload["tools"] = self._tools
        return payload

    def _answer(self, status, body):
        if status == 200:
            try:
                data = json.loads(body.decode("utf-8"))
            except Exception:
                raise LlmError("OpenAI: не разобрать ответ")
            if not isinstance(data, dict):
                raise LlmError("OpenAI: не разобрать ответ")
            choices = data.get("choices") or []
            if not choices:
                raise LlmError("OpenAI: в ответе нет choices")
            choice = choices[0]
            message = choice.get("message") or {}
            content = message.get("content")
            finish = choice.get("finish_reason")
            self.last_finish = finish
            self.last_usage = data.get("usage")
            calls = message.get("tool_calls") or []
            if not calls and (not isinstance(content, str) or not content.strip()):
                raise LlmError(
                    "OpenAI: пустой ответ (finish_reason={})".format(finish))
            return {
                "role": "assistant",
                "content": content or "",
                "tool_calls": calls,
            }
        detail = _error_text(body)
        hint = _ERROR_HINTS.get(status)
        if hint:
            message = "OpenAI: {} - {}".format(status, hint)
        else:
            message = "OpenAI: HTTP {}".format(status)
        if detail:
            message = "{}: {}".format(message, detail)
        raise LlmError(message)

    def _pause(self):
        if self.retry_delay > 0:
            time.sleep(self.retry_delay)

    def _run_calls(self, items, message):
        """Выполнить вызовы инструментов и дописать ответы в `items`."""
        items.append(message)
        for call in message["tool_calls"]:
            function = call.get("function") or {}
            name = function.get("name")
            try:
                arguments = json.loads(function.get("arguments") or "{}")
                result = self._handlers[name](**arguments)
                if not isinstance(result, str):
                    result = json.dumps(result, ensure_ascii=False)
            except Exception as exc:
                result = "Ошибка инструмента: {}".format(exc)
            items.append({
                "role": "tool",
                "tool_call_id": call.get("id"),
                "content": result,
            })

    def complete(self, messages):
        """Список сообщений → текст ответа (или текст ошибки)."""
        self._require_opened()
        self.last_error = None
        if self._config_error:
            self.last_error = self._config_error
            return self._config_error
        try:
            items = check_messages(messages)
            body = json.dumps(self._payload(items)).encode("utf-8")
            headers = {
                "Authorization": "Bearer " + self._api_key,
                "Content-Type": "application/json",
            }
            attempt = 0
            tool_rounds = 0
            while True:
                try:
                    status, _headers, payload = self._transport.post(
                        self.host, self.path, body, headers=headers,
                        timeout=self.timeout, secure=self.secure,
                        port=self.port)
                except LlmError as exc:
                    if attempt >= self.retries or not _network_error(exc):
                        raise
                    attempt += 1
                    self._pause()
                    continue
                if status >= 500 and attempt < self.retries:
                    attempt += 1
                    self._pause()
                    continue
                self.calls += 1
                message = self._answer(status, payload)
                calls = message["tool_calls"]
                if not calls:
                    return message["content"].strip()
                tool_rounds += 1
                if tool_rounds > 4:
                    raise LlmError("OpenAI: слишком много вызовов инструментов")
                self._run_calls(items, message)
                body = json.dumps(self._payload(items)).encode("utf-8")
        except LlmError as exc:
            self.last_error = _failure(exc)
            return self.last_error

    def stream(self, messages):
        """Список сообщений → куски текста (SSE) или текст ошибки.

        Инструменты вызываются по ходу: слова до вызова уже отданы.
        """
        self._require_opened()
        self.last_error = None
        self.connect_ms = 0
        if self._config_error:
            self.last_error = self._config_error
            yield self._config_error
            return
        spoken = False
        response = None
        try:
            items = check_messages(messages)
            headers = {
                "Authorization": "Bearer " + self._api_key,
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
            }
            attempt = 0
            tool_rounds = 0
            while True:
                payload = self._payload(items)
                payload["stream"] = True
                try:
                    response = self._transport.start(
                        self.host, self.path,
                        json.dumps(payload).encode("utf-8"),
                        headers=headers, timeout=self.timeout,
                        secure=self.secure, port=self.port)
                except LlmError as exc:
                    if attempt >= self.retries or not _network_error(exc):
                        raise
                    attempt += 1
                    self._pause()
                    continue
                if response.status >= 500 and attempt < self.retries:
                    response.close()
                    attempt += 1
                    self._pause()
                    continue
                if not tool_rounds:
                    self.connect_ms = getattr(response, "connect_ms", 0)
                self.calls += 1
                text = ""
                calls = []
                if (response.status != 200 or "json" in
                        response.headers.get("content-type", "")):
                    # Ошибка или сервис, который не умеет отвечать частями.
                    message = self._answer(
                        response.status, response.read_all())
                    text, calls = message["content"], message["tool_calls"]
                    if text:
                        spoken = True
                        yield text
                else:
                    reader = sse.SseReader(response)
                    finish = None
                    numbers = []
                    try:
                        while True:
                            event = reader.read_event()
                            if event is None or event["done"]:
                                break
                            delta, reason = _chunk(event["data"])
                            finish = reason or finish
                            _merge_calls(calls, numbers,
                                         delta.get("tool_calls") or [])
                            piece = delta.get("content")
                            if isinstance(piece, str) and piece:
                                text += piece
                                spoken = spoken or bool(piece.strip())
                                yield piece
                        if event is None and finish is None:
                            raise LlmError("ответ оборвался")
                    except LlmError as exc:
                        if (text or calls or attempt >= self.retries
                                or str(exc).startswith("OpenAI:")):
                            raise
                        # Связь пропала раньше первого слова.
                        response.close()
                        attempt += 1
                        self._pause()
                        continue
                    self.last_finish = finish
                    if not calls and not spoken:
                        raise LlmError(
                            "OpenAI: пустой ответ (finish_reason={})".format(
                                finish))
                response.close()
                if not calls:
                    return
                tool_rounds += 1
                if tool_rounds > 4:
                    raise LlmError(
                        "OpenAI: слишком много вызовов инструментов")
                if text:
                    yield " "
                self._run_calls(items, {
                    "role": "assistant", "content": text,
                    "tool_calls": calls})
        except LlmError as exc:
            self.last_error = _failure(exc)
            yield " Ответ оборвался." if spoken else self.last_error
        finally:
            if response is not None:
                response.close()
