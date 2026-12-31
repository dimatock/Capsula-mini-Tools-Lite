"""Ошибки micro_yawave: `kind` решает, что скажет колонка."""

CONFIG = "config"       # вход ещё не выполнен
AUTH = "auth"           # Яндекс не принял токен
RIGHTS = "rights"       # трек не отдают: нет подписки
REGION = "region"       # в этой стране сервис не отвечает
NETWORK = "network"     # нет связи
SERVICE = "service"     # непонятный ответ


class YawaveError(Exception):
    """Волна недоступна."""

    def __init__(self, message, kind=SERVICE):
        super().__init__(message)
        self.kind = kind
