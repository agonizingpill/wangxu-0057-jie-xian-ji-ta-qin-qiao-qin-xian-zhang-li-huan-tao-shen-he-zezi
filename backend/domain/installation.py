"""Install a pack once and keep every actual follow-up tuning measurement."""
from pydantic import BaseModel, Field

from core.errors import DomainError
from domain import bridge_book,orders,predictions


class Install(BaseModel):
    package_ref: str = Field(pattern=bridge_book.Code)
    prediction: int = Field(gt=0)


class Sample(BaseModel):
    tuning_tag: str = Field(pattern=bridge_book.Code)
    tension: float = Field(gt=0,le=1200,allow_inf_nan=False)
    action: float = Field(gt=0,le=10,allow_inf_nan=False)


def install(conn,code,body):
    order=orders.get(conn,code,lock=True)
    kit=bridge_book.kit(conn,order["kit"],lock=True)
    evidence=predictions.get(conn,body.prediction)
    if order["state"]!="planned" or evidence["order_code"]!=code or kit["package_ref"]!=body.package_ref:
        raise DomainError(409,"Model sheet and physical pack must both be bound to this pending order")
    conn.execute("UPDATE sets SET state='installed' WHERE code=%s",(order["kit"],))
    return conn.execute("UPDATE work_orders SET state='installed' WHERE code=%s RETURNING *",(code,)).fetchone()


def record(conn,code,body,actor):
    row=orders.get(conn,code,lock=True)
    if row["state"]!="installed":
        raise DomainError(409,"Actual tuning needs an installed, unsigned pack")
    return conn.execute(
        "INSERT INTO instrument_tunes(order_code,tuning_tag,tension,action,by_tech) VALUES(%s,%s,%s,%s,%s) RETURNING *",
        (code,body.tuning_tag,body.tension,body.action,actor),
    ).fetchone()
