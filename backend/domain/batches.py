"""Checkpointed, resumable estimate batches for all orders missing a sheet.

设计要点（对应台架换套的现场约束）：

* 建批时固化本批订单与策略（近 15 天窗口、最少 20 条），批次号即“原批”；
* 每个订单项独立落库为 pending/succeeded/failed，预测快照唯一绑定订单；
* 同一桥型的近期窗口与 PLS 束只构建一次，240 单向量式打分，整批秒级完成；
* 分块提交形成检查点：中断后对同一批次调用 resume，只处理未完成项，
  已成功项复用既有 prediction，绝不重复出新估值；
* 已存在估值的订单（含已装琴/已归架）一律复用原快照。
"""
from datetime import datetime, timezone
import logging
import time

from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import history, pls_model

log = logging.getLogger(__name__)

BATCH_KIND = "fit_string_set"
CHUNK_SIZE = 50
DEFAULT_LIST_LIMIT = 50


def _iso(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _advisory_key(batch_id: int) -> int:
    return int(batch_id)  # 每批一把会话级锁，键空间与批次一一对应


def _acquire_lock(conn, batch_id: int) -> None:
    conn.execute("SELECT pg_advisory_lock(%s)", (_advisory_key(batch_id),))


def _release_lock(conn, batch_id: int) -> None:
    try:
        conn.execute("SELECT pg_advisory_unlock(%s)", (_advisory_key(batch_id),))
    except Exception:
        log.debug("advisory unlock failed for batch %s", batch_id, exc_info=True)


def get_batch(conn, batch_id: int):
    row = conn.execute(
        "SELECT * FROM estimate_batches WHERE id=%s", (batch_id,)
    ).fetchone()
    if row is None:
        raise DomainError(404, "Estimate batch not found")
    return row


def create_batch(conn, *, codes: list[str] | None = None,
                 recent_days: int = pls_model.DEFAULT_RECENT_DAYS,
                 min_rows: int = pls_model.MIN_REFERENCES,
                 actor: str | None = None):
    """Create the original batch and its frozen item list."""
    if codes is not None:
        if not codes:
            raise DomainError(422, "order_codes must contain at least one order")
        found = {
            row["code"]
            for row in conn.execute(
                "SELECT code FROM work_orders WHERE code = ANY(%s)", (codes,)
            ).fetchall()
        }
        missing = next((code for code in codes if code not in found), None)
        if missing is not None:
            raise DomainError(404, f"Workshop order not found: {missing}")
        target = list(codes)
        scope = {"mode": "explicit", "order_codes": target}
    else:
        rows = conn.execute(
            "SELECT o.code FROM work_orders o "
            "WHERE o.state='planned' "
            "AND NOT EXISTS (SELECT 1 FROM fit_predictions p WHERE p.order_code=o.code) "
            "ORDER BY o.code"
        ).fetchall()
        target = [row["code"] for row in rows]
        scope = {"mode": "planned_without_prediction"}

    batch = conn.execute(
        "INSERT INTO estimate_batches(kind, scope, policy, status, total, created_by) "
        "VALUES(%s,%s,%s,'queued',%s,%s) RETURNING *",
        (
            BATCH_KIND,
            Jsonb(scope),
            Jsonb({"recent_days": int(recent_days), "min_rows": int(min_rows),
                   "outlier_z": pls_model.OUTLIER_Z}),
            len(target),
            actor,
        ),
    ).fetchone()
    if target:
        with conn.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO estimate_batch_items(batch_id, order_code) "
                "VALUES(%s,%s) ON CONFLICT (batch_id, order_code) DO NOTHING",
                [(batch["id"], code) for code in target],
            )
    return batch


def list_batches(conn, limit: int = DEFAULT_LIST_LIMIT):
    rows = conn.execute(
        "SELECT b.*, "
        "COALESCE((SELECT count(*) FROM estimate_batch_items i WHERE i.batch_id=b.id AND i.status='succeeded'),0) AS succeeded, "
        "COALESCE((SELECT count(*) FROM estimate_batch_items i WHERE i.batch_id=b.id AND i.status='failed'),0) AS failed, "
        "COALESCE((SELECT count(*) FROM estimate_batch_items i WHERE i.batch_id=b.id AND i.status='pending'),0) AS pending "
        "FROM estimate_batches b ORDER BY b.id DESC LIMIT %s",
        (min(max(limit, 1), 200),),
    ).fetchall()
    return [_batch_list_item(row) for row in rows]


def _batch_list_item(row) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "status": row["status"],
        "total": row["total"],
        "succeeded": row["succeeded"],
        "failed": row["failed"],
        "pending": row["pending"],
        "elapsed_ms": row["elapsed_ms"],
        "created_by": row["created_by"],
        "created_at": _iso(row["created_at"]),
        "started_at": _iso(row["started_at"]),
        "finished_at": _iso(row["finished_at"]),
    }


def _load_pending_items(conn, batch_id: int, limit: int | None):
    rows = conn.execute(
        """
        SELECT bi.id AS item_id, bi.order_code, bi.status AS item_status,
               o.state AS order_state,
               i.scale_mm, i.baseline_action, i.bridge_type,
               k.gauge_index, k.alloy_index
        FROM estimate_batch_items bi
        JOIN work_orders o ON o.code = bi.order_code
        JOIN instruments i ON i.code = o.instrument
        JOIN sets k ON k.code = o.kit
        WHERE bi.batch_id = %s AND bi.status IN ('pending','failed')
        ORDER BY bi.id
        """,
        (batch_id,),
    ).fetchall()
    if limit is not None:
        if limit < 1:
            raise DomainError(422, "limit must be positive")
        rows = rows[:limit]
    return rows


def _record_failure(conn, item_id: int, error: str) -> None:
    conn.execute(
        "UPDATE estimate_batch_items SET status='failed', error=%s, "
        "attempts=attempts+1, updated_at=now() WHERE id=%s",
        (error[:500], item_id),
    )


def _item_record(item) -> dict:
    return {
        "scale_mm": item["scale_mm"],
        "gauge_index": item["gauge_index"],
        "alloy_index": item["alloy_index"],
        "baseline_action": item["baseline_action"],
        "bridge_type": item["bridge_type"],
    }


def _bundle_for(conn, bridge: str, cache: dict, recent_days: int,
                min_rows: int, as_of: datetime) -> pls_model.FitBundle:
    bundle = cache.get(bridge)
    if bundle is None:
        references = history.load(conn, bridge)
        bundle = pls_model.build_bundle(
            references, as_of=as_of, recent_days=recent_days, min_rows=min_rows
        )
        cache[bridge] = bundle
    return bundle


def _payload_for(bundle: pls_model.FitBundle, record: dict) -> dict:
    values = pls_model.predict_values(bundle, record)  # 范围越界在此抛 DomainError
    return {
        **values,
        "training_rows": len(bundle.rows),
        "latent_components": 3,
        "model_version": pls_model.MODEL_VERSION,
        "window": pls_model.window_payload(bundle),
    }


def _insert_predictions_bulk(conn, rows: list[tuple]) -> dict:
    """批量插入估值快照；rows 元素为 (item, payload, bundle, batch_id)。"""
    if not rows:
        return {}
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO fit_predictions("
            "order_code,prediction,corpus_hash,window_start,window_end,"
            "window_codes,excluded_codes,model_version,batch_id"
            ") VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            [
                (
                    item["order_code"],
                    Jsonb(payload),
                    bundle.digest,
                    bundle.window.started_at,
                    bundle.window.ended_at,
                    bundle.window.codes(),
                    [entry["code"] for entry in bundle.excluded],
                    pls_model.MODEL_VERSION,
                    batch_id,
                )
                for item, payload, bundle, batch_id in rows
            ],
        )
    codes = [row[0]["order_code"] for row in rows]
    return {
        row["order_code"]: row["id"]
        for row in conn.execute(
            "SELECT id, order_code FROM fit_predictions WHERE order_code = ANY(%s)",
            (codes,),
        ).fetchall()
    }


def _apply_item_updates(conn, updates: list[tuple]) -> None:
    """updates 元素为 (item_id, status, prediction_id, error)。"""
    if not updates:
        return
    params = [
        (status, prediction_id, error, item_id)
        for item_id, status, prediction_id, error in updates
    ]
    with conn.cursor() as cursor:
        cursor.executemany(
            "UPDATE estimate_batch_items SET status=%s, prediction_id=%s, error=%s, "
            "attempts=attempts+1, updated_at=now() WHERE id=%s",
            params,
        )


def _process_chunk_bulk(conn, chunk: list, cache: dict, *,
                        recent_days: int, min_rows: int,
                        as_of: datetime, batch_id: int) -> None:
    """一个检查点块的快速路径：共享模型、批量打分/插入/更新。"""
    codes = [item["order_code"] for item in chunk]
    existing = {
        row["order_code"]: row["id"]
        for row in conn.execute(
            "SELECT id, order_code FROM fit_predictions WHERE order_code = ANY(%s)",
            (codes,),
        ).fetchall()
    }
    updates: list[tuple] = []
    pending: list = []
    for item in chunk:
        if item["order_code"] in existing:
            # 已存在快照（重试/并发/已装琴单）：直接复用，绝不新出估值
            updates.append((item["item_id"], "succeeded",
                            existing[item["order_code"]], None))
        elif item["order_state"] != "planned":
            updates.append((item["item_id"], "failed", None,
                            "Bench plan has already been consumed"))
        else:
            pending.append(item)

    bundles: dict[str, pls_model.FitBundle] = {}
    for item in pending:
        bridge = item["bridge_type"]
        if bridge not in bundles:
            bundles[bridge] = _bundle_for(
                conn, bridge, cache, recent_days, min_rows, as_of
            )

    inserts: list[tuple] = []
    for item in pending:
        try:
            payload = _payload_for(bundles[item["bridge_type"]], _item_record(item))
            inserts.append((item, payload, bundles[item["bridge_type"]], batch_id))
        except DomainError as exc:
            updates.append((item["item_id"], "failed", None, exc.detail[:500]))
        except Exception:
            log.exception("Estimate scoring failed for %s", item["order_code"])
            updates.append((item["item_id"], "failed", None,
                            "Internal calculation error"))

    new_ids = _insert_predictions_bulk(conn, inserts)
    for item, _payload, _bundle, _batch in inserts:
        pid = new_ids.get(item["order_code"])
        if pid is None:  # 并发竞争下可能已由其他事务插入
            row = conn.execute(
                "SELECT id FROM fit_predictions WHERE order_code=%s",
                (item["order_code"],),
            ).fetchone()
            pid = row["id"] if row else None
        if pid is not None:
            updates.append((item["item_id"], "succeeded", pid, None))
        else:
            updates.append((item["item_id"], "failed", None,
                            "Internal calculation error"))
    _apply_item_updates(conn, updates)


def _process_item_one_by_one(conn, item, cache: dict, *,
                             recent_days: int, min_rows: int,
                             as_of: datetime, batch_id: int) -> None:
    """批量路径失败时的兜底：逐项保存点处理，保证单项异常可隔离。"""
    conn.execute("SAVEPOINT batch_item_sp")
    try:
        prior = conn.execute(
            "SELECT id FROM fit_predictions WHERE order_code=%s",
            (item["order_code"],),
        ).fetchone()
        if prior is not None:
            pid = prior["id"]
        else:
            if item["order_state"] != "planned":
                raise DomainError(409, "Bench plan has already been consumed")
            bundle = _bundle_for(
                conn, item["bridge_type"], cache, recent_days, min_rows, as_of
            )
            payload = _payload_for(bundle, _item_record(item))
            window = bundle.window
            row = conn.execute(
                "INSERT INTO fit_predictions("
                "order_code,prediction,corpus_hash,window_start,window_end,"
                "window_codes,excluded_codes,model_version,batch_id"
                ") VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                (
                    item["order_code"], Jsonb(payload), bundle.digest,
                    window.started_at, window.ended_at, window.codes(),
                    [entry["code"] for entry in bundle.excluded],
                    pls_model.MODEL_VERSION, batch_id,
                ),
            ).fetchone()
            pid = row["id"]
        conn.execute(
            "UPDATE estimate_batch_items SET status='succeeded', prediction_id=%s, "
            "error=NULL, attempts=attempts+1, updated_at=now() WHERE id=%s",
            (pid, item["item_id"]),
        )
        conn.execute("RELEASE SAVEPOINT batch_item_sp")
    except DomainError as exc:
        conn.execute("ROLLBACK TO SAVEPOINT batch_item_sp")
        conn.execute("RELEASE SAVEPOINT batch_item_sp")
        _record_failure(conn, item["item_id"], exc.detail)
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT batch_item_sp")
        conn.execute("RELEASE SAVEPOINT batch_item_sp")
        log.exception("Estimate batch item %s failed", item["order_code"])
        _record_failure(conn, item["item_id"], "Internal calculation error")


def _process_chunk(conn, chunk: list, cache: dict, **kwargs) -> None:
    """整块走批量管线；若遇数据库级冲突/错误，回滚到块保存点后逐项兜底。"""
    conn.execute("SAVEPOINT chunk_sp")
    try:
        _process_chunk_bulk(conn, chunk, cache, **kwargs)
        conn.execute("RELEASE SAVEPOINT chunk_sp")
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT chunk_sp")
        conn.execute("RELEASE SAVEPOINT chunk_sp")
        log.warning("Bulk chunk processing failed; falling back to per-item", exc_info=True)
        for item in chunk:
            _process_item_one_by_one(conn, item, cache, **kwargs)


def _count_by_status(conn, batch_id: int, statuses: tuple[str, ...]) -> int:
    return conn.execute(
        "SELECT count(*) AS c FROM estimate_batch_items "
        "WHERE batch_id=%s AND status = ANY(%s)",
        (batch_id, list(statuses)),
    ).fetchone()["c"]


def build_summary(conn, batch_id: int) -> dict:
    batch = get_batch(conn, batch_id)
    counts = {
        status: conn.execute(
            "SELECT count(*) AS c FROM estimate_batch_items WHERE batch_id=%s AND status=%s",
            (batch_id, status),
        ).fetchone()["c"]
        for status in ("pending", "succeeded", "failed")
    }
    items = conn.execute(
        """
        SELECT bi.id, bi.order_code, bi.status, bi.prediction_id, bi.error, bi.attempts,
               bi.updated_at,
               p.prediction->>'tension' AS tension,
               p.prediction->>'action' AS action,
               p.window_start, p.window_end, p.model_version
        FROM estimate_batch_items bi
        LEFT JOIN fit_predictions p ON p.id = bi.prediction_id
        WHERE bi.batch_id = %s
        ORDER BY bi.id
        """,
        (batch_id,),
    ).fetchall()
    return {
        "id": batch["id"],
        "batch_id": batch["id"],
        "kind": batch["kind"],
        "status": batch["status"],
        "scope": batch["scope"],
        "policy": batch["policy"],
        "total": batch["total"],
        "counts": counts,
        "succeeded": counts["succeeded"],
        "failed": counts["failed"],
        "pending": counts["pending"],
        "elapsed_ms": batch["elapsed_ms"],
        "error": batch["error"],
        "created_by": batch["created_by"],
        "created_at": _iso(batch["created_at"]),
        "started_at": _iso(batch["started_at"]),
        "finished_at": _iso(batch["finished_at"]),
        "items": [
            {
                "id": row["id"],
                "order_code": row["order_code"],
                "status": row["status"],
                "prediction_id": row["prediction_id"],
                "error": row["error"],
                "attempts": row["attempts"],
                "updated_at": _iso(row["updated_at"]),
                "tension": float(row["tension"]) if row["tension"] is not None else None,
                "action": float(row["action"]) if row["action"] is not None else None,
                "window_start": _iso(row["window_start"]),
                "window_end": _iso(row["window_end"]),
                "model_version": row["model_version"],
            }
            for row in items
        ],
    }


def run_batch(conn, batch_id: int, *, limit: int | None = None,
              checkpoint: bool = True) -> dict:
    """Process every unfinished item of the original batch; safe to retry/resume.

    按 CHUNK_SIZE 分块批量处理并分块提交检查点；``checkpoint=False`` 时
    不在内部提交（worker 已在外部事务中包裹整个任务）。
    """
    batch = get_batch(conn, batch_id)
    _acquire_lock(conn, batch_id)
    try:
        if batch["status"] == "succeeded" and _count_by_status(conn, batch_id, ("pending", "failed")) == 0:
            return build_summary(conn, batch_id)

        policy = batch["policy"] or {}
        recent_days = int(policy.get("recent_days", pls_model.DEFAULT_RECENT_DAYS))
        min_rows = int(policy.get("min_rows", pls_model.MIN_REFERENCES))
        as_of = datetime.now(timezone.utc)
        started = time.perf_counter()

        conn.execute(
            "UPDATE estimate_batches SET status='running', started_at=COALESCE(started_at, now()), "
            "error=NULL WHERE id=%s",
            (batch_id,),
        )
        items = _load_pending_items(conn, batch_id, limit)
        bundle_cache: dict[str, pls_model.FitBundle] = {}
        chunk_kwargs = {
            "cache": bundle_cache,
            "recent_days": recent_days,
            "min_rows": min_rows,
            "as_of": as_of,
            "batch_id": batch_id,
        }
        for start in range(0, len(items), CHUNK_SIZE):
            chunk = items[start:start + CHUNK_SIZE]
            _process_chunk(conn, chunk, **chunk_kwargs)
            if checkpoint:
                conn.commit()
        if checkpoint:
            conn.commit()

        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        pending = _count_by_status(conn, batch_id, ("pending",))
        if pending > 0:
            # 由 limit 截断或进程在检查点之间中断：原批保留，等待 resume
            conn.execute(
                "UPDATE estimate_batches SET status='interrupted', elapsed_ms=%s, "
                "finished_at=NULL WHERE id=%s",
                (elapsed_ms, batch_id),
            )
        else:
            conn.execute(
                "UPDATE estimate_batches SET status='succeeded', elapsed_ms=%s, "
                "finished_at=now(), error=NULL WHERE id=%s",
                (elapsed_ms, batch_id),
            )
        if checkpoint:
            conn.commit()
        return build_summary(conn, batch_id)
    finally:
        _release_lock(conn, batch_id)


def create_and_run(conn, *, codes=None,
                   recent_days: int = pls_model.DEFAULT_RECENT_DAYS,
                   min_rows: int = pls_model.MIN_REFERENCES,
                   actor: str | None = None, limit: int | None = None,
                   checkpoint: bool = True) -> dict:
    batch = create_batch(
        conn, codes=codes, recent_days=recent_days, min_rows=min_rows, actor=actor
    )
    return run_batch(conn, batch["id"], limit=limit, checkpoint=checkpoint)


def run_job(conn, payload: dict) -> dict:
    """Worker entry point for the ``estimate_batch`` job kind."""
    batch_id = payload["batch_id"]
    limit = payload.get("limit")
    # worker 的 perform_one 已用事务包裹任务，不在内部提交
    return run_batch(
        conn, int(batch_id),
        limit=int(limit) if limit else None,
        checkpoint=False,
    )
