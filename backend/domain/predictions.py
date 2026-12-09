"""Save scope-checked predictions tied to the selected guitar and sealed kit."""
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import bridge_book,history,orders,pls_model


def run(conn,order):
    pending=orders.get(conn,order,lock=True)
    if pending["state"]!="planned":
        raise DomainError(409,"Bench plan has already been consumed")
    guitar=bridge_book.guitar(conn,pending["instrument"])
    kit=bridge_book.kit(conn,pending["kit"])
    sample=history.load(conn,guitar["bridge_type"])
    prediction,digest=pls_model.infer({**kit,**guitar},sample)
    return conn.execute(
        "INSERT INTO fit_predictions(order_code,prediction,corpus_hash) VALUES(%s,%s,%s) RETURNING *",
        (order,Jsonb(prediction),digest),
    ).fetchone()


def get(conn,ident):
    row=conn.execute("SELECT * FROM fit_predictions WHERE id=%s",(ident,)).fetchone()
    if row is None:
        raise DomainError(404,"String fit prediction not found")
    return row
