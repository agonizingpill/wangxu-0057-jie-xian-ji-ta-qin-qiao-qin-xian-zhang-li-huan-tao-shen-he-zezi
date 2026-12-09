"""One-shot estimate batch runner for all planned orders without a sheet.

现场验收命令（容器内）::

    python -m scripts.batch_estimate                     # 新建批次，跑全部未出单 planned
    python -m scripts.batch_estimate --limit 100           # 先跑前 100，留下中断点
    python -m scripts.batch_estimate --resume 7          # 接着原批 7 续跑

同一批的 HTTP 续跑入口是 ``POST /estimate-batches/{id}/resume``。新建批次时
已有估值的订单只会复用原快照，不会重复出新估值。
"""
import argparse
import json
import time

from core.db import transaction
from domain import batches


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the string-fit estimate batch")
    parser.add_argument("--codes", nargs="*", default=None, help="explicit order codes")
    parser.add_argument("--recent-days", type=int, default=15)
    parser.add_argument("--min-rows", type=int, default=20)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--resume", type=int, default=None,
                        help="resume an existing batch id instead of creating one")
    args = parser.parse_args()

    started = time.perf_counter()
    with transaction() as conn:
        if args.resume is not None:
            batches.get_batch(conn, args.resume)
            summary = batches.run_batch(conn, args.resume, limit=args.limit)
        else:
            summary = batches.create_and_run(
                conn,
                codes=args.codes,
                recent_days=args.recent_days,
                min_rows=args.min_rows,
                actor="batch-script",
                limit=args.limit,
            )
    summary["wall_ms"] = round((time.perf_counter() - started) * 1000, 2)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
