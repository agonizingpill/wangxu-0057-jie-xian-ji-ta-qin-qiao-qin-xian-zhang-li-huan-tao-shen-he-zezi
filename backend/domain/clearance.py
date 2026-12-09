"""Release the instrument after actual paired response under an independent reviewer."""
from pydantic import BaseModel, Field

from core.errors import DomainError
from domain import bridge_book,orders,predictions


class Certificate(BaseModel):
    note: str = Field(pattern=bridge_book.Code)
    prediction: int = Field(gt=0)


def issue(conn,code,data,actor):
    order=orders.get(conn,code,lock=True)
    estimated=predictions.get(conn,data.prediction)
    observed=conn.execute("SELECT * FROM instrument_tunes WHERE order_code=%s ORDER BY id DESC LIMIT 1",(code,)).fetchone()
    if order["state"]!="installed" or estimated["order_code"]!=code:
        raise DomainError(409,"A current installed order and matching bench sheet are required")
    if observed is None or observed["by_tech"]==actor or order["order_owner"]==actor:
        raise DomainError(409,"Loan certificate needs independent actual tuning evidence")
    sample=estimated["prediction"]
    if abs(observed["tension"]-sample["tension"])>8 or abs(observed["action"]-sample["action"])>.24:
        raise DomainError(409,"Actual tuning differs from the joint bench estimate")
    conn.execute("UPDATE work_orders SET state='signed' WHERE code=%s",(code,))
    return conn.execute(
        "INSERT INTO loan_clearances(order_code,note,prediction,tune,witnessed_by) VALUES(%s,%s,%s,%s,%s) RETURNING *",
        (code,data.note,data.prediction,observed["id"],actor),
    ).fetchone()


def get(conn,code):
    row=conn.execute("SELECT * FROM loan_clearances WHERE order_code=%s",(code,)).fetchone()
    if row is None:
        raise DomainError(404,"Signed workshop clearance not found")
    return row
