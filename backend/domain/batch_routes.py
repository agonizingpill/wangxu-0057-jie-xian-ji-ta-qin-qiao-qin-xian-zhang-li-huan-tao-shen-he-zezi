"""Create, inspect and resume checkpointed estimate batches."""
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from core.access import allow
from core.db import transaction
from domain import batches
from domain.bridge_book import Code

router = APIRouter(tags=["Estimate batches"])

OrderCode = Annotated[str, Field(pattern=Code)]


class BatchCreate(BaseModel):
    # 缺省：全部 state='planned' 且尚无估值单的换套单（演示/验收中的 240 张）
    order_codes: list[OrderCode] | None = Field(default=None, max_length=5000)
    # 兼容不同调用习惯的字段名
    codes: list[OrderCode] | None = Field(default=None, max_length=5000)
    orders: list[OrderCode] | None = Field(default=None, max_length=5000)
    recent_days: int = Field(default=15, ge=1, le=365)
    min_rows: int = Field(default=20, ge=5, le=500)
    # 只处理前 N 项，用于模拟中断/分批；其余项保持 pending，可 resume 原批
    limit: int | None = Field(default=None, ge=1, le=10000)

    def target_codes(self) -> list[str] | None:
        for value in (self.order_codes, self.codes, self.orders):
            if value:
                return list(dict.fromkeys(value))
        return None


class BatchResume(BaseModel):
    limit: int | None = Field(default=None, ge=1, le=10000)


@router.post("/estimate-batches", status_code=201)
def create_batch(body: BatchCreate | None = None, actor=Depends(allow("operator", "admin"))):
    body = body or BatchCreate()
    with transaction() as conn:
        return batches.create_and_run(
            conn,
            codes=body.target_codes(),
            recent_days=body.recent_days,
            min_rows=body.min_rows,
            actor=actor["username"],
            limit=body.limit,
        )


def _create_batch(body: BatchCreate | None, actor: dict):
    body = body or BatchCreate()
    with transaction() as conn:
        return batches.create_and_run(
            conn,
            codes=body.target_codes(),
            recent_days=body.recent_days,
            min_rows=body.min_rows,
            actor=actor["username"],
            limit=body.limit,
        )


# 动作式别名，便于既有调用方按订单/估值资源语义发起整批估算
@router.post("/orders/batch-predict", status_code=201)
def batch_predict_alias(body: BatchCreate | None = None,
                        actor=Depends(allow("operator", "admin"))):
    return _create_batch(body, actor)


@router.post("/orders/predict-batch", status_code=201)
def predict_batch_alias(body: BatchCreate | None = None,
                        actor=Depends(allow("operator", "admin"))):
    return _create_batch(body, actor)


@router.post("/predictions/batch", status_code=201)
def predictions_batch_alias(body: BatchCreate | None = None,
                             actor=Depends(allow("operator", "admin"))):
    return _create_batch(body, actor)


@router.get("/estimate-batches")
def list_batches(limit: int = 50, _actor=Depends(allow())):
    with transaction() as conn:
        return batches.list_batches(conn, limit=limit)


@router.get("/estimate-batches/{batch_id}")
def batch_detail(batch_id: int, _actor=Depends(allow())):
    with transaction() as conn:
        return batches.build_summary(conn, batch_id)


@router.post("/estimate-batches/{batch_id}/resume")
def resume_batch(batch_id: int, body: BatchResume | None = None,
                 actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        batches.get_batch(conn, batch_id)
        return batches.run_batch(conn, batch_id, limit=body.limit if body else None)


@router.post("/estimate-batches/{batch_id}/retry")
def retry_batch(batch_id: int, body: BatchResume | None = None,
               actor=Depends(allow("operator", "admin"))):
    # “重试同一批”：与 resume 同一入口，已成功项不重复出估值
    with transaction() as conn:
        batches.get_batch(conn, batch_id)
        return batches.run_batch(conn, batch_id, limit=body.limit if body else None)
