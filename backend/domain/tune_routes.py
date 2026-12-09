"""Bind installation, physical tuning and return-to-loan clearance."""
from fastapi import APIRouter, Depends
from core.access import allow
from core.db import transaction
from domain import clearance,installation

router=APIRouter(prefix="/orders",tags=["Real tuning and release"])


@router.post("/{code}/install")
def install(code:str,body:installation.Install,_actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return installation.install(conn,code,body)


@router.post("/{code}/tunes",status_code=201)
def tuning(code:str,body:installation.Sample,actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return installation.record(conn,code,body,actor["username"])


@router.post("/{code}/certificate",status_code=201)
def issue(code:str,body:clearance.Certificate,actor=Depends(allow("admin"))):
    with transaction() as conn:
        return clearance.issue(conn,code,body,actor["username"])


@router.get("/{code}/certificate")
def certificate(code:str,_actor=Depends(allow())):
    with transaction() as conn:
        return clearance.get(conn,code)
