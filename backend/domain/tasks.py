"""Run asynchronous correlated response prediction and estimate batches."""
from core.errors import DomainError
from domain import batches
from domain.predictions import run as predict


def run(conn,kind,payload):
    if kind=="fit_string_set":
        return predict(conn,payload["order"])
    if kind=="estimate_batch":
        return batches.run_job(conn,payload)
    raise DomainError(422,"Unknown string replacement job")
