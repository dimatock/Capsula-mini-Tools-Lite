"""Запросы к Яндекс Музыке.

Официального API нет: адреса и подпись взяты из открытых клиентов
(`capsula-rs`, `yandex-music-api`) и могут измениться без
предупреждения. Токен уходит только на `api.music.yandex.net`.
"""

import hashlib
import json
import time
from binascii import b2a_base64, hexlify

from micro_yawave.errors import (
    AUTH, NETWORK, REGION, RIGHTS, SERVICE, YawaveError)

HOST = "api.music.yandex.net"
SEED = "user:onyourwave"
CLIENT = "YandexMusicDesktopAppWindows/5.95.0"
SIGN_KEY = b"kzqU4XhfCaY6B6JTHODeq5"
LINK_SALT = "XGRlBW9FXlekgbPrRHuSiA"
TIMEOUT = 8.0
MAX_BODY = 2 * 1024 * 1024
# Команда плееру - одна UDP-датаграмма до 1024 байт.
MAX_URL = 1000


def quote(text):
    """Percent-кодировать всё, кроме букв, цифр и `-._~`."""
    result = []
    for byte in str(text).encode("utf-8"):
        char = chr(byte)
        if ("A" <= char <= "Z" or "a" <= char <= "z"
                or "0" <= char <= "9" or char in "-._~"):
            result.append(char)
        else:
            result.append("%{:02X}".format(byte))
    return "".join(result)


def hmac_sha256(key, message):
    """HMAC-SHA256: модуля `hmac` в MicroPython нет."""
    if len(key) > 64:
        key = hashlib.sha256(key).digest()
    key = key + b"\x00" * (64 - len(key))
    inner = hashlib.sha256(bytes(byte ^ 0x36 for byte in key) + message)
    return hashlib.sha256(
        bytes(byte ^ 0x5C for byte in key) + inner.digest()).digest()


def file_info_path(track_id, now):
    """Подписанный запрос прямой ссылки на MP3."""
    text = "{}{}hqmp3raw".format(int(now), track_id)
    sign = b2a_base64(hmac_sha256(SIGN_KEY, text.encode("utf-8")))
    sign = sign.decode().strip().rstrip("=")
    return ("/resources/v2/file-info?ts={}&trackId={}&quality=hq&codecs=mp3"
            "&transports=raw&sign={}").format(
                int(now), quote(track_id), quote(sign))


def _good_url(url):
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    if len(url) > MAX_URL:
        return False
    for char in url:
        if ord(char) <= 32 or ord(char) >= 127:
            return False
    return True


def direct_url(info):
    """Ссылка из ответа file-info; зашифрованный файл не подходит."""
    if not isinstance(info, dict) or info.get("transport") == "encraw":
        return None
    for url in [info.get("url")] + list(info.get("urls") or []):
        if _good_url(url):
            return url
    return None


def _tag(text, name):
    start = text.find("<" + name + ">")
    end = text.find("</" + name + ">")
    if start < 0 or end < start:
        return ""
    return text[start + len(name) + 2:end].strip()


def signed_url(xml):
    """Ссылка старого образца из XML `download-info`."""
    host, path = _tag(xml, "host"), _tag(xml, "path")
    stamp, secret = _tag(xml, "ts"), _tag(xml, "s")
    if not host or not path.startswith("/") or not stamp:
        return None
    digest = hashlib.md5(
        (LINK_SALT + path[1:] + secret).encode("utf-8")).digest()
    url = "https://{}/get-mp3/{}/{}{}".format(
        host, hexlify(digest).decode(), stamp, path)
    return url if _good_url(url) else None


def parse_track(track, batch=None):
    """Нужные поля трека или `None`, если играть его нельзя."""
    if not isinstance(track, dict) or track.get("available") is False:
        return None
    ident = str(track.get("id") or "").split(":")[0]
    title = str(track.get("title") or "").strip()
    if not ident or not title:
        return None
    albums = track.get("albums") or []
    album = (albums[0] or {}).get("id") if albums else None
    names = [str((item or {}).get("name") or "").strip()
             for item in (track.get("artists") or [])[:2]]
    return {
        "id": ident,
        "key": "{}:{}".format(ident, album) if album else ident,
        "title": title,
        "artist": ", ".join(name for name in names if name),
        "seconds": int(track.get("durationMs") or 0) // 1000,
        "batch": batch,
    }


class Api:
    """Клиент одного аккаунта; каждый запрос - отдельное соединение."""

    def __init__(self, token, transport=None, clock=None, timeout=TIMEOUT):
        if transport is None:
            from micro_llm.net import http as transport
        self._headers = {
            "Authorization": "OAuth " + token,
            "X-Yandex-Music-Client": CLIENT,
        }
        self._http = transport
        self._clock = clock or time.time
        self._timeout = timeout
        self._uid = None

    def _request(self, call, host, path, *args, **options):
        """Вернуть `(код, тело)`; любой обрыв - ошибка сети."""
        try:
            status, _, body = call(
                host, path, *args, timeout=self._timeout, limit=MAX_BODY,
                **options)
        except Exception as exc:
            raise YawaveError(str(exc), NETWORK)
        if status == 401:
            raise YawaveError("Яндекс не принял токен", AUTH)
        if status == 451:
            raise YawaveError("недоступно в этой стране", REGION)
        if status == 429 or status >= 500:
            raise YawaveError("HTTP {}".format(status), NETWORK)
        return status, body

    @staticmethod
    def _result(body):
        try:
            data = json.loads(body.decode("utf-8"))
        except ValueError:
            raise YawaveError("ответ не JSON", SERVICE)
        if isinstance(data, dict) and data.get("result") is not None:
            return data["result"]
        return data

    def _get(self, path):
        return self._request(
            self._http.get, HOST, path, headers=self._headers)

    def tracks(self, session, played, feedback=(), seed=SEED):
        """Следующая порция волны; `session=None` - начать новую.

        `seed` - от чего отталкиваться: `user:onyourwave` или
        `track:<id>` для похожего на один трек.

        Возвращает `(session, треки)`. `(None, [])` - сессия на стороне
        Яндекса закончилась, нужна новая.
        """
        body = {"queue": list(played)}
        if session:
            path = "/rotor/session/{}/tracks".format(quote(session))
            if feedback:
                body["feedbacks"] = list(feedback)
        else:
            path = "/rotor/session/new"
            body["seeds"] = [seed]
            body["includeTracksInResponse"] = True
        headers = dict(self._headers)
        headers["Content-Type"] = "application/json"
        status, answer = self._request(
            self._http.post, HOST, path, json.dumps(body).encode("utf-8"),
            headers=headers)
        if session and status in (404, 410):
            return None, []
        if status == 403:
            raise YawaveError("доступ к волне закрыт", AUTH)
        if status != 200:
            raise YawaveError("волна: HTTP {}".format(status), SERVICE)
        data = self._result(answer)
        if not isinstance(data, dict):
            raise YawaveError("волна: неверный ответ", SERVICE)
        if data.get("unknownSession"):
            return None, []
        tracks = [parse_track((entry or {}).get("track"), data.get("batchId"))
                  for entry in data.get("sequence") or []]
        tracks = [track for track in tracks if track]
        if data.get("terminated"):
            return None, tracks
        return data.get("radioSessionId") or session, tracks

    def search(self, text):
        """Треки по названию или исполнителю, лучшие - первыми.

        Опечатки распознавания исправляет сам Яндекс.
        """
        status, body = self._get(
            "/search?type=track&page=0&nocorrect=false&text=" + quote(text))
        if status == 403:
            raise YawaveError("поиск закрыт", AUTH)
        data = self._result(body) if status == 200 else None
        if not isinstance(data, dict):
            raise YawaveError("поиск: HTTP {}".format(status), SERVICE)
        found = (data.get("tracks") or {}).get("results") or []
        tracks = [parse_track(item) for item in found]
        return [track for track in tracks if track]

    def _user(self):
        """Номер аккаунта: без него отметку не поставить."""
        if self._uid is None:
            status, body = self._get("/account/status")
            if status == 403:
                raise YawaveError("аккаунт закрыт", AUTH)
            data = self._result(body) if status == 200 else None
            account = data.get("account") if isinstance(data, dict) else None
            uid = account.get("uid") if isinstance(account, dict) else None
            if not uid:
                raise YawaveError("аккаунт: HTTP {}".format(status), SERVICE)
            self._uid = str(uid)
        return self._uid

    def mark(self, key, dislike=False, remove=False):
        """Поставить или снять лайк либо дизлайк.

        Лайк снимает дизлайк с того же трека и наоборот.
        """
        path = "/users/{}/{}/tracks/{}".format(
            quote(self._user()), "dislikes" if dislike else "likes",
            "remove" if remove else "add-multiple")
        headers = dict(self._headers)
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        status, body = self._request(
            self._http.post, HOST, path,
            ("track-ids=" + quote(key)).encode("utf-8"), headers=headers)
        if status == 403:
            # Вход до появления лайков давал право только читать.
            raise YawaveError("нет права ставить лайки", AUTH)
        data = self._result(body) if status == 200 else None
        if not isinstance(data, dict) or "revision" not in data:
            raise YawaveError("отметка: HTTP {}".format(status), SERVICE)

    def link(self, track_id):
        """Временная ссылка на MP3; живёт недолго, заранее не брать."""
        status, body = self._get(file_info_path(track_id, self._clock()))
        if status == 200:
            url = direct_url(self._result(body))
            if url:
                return url
        # Запасной путь: ему не нужны верные часы на колонке.
        status, body = self._get(
            "/tracks/{}/download-info".format(quote(track_id)))
        if status == 403:
            raise YawaveError("трек не отдают", RIGHTS)
        variants = self._result(body) if status == 200 else None
        if not isinstance(variants, list):
            raise YawaveError("ссылка: HTTP {}".format(status), SERVICE)
        variants = [item for item in variants
                    if item.get("codec") == "mp3" and not item.get("preview")]
        if not variants:
            raise YawaveError("доступен только отрывок", RIGHTS)
        variants.sort(key=lambda item: -(item.get("bitrateInKbps") or 0))
        address = str(variants[0].get("downloadInfoUrl") or "")
        if not address.startswith("https://"):
            raise YawaveError("ссылка: неверный адрес", SERVICE)
        host, _, path = address[8:].partition("/")
        # Токен этому серверу не нужен и не отправляется.
        status, body = self._request(self._http.get, host, "/" + path)
        url = signed_url(body.decode("utf-8")) if status == 200 else None
        if not url:
            raise YawaveError("ссылка: неверный ответ", SERVICE)
        return url
