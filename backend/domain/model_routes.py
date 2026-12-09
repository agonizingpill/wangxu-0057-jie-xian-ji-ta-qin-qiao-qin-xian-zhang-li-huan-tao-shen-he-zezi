"""Submit fit predictions and add/query raw workbench history."""
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from core.access import allow
from core.db import transaction
from core.jobs import enqueue
from domain import history, orders, predictions
from domain.bridge_book import Bridge

router=APIRouter(tags=["Bench PLS regression"])


@router.post("/histories",status_code=201)
def reference(body:history.Sample,_actor=Depends(allow("admin"))):
    with transaction() as conn:
        return history.add(conn,body)


@router.get("/histories")
def list_histories(
    bridge_type: Bridge | None = None,
    since: datetime | None = Query(default=None, description="只返回该时刻之后登记的读数"),
    until: datetime | None = Query(default=None, description="只返回该时刻之前登记的读数"),
    limit: int = Query(default=500, ge=1, le=5000),
    _actor=Depends(allow()),
):
    """回查台架读数及其登记时间，支撑估值窗口审计。"""
    clauses = []
    args: list = []
    if bridge_type is not None:
        clauses.append("bridge_type=%s")
        args.append(bridge_type)
    if since is not None:
        clauses.append("measured_at >= %s")
        args.append(since)
    if until is not None:
        clauses.append("measured_at <= %s")
        args.append(until)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    args.append(limit)
    with transaction() as conn:
        return conn.execute(
            f"SELECT * FROM bench_histories{where} ORDER BY measured_at DESC, code DESC LIMIT %s",
            args,
        ).fetchall()


@router.post("/orders/{code}/predict",status_code=202)
def predict(code:str,_actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        orders.get(conn,code)
        return enqueue(conn,"fit_string_set",{"order":code})


@router.get("/predictions/{ident}")
def get(ident:int,_actor=Depends(allow())):
    with transaction() as conn:
        return predictions.get(conn,ident)


@router.get("/orders/{code}/prediction")
def order_prediction(code:str,_actor=Depends(allow())):
    """回查某张单当前估值快照：含窗口起止时间、样本编号与异常剔除记录。"""
    with transaction() as conn:
        orders.get(conn,code)
        return predictions.for_order(conn,code)


@router.get("/orders/{code}/estimate")
def order_estimate(code:str,_actor=Depends(allow())):
    """``/prediction`` 的语义别名。"""
    with transaction() as conn:
        orders.get(conn,code)
        return predictions.for_order(conn,code)
