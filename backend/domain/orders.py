"""Reserve exactly one compatible sealed string pack for a workshop order."""
from pydantic import BaseModel, Field

from core.errors import DomainError
from domain import bridge_book


class Order(BaseModel):
    code: str = Field(pattern=bridge_book.Code)
    instrument: str = Field(pattern=bridge_book.Code)
    kit: str = Field(pattern=bridge_book.Code)


def get(conn,code,*,lock=False):
    row=conn.execute("SELECT * FROM work_orders WHERE code=%s"+(" FOR UPDATE" if lock else ""),(code,)).fetchone()
    if row is None:
        raise DomainError(404,"Workshop order not found")
    return row


def reserve(conn,request,actor):
    instrument=bridge_book.guitar(conn,request.instrument,lock=True)
    kit=bridge_book.kit(conn,request.kit,lock=True)
    if kit["bridge_type"]!=instrument["bridge_type"] or kit["state"]!="sealed":
        raise DomainError(409,"A sealed and compatible string kit is required")
    row=conn.execute(
        "INSERT INTO work_orders(code,instrument,kit,order_owner) VALUES(%s,%s,%s,%s) RETURNING *",
        (request.code,request.instrument,request.kit,actor),
    ).fetchone()
    conn.execute("UPDATE sets SET state='reserved' WHERE code=%s",(request.kit,))
    return row


def abort(conn,code):
    item=get(conn,code,lock=True)
    if item["state"]!="planned":
        raise DomainError(409,"Only uninstalled work may release the sealed pack")
    bridge_book.kit(conn,item["kit"],lock=True)
    conn.execute("UPDATE sets SET state='sealed' WHERE code=%s",(item["kit"],))
    return conn.execute("UPDATE work_orders SET state='aborted' WHERE code=%s RETURNING *",(code,)).fetchone()
