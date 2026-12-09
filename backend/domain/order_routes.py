"""Open or close compatible string pack allocations."""
from fastapi import APIRouter, Depends
from core.access import allow
from core.db import transaction
from domain import orders

router=APIRouter(prefix="/orders",tags=["String-change orders"])


@router.post("",status_code=201)
def reserve(body:orders.Order,actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return orders.reserve(conn,body,actor["username"])


@router.get("/{code}")
def detail(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return orders.get(conn,code)


@router.post("/{code}/abort")
def abort(code:str,_actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return orders.abort(conn,code)
