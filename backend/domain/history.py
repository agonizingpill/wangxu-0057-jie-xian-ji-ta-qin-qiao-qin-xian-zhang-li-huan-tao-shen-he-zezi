"""Measured bench histories for a known bridge class."""
from pydantic import BaseModel, Field

from domain.bridge_book import Bridge, Code

INPUTS=("scale_mm","gauge_index","alloy_index","baseline_action")
OUTPUTS=("tension","action")


class Sample(BaseModel):
    code: str = Field(pattern=Code)
    bridge_type: Bridge
    scale_mm: int = Field(ge=500,le=750)
    gauge_index: float = Field(ge=5,le=25,allow_inf_nan=False)
    alloy_index: float = Field(ge=0,le=1,allow_inf_nan=False)
    baseline_action: float = Field(ge=.5,le=6,allow_inf_nan=False)
    tension: float = Field(gt=0,le=1200,allow_inf_nan=False)
    action: float = Field(gt=0,le=10,allow_inf_nan=False)


def add(conn,item):
    args=[item.code,item.bridge_type,*[getattr(item,k) for k in (*INPUTS,*OUTPUTS)]]
    return conn.execute("INSERT INTO bench_histories VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",args).fetchone()


def load(conn,bridge):
    return conn.execute("SELECT * FROM bench_histories WHERE bridge_type=%s ORDER BY code",(bridge,)).fetchall()
