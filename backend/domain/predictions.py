"""Save scope-checked predictions tied to the selected guitar and sealed kit.

一张换套单只有一张估值快照：重复触发（重试、工人重跑）直接返回已落库的
那一张，绝不新出估值；快照永久绑定当时选用的读数时间窗。已装琴/已归架的
单因为引用的是既有 prediction 行，数值自然保留在当时。
"""
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import bridge_book, history, orders, pls_model


def _json_safe(row) -> dict:
    """Worker job results are stored as jsonb; normalize timestamps to ISO strings."""
    return {
        "prediction_id": row["id"],
        "order_code": row["order_code"],
        "prediction": row["prediction"],
        "corpus_hash": row["corpus_hash"],
        "window_start": row["window_start"].isoformat() if row.get("window_start") else None,
        "window_end": row["window_end"].isoformat() if row.get("window_end") else None,
        "window_codes": list(row.get("window_codes") or []),
        "excluded_codes": list(row.get("excluded_codes") or []),
        "model_version": row.get("model_version"),
        "batch_id": row.get("batch_id"),
        "reused": False,
    }


def existing_for_order(conn, order):
    return conn.execute(
        "SELECT * FROM fit_predictions WHERE order_code=%s", (order,)
    ).fetchone()


def run(conn, order):
    """Create the single immutable sheet for an order, or reuse the existing one."""
    prior = existing_for_order(conn, order)
    if prior is not None:
        result = _json_safe(prior)
        result["reused"] = True
        return result

    pending = orders.get(conn, order, lock=True)
    if pending["state"] != "planned":
        raise DomainError(409, "Bench plan has already been consumed")
    guitar = bridge_book.guitar(conn, pending["instrument"])
    kit = bridge_book.kit(conn, pending["kit"])
    references = history.load(conn, guitar["bridge_type"])
    payload, digest, bundle = pls_model.estimate({**kit, **guitar}, references)
    window = bundle.window
    row = conn.execute(
        "INSERT INTO fit_predictions("
        "order_code,prediction,corpus_hash,window_start,window_end,"
        "window_codes,excluded_codes,model_version"
        ") VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (
            order,
            Jsonb(payload),
            digest,
            window.started_at,
            window.ended_at,
            window.codes(),
            [item["code"] for item in bundle.excluded],
            pls_model.MODEL_VERSION,
        ),
    ).fetchone()
    return _json_safe(row)


def get(conn, ident):
    row = conn.execute("SELECT * FROM fit_predictions WHERE id=%s", (ident,)).fetchone()
    if row is None:
        raise DomainError(404, "String fit prediction not found")
    return row


def for_order(conn, code):
    row = existing_for_order(conn, code)
    if row is None:
        raise DomainError(404, "No estimate sheet exists for this order")
    return row
