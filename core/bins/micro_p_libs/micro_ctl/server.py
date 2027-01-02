"""HTTP-сервер установки capsulactl: `http://<адрес колонки>:8090/`.

Отдаёт только файлы из `FILES`. Пароля у него нет, поэтому ни звук с
микрофона, ни управление колонкой сюда добавлять нельзя: они идут по SSH
и ADB.
"""

import gc
import socket

PORT = 8090
WEB = "/home/microp/micro_ctl/web"
FILES = {
    "/install.sh": "install.sh",
    "/capsulactl": "capsulactl",
}
HOST_CHARS = ("abcdefghijklmnopqrstuvwxyz"
              "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-")
MAX_REQUEST = 2048
MAX_READS = 8
TIMEOUT = 2


def host_name(request):
    """Адрес колонки, по которому пришёл компьютер, или `None`.

    Он попадает в скрипт установки, поэтому лишние символы недопустимы.
    """
    for line in request.split("\r\n")[1:]:
        name, _colon, value = line.partition(":")
        if name.strip().lower() != "host":
            continue
        host = value.strip().split(":")[0]
        if not host or host[0] == "-":
            return None
        for char in host:
            if char not in HOST_CHARS:
                return None
        return host
    return None


def respond(request, web=WEB):
    """Ответ на запрос: `(статус, тело)`."""
    parts = request.split("\r\n", 1)[0].split(" ")
    if len(parts) != 3 or parts[0] != "GET":
        return "405 Method Not Allowed", "Только GET\n"
    host = host_name(request)
    if host is None:
        return "400 Bad Request", "Неверный заголовок Host\n"
    path = parts[1].split("?", 1)[0]
    if path == "/":
        return "200 OK", (
            "Установка capsulactl:\n\n"
            "  curl -fsSL http://{}:{}/install.sh | bash\n".format(
                host, PORT))
    if path not in FILES:
        return "404 Not Found", "Нет такой страницы\n"
    with open(web + "/" + FILES[path], "r") as handle:
        text = handle.read()
    return "200 OK", text.replace("@HOST@", host).replace(
        "@PORT@", str(PORT))


def _receive(connection):
    data = b""
    for _index in range(MAX_READS):
        piece = connection.recv(512)
        if not piece:
            break
        data += piece
        if b"\r\n\r\n" in data or len(data) >= MAX_REQUEST:
            break
    return data.decode()


def handle(connection, web=WEB):
    connection.settimeout(TIMEOUT)
    status, text = respond(_receive(connection), web)
    body = text.encode()
    data = ("HTTP/1.0 {}\r\nContent-Type: text/plain; charset=utf-8\r\n"
            "Content-Length: {}\r\nConnection: close\r\n\r\n".format(
                status, len(body))).encode() + body
    sent = 0
    while sent < len(data):
        sent += connection.send(data[sent:sent + 1024])


def listen(host="0.0.0.0", port=PORT):
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(socket.getaddrinfo(host, port)[0][-1])
    server.listen(2)
    return server


def main():
    server = listen()
    while True:
        connection, _address = server.accept()
        try:
            handle(connection)
        except Exception as exc:
            # Один неудачный запрос не должен останавливать сервер.
            print("micro_ctl:", exc)
        finally:
            connection.close()
        gc.collect()


if __name__ == "__main__":
    main()
