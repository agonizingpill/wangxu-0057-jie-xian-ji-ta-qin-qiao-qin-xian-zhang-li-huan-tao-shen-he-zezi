"""Recent-window, outlier-robust PLS for correlated tension and bridge action.

回南天式的整体漂移不能再用全年旧样本拟合：每次估值先按登记时间选出一段
“近况窗口”（默认最近 15 天，不足 20 条时向前补足到最近 20 条），再用稳健
残差把单次异常读数剔出拟合语料，最后仍用项目既定的三成分 PLS。

每张估值单保存所用窗口的起止时间、样本编号与被剔除读数，保证可回查、可复算；
模型束按桥型只训练一次，整批 240 单共享同一份拟合。
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import logging
import os

# 极小矩阵上多线程 BLAS 只会在高负载宿主机上引入争抢；与 Dockerfile 的
# OPENBLAS/OMP=1 保持一致，且必须在 numpy 首次导入前设置（setdefault 不覆盖
# 调用方已有配置）。
for _thread_var in (
    "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
):
    os.environ.setdefault(_thread_var, "1")

import numpy as np  # noqa: E402
from sklearn.cross_decomposition import PLSRegression  # noqa: E402
from sklearn.linear_model import HuberRegressor  # noqa: E402
from threadpoolctl import threadpool_limits  # noqa: E402

from core.errors import DomainError  # noqa: E402
from domain.history import INPUTS, OUTPUTS  # noqa: E402

log = logging.getLogger(__name__)

MODEL_VERSION = "pls-recent-robust-v1"
DEFAULT_RECENT_DAYS = 15      # 回南天“这半个月”的近况跨度
MIN_REFERENCES = 20           # 与既有“每类至少 20 次同桥台数据”一致
OUTLIER_Z = 4.0               # 稳健残差倍数；单次粗大异常才会被剔除
MIN_FIT_ROWS = 6              # 剔除异常后仍可拟合三成分 PLS 的下限


def as_datetime(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _row_time(row, as_of: datetime) -> datetime:
    return as_datetime(row.get("measured_at")) or as_of


def canonical_rows(rows) -> list[dict]:
    """Project rows to the audited fields with ISO timestamps (digest input)."""
    projected = []
    for row in rows:
        item = {key: row[key] for key in ("code", "bridge_type", *INPUTS, *OUTPUTS)}
        measured = as_datetime(row.get("measured_at"))
        item["measured_at"] = measured.isoformat() if measured else None
        projected.append(item)
    return projected


def corpus_digest(rows) -> str:
    return sha256(
        json.dumps(canonical_rows(rows), sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


@dataclass
class WindowSelection:
    rows: list[dict]
    started_at: datetime
    ended_at: datetime
    as_of: datetime
    recent_days: int
    min_rows: int
    core_count: int
    extended_backward: bool

    def codes(self) -> list[str]:
        return [str(row["code"]) for row in self.rows]


def select_window(references, *, as_of=None,
                  recent_days: int = DEFAULT_RECENT_DAYS,
                  min_rows: int = MIN_REFERENCES) -> WindowSelection:
    """Pick the recent regime window deterministically.

    优先取最近 ``recent_days`` 天的登记读数；若条数不足 ``min_rows``，
    则向前扩展为“最近的 min_rows 条”，保证 PLS 有足够同桥台样本。
    """
    rows = list(references)
    if len(rows) < min_rows:
        raise DomainError(409, "Not enough same-bridge workbench measurements")
    if recent_days < 1:
        raise DomainError(422, "recent_days must be positive")
    now = as_datetime(as_of) or datetime.now(timezone.utc)
    chronological = sorted(
        rows, key=lambda row: (_row_time(row, now), str(row.get("code", "")))
    )
    cutoff = now - timedelta(days=recent_days)
    core = [row for row in chronological if _row_time(row, now) >= cutoff]
    core_count = len(core)
    if core_count >= min_rows:
        selected = core
        extended = False
    else:
        selected = chronological[-min_rows:]
        extended = True
    selected = sorted(
        selected, key=lambda row: (_row_time(row, now), str(row.get("code", "")))
    )
    times = [_row_time(row, now) for row in selected]
    return WindowSelection(
        rows=selected,
        started_at=min(times),
        ended_at=max(times),
        as_of=now,
        recent_days=int(recent_days),
        min_rows=int(min_rows),
        core_count=core_count,
        extended_backward=extended,
    )


def _robust_residual_scores(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return robust standardized residuals via a Huber fit and MAD scale."""
    median_y = float(np.median(y))
    try:
        huber = HuberRegressor(epsilon=1.35, max_iter=300, alpha=1e-6)
        with threadpool_limits(limits=1):
            huber.fit(x, y)
        residual = y - huber.predict(x)
    except Exception:  # 极端矩阵下退化为中位数位置
        log.warning("Huber residual fit failed; falling back to median", exc_info=True)
        residual = y - median_y
    center = float(np.median(residual))
    mad = float(np.median(np.abs(residual - center)))
    scale = 1.4826 * mad
    # 物理量纲下限：输出中位数的 1%，避免近似精确数据上 MAD≈0 造成误判
    scale = max(scale, 0.01 * max(abs(median_y), 1.0), 1e-9)
    return np.abs(residual - center) / scale, residual


def robust_clean(rows, *, z_threshold: float = OUTLIER_Z,
                 min_fit_rows: int = MIN_FIT_ROWS) -> tuple[list[dict], list[dict]]:
    """Drop gross single-reading anomalies so one bad bench entry cannot move the bridge."""
    if len(rows) < 4:
        return list(rows), []
    x = np.array([[float(row[key]) for key in INPUTS] for row in rows], dtype=float)
    flagged: dict[int, dict] = {}
    for output in OUTPUTS:
        y = np.array([float(row[output]) for row in rows], dtype=float)
        z_scores, _residual = _robust_residual_scores(x, y)
        for index, z in enumerate(z_scores):
            if z > z_threshold:
                entry = flagged.setdefault(index, {
                    "code": str(rows[index]["code"]),
                    "z": 0.0,
                    "reasons": [],
                })
                entry["z"] = max(entry["z"], round(float(z), 2))
                entry["reasons"].append(output)
    excluded_index = set(flagged)
    clean = [row for index, row in enumerate(rows) if index not in excluded_index]
    excluded_meta = [
        {"code": meta["code"], "z": meta["z"], "outputs": meta["reasons"],
         "action": "excluded_from_fit"}
        for index, meta in sorted(flagged.items())
    ]
    if len(clean) < min_fit_rows:
        # 异常过多时不丢样本，退回全量拟合，由调用方的秩/范围检查兜底
        log.warning("Only %s rows remain after outlier removal; keep full window", len(clean))
        return list(rows), []
    return clean, excluded_meta


@dataclass
class FitBundle:
    model: PLSRegression
    rows: list[dict]
    window: WindowSelection
    excluded: list[dict]
    digest: str
    feature_min: np.ndarray
    feature_max: np.ndarray
    policy: dict = field(default_factory=dict)


def _features(rows) -> np.ndarray:
    return np.array([[float(row[key]) for key in INPUTS] for row in rows], dtype=float)


def build_bundle(references, *, as_of=None,
                 recent_days: int = DEFAULT_RECENT_DAYS,
                 min_rows: int = MIN_REFERENCES,
                 outlier_z: float = OUTLIER_Z) -> FitBundle:
    """Select the window, scrub outliers and fit the shared 3-component PLS once."""
    window = select_window(
        references, as_of=as_of, recent_days=recent_days, min_rows=min_rows
    )
    clean, excluded = robust_clean(window.rows, z_threshold=outlier_z)
    features = _features(clean)
    targets = np.array([[float(row[key]) for key in OUTPUTS] for row in clean], dtype=float)
    if np.linalg.matrix_rank(features - features.mean(axis=0)) < 3:
        raise DomainError(409, "Workbench corpus is rank deficient")
    model = PLSRegression(n_components=3)
    with threadpool_limits(limits=1):
        model.fit(features, targets)
    all_features = _features(references)
    policy = {
        "model_version": MODEL_VERSION,
        "recent_days": int(recent_days),
        "min_rows": int(min_rows),
        "outlier_z": float(outlier_z),
    }
    return FitBundle(
        model=model,
        rows=clean,
        window=window,
        excluded=excluded,
        digest=corpus_digest(clean),
        feature_min=all_features.min(axis=0),
        feature_max=all_features.max(axis=0),
        policy=policy,
    )


def check_scope(record, bundle: FitBundle) -> None:
    point = np.array([float(record[key]) for key in INPUTS], dtype=float)
    if np.any(point < bundle.feature_min) or np.any(point > bundle.feature_max):
        raise DomainError(409, "Instrument or kit measurements outside observed scope")


def predict_values(bundle: FitBundle, record) -> dict:
    """Score one instrument/kit record with a fitted bundle (scope-checked)."""
    check_scope(record, bundle)
    point = np.array([[float(record[key]) for key in INPUTS]], dtype=float)
    predicted = bundle.model.predict(point)[0]
    return {
        "tension": round(float(predicted[0]), 4),
        "action": round(float(predicted[1]), 4),
    }


def window_payload(bundle: FitBundle) -> dict:
    w = bundle.window
    return {
        "model_version": MODEL_VERSION,
        "recent_days": w.recent_days,
        "min_rows": w.min_rows,
        "outlier_z": bundle.policy.get("outlier_z", OUTLIER_Z),
        "as_of": w.as_of.isoformat(),
        "started_at": w.started_at.isoformat(),
        "ended_at": w.ended_at.isoformat(),
        "core_rows": w.core_count,
        "extended_backward": w.extended_backward,
        "window_rows": len(w.rows),
        "training_rows": len(bundle.rows),
        "sample_codes": w.codes(),
        "fitted_codes": [str(row["code"]) for row in bundle.rows],
        "excluded": bundle.excluded,
    }


def estimate(record, references, **policy) -> tuple[dict, str, FitBundle]:
    """Full estimate for one order record; returns (payload, corpus_digest, bundle)."""
    bundle = build_bundle(references, **policy)
    values = predict_values(bundle, record)
    payload = {
        **values,
        "training_rows": len(bundle.rows),
        "latent_components": 3,
        "model_version": MODEL_VERSION,
        "window": window_payload(bundle),
    }
    return payload, bundle.digest, bundle


def infer(record, references):
    """Backward-compatible entry point: ``prediction, corpus_hash = infer(...)``."""
    payload, digest, _bundle = estimate(record, references)
    return payload, digest
