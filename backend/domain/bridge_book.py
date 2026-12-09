"""Register each instrument and each physically sealed string pack."""
from typing import Literal

from pydantic import BaseModel, Field

from core.errors import DomainError

Code = r"^[A-Z0-9-]{3,28}$"
Bridge = Literal["fixed","floating"]


class Guitar(BaseModel):
    code: str = Field(pattern=Code)
    scale_mm: int = Field(ge=500,le=750)
    bridge_type: Bridge
    baseline_action: float = Field(ge=.5,le=6,allow_inf_nan=False)


class Kit(BaseModel):
    code: str = Field(pattern=Code)
    package_ref: str = Field(pattern=Code)
    gauge_index: float = Field(ge=5,le=25,allow_inf_nan=False)
    alloy_index: float = Field(ge=0,le=1,allow_inf_nan=False)
    bridge_type: Bridge


def guitar(conn,code,*,lock=False):
    row=conn.execute("SELECT * FROM instruments WHERE code=%s"+(" FOR UPDATE" if lock else ""),(code,)).fetchone()
    if row is None:
        raise DomainError(404,"Workshop instrument not found")
    return row


def kit(conn,code,*,lock=False):
    row=conn.execute("SELECT * FROM sets WHERE code=%s"+(" FOR UPDATE" if lock else ""),(code,)).fetchone()
    if row is None:
        raise DomainError(404,"String pack not found")
    return row


def register(conn,item):
    return conn.execute("INSERT INTO instruments VALUES(%s,%s,%s,%s) RETURNING *",
                        (item.code,item.scale_mm,item.bridge_type,item.baseline_action)).fetchone()


def inventory(conn,item):
    return conn.execute(
        "INSERT INTO sets(code,package_ref,gauge_index,alloy_index,bridge_type) VALUES(%s,%s,%s,%s,%s) RETURNING *",
        (item.code,item.package_ref,item.gauge_index,item.alloy_index,item.bridge_type),
    ).fetchone()
