"""Submit fit predictions and add raw workbench history."""
from fastapi import APIRouter, Depends
from core.access import allow
from core.db import transaction
from core.jobs import enqueue
from domain import history,orders,predictions

router=APIRouter(tags=["Bench PLS regression"])


@router.post("/histories",status_code=201)
def reference(body:history.Sample,_actor=Depends(allow("admin"))):
    with transaction() as conn:
        return history.add(conn,body)


@router.post("/orders/{code}/predict",status_code=202)
def predict(code:str,_actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        orders.get(conn,code)
        return enqueue(conn,"fit_string_set",{"order":code})


@router.get("/predictions/{ident}")
def get(ident:int,_actor=Depends(allow())):
    with transaction() as conn:
        return predictions.get(conn,ident)
