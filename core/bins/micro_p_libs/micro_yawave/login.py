"""Вход в Яндекс Музыку с колонки.

```sh
cd /home/microp
micropython -m micro_yawave.login          # войти
micropython -m micro_yawave.login check    # проверить вход
```

Колонка показывает короткий код, его вводят на странице Яндекса с
телефона. Токен получает сама колонка: на экран и в журнал он не
попадает и лежит в файле, который читает только владелец.
"""

import json
import os
import sys
import time

from micro_yawave.api import Api, quote
from micro_yawave.errors import CONFIG, NETWORK, SERVICE, YawaveError
from micro_yawave.wave import Wave

TOKEN_FILE = "/home/yandex_music_token"
HOST = "oauth.yandex.ru"
# Общеизвестные данные приложения «Яндекс Музыка», а не чей-то секрет.
CLIENT_ID = "23cabbbdc6cd418abb4b39c32c41195d"
CLIENT_SECRET = "53bc75238f0c4d08a118e51fe9203300"
# Запись нужна для лайков.
SCOPE = "music:read music:write"


def read_token(path=TOKEN_FILE):
    """Сохранённый токен; нет или испорчен - ошибка `config`."""
    try:
        with open(path) as handle:
            token = handle.read(8192).strip()
    except OSError:
        raise YawaveError("вход не выполнен", CONFIG)
    if not token:
        raise YawaveError("вход не выполнен", CONFIG)
    for char in token:
        if ord(char) <= 32 or ord(char) >= 127:
            raise YawaveError("файл токена испорчен", CONFIG)
    return token


def save_token(token, path=TOKEN_FILE):
    """Записать токен так, чтобы его не прочитал никто другой."""
    temp = path + ".tmp"
    with open(temp, "w"):
        pass
    if os.system("chmod 600 '{}'".format(temp)):
        os.remove(temp)
        raise YawaveError("не удалось закрыть доступ к файлу токена")
    with open(temp, "w") as handle:
        handle.write(token)
    os.rename(temp, path)


def _post(transport, path, fields):
    body = "&".join("{}={}".format(name, quote(value))
                    for name, value in fields)
    try:
        status, _, answer = transport.post(
            HOST, path, body.encode("utf-8"),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=10.0)
    except Exception as exc:
        raise YawaveError(str(exc), NETWORK)
    if status == 429 or status >= 500:
        raise YawaveError("HTTP {}".format(status), NETWORK)
    try:
        data = json.loads(answer.decode("utf-8"))
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise YawaveError("Яндекс прислал непонятный ответ", SERVICE)
    return data


def _number(value, default, low, high):
    try:
        return min(max(int(value), low), high)
    except (TypeError, ValueError):
        return default


def request_token(transport=None, sleep=time.sleep, show=print):
    """Показать код и дождаться подтверждения; вернуть токен."""
    if transport is None:
        from micro_llm.net import http as transport
    device = "".join("{:02x}".format(byte) for byte in os.urandom(8))
    data = _post(transport, "/device/code", (
        ("client_id", CLIENT_ID), ("device_id", device),
        ("device_name", "Capsula Mini"), ("scope", SCOPE)))
    code, user_code = data.get("device_code"), data.get("user_code")
    if not code or not user_code:
        raise YawaveError("Яндекс не выдал код", SERVICE)
    show("1. Откройте на телефоне https://{}/device".format(HOST))
    show("2. Введите код: {}".format(user_code))
    show("Жду подтверждения…")
    step = _number(data.get("interval"), 5, 5, 60)
    left = _number(data.get("expires_in"), 300, 60, 900)
    while left > 0:
        sleep(step)
        left -= step
        try:
            data = _post(transport, "/token", (
                ("grant_type", "device_code"), ("code", code),
                ("client_id", CLIENT_ID),
                ("client_secret", CLIENT_SECRET)))
        except YawaveError as exc:
            if exc.kind != NETWORK:
                raise
            continue
        if data.get("access_token"):
            return data["access_token"]
        if data.get("error") == "slow_down":
            step += 5
        elif data.get("error") != "authorization_pending":
            raise YawaveError("Яндекс отказал: {}".format(
                data.get("error") or "нет токена"), SERVICE)
    raise YawaveError("код устарел, запустите вход ещё раз", SERVICE)


def main(argv):
    try:
        if argv and argv[0] != "check":
            print("Неизвестная команда:", argv[0])
            return 2
        if not argv:
            save_token(request_token())
            print("Вход выполнен.")
        track = Wave(Api(read_token())).next()
    except YawaveError as exc:
        print("Не получилось: {} ({})".format(exc, exc.kind))
        return 1
    print("Волна работает, первый трек: {} - {}".format(
        track["artist"] or "?", track["title"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
