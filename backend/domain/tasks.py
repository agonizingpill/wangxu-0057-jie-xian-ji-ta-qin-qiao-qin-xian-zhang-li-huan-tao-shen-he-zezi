"""Run asynchronous correlated response prediction."""
from core.errors import DomainError
from domain.predictions import run as predict


def run(conn,kind,payload):
    if kind=="fit_string_set":
        return predict(conn,payload["order"])
    raise DomainError(422,"Unknown string replacement job")
