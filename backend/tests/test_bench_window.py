"""纯算法单元测试：近期窗口、异常剔除、漂移适应与估值凭据（不需要数据库）。

运行：``cd backend && python -m pytest tests/test_bench_window.py -q``
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest
from sklearn.cross_decomposition import PLSRegression

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain import pls_model  # noqa: E402
from domain.history import INPUTS, OUTPUTS  # noqa: E402

NOW = datetime.now(timezone.utc)


def _row(code, days_ago, scale=630, gauge=11.0, alloy=0.5, baseline=2.2,
         tension=None, action=None, drift_t=0.0, drift_a=0.0):
    tension = 173 + 8 * gauge + 55 * alloy + 0.25 * (scale - 600) + drift_t if tension is None else tension
    action = baseline + 0.039 * gauge + 0.22 * alloy + 0.002 * (scale - 600) + drift_a if action is None else action
    return {
        "code": code, "bridge_type": "fixed", "scale_mm": scale,
        "gauge_index": gauge, "alloy_index": alloy, "baseline_action": baseline,
        "tension": tension, "action": action,
        "measured_at": NOW - timedelta(days=days_ago),
    }


def _corpus():
    # 48 条年初以来的旧样本（低水平）+ 30 条近半月漂移样本（整体抬高）+ 1 条异常
    rows = [_row(f"BENCH-{i:02d}", 260 - 5 * i,
                 scale=608 + (i * 9) % 55, gauge=8 + ((i * 7) % 23) * 0.25,
                 alloy=((i * 11) % 21) / 20, baseline=1.6 + ((i * 17) % 27) * 0.05)
            for i in range(48)]
    for j in range(30):
        rows.append(_row(f"HUM-{j:02d}", (12 + j * 9) / 24,
                         scale=612 + (j * 17) % 48,
                         gauge=8.5 + ((j * 5) % 11) * 0.5,
                         alloy=((j * 7) % 10) / 10,
                         baseline=1.7 + ((j * 13) % 12) * 0.1,
                         drift_t=16.0, drift_a=0.18))
    rows.append(_row("HUM-OUT", 2, tension=980.0, action=8.8))
    return rows


def test_window_prefers_recent_regime_and_records_range():
    window = pls_model.select_window(_corpus())
    assert not window.extended_backward
    assert len(window.rows) == 31
    codes = window.codes()
    assert "HUM-00" in codes and "HUM-OUT" in codes
    assert not any(code.startswith("BENCH-") for code in codes)
    assert window.ended_at - window.started_at < timedelta(days=15)


def test_window_falls_back_to_newest_min_rows():
    window = pls_model.select_window(_corpus(), recent_days=3)
    assert window.extended_backward
    assert len(window.rows) == 20


def test_single_outlier_is_excluded_and_does_not_move_estimate():
    refs = _corpus()
    bundle = pls_model.build_bundle(refs)
    assert bundle.excluded and bundle.excluded[0]["code"] == "HUM-OUT"
    assert len(bundle.rows) == 30

    record = {"scale_mm": 630, "gauge_index": 11.0, "alloy_index": 0.5,
              "baseline_action": 2.2, "bridge_type": "fixed"}
    with_outlier = pls_model.predict_values(bundle, record)

    clean = [r for r in refs if r["code"] != "HUM-OUT"]
    bundle_clean = pls_model.build_bundle(clean)
    without_outlier = pls_model.predict_values(bundle_clean, record)
    assert abs(with_outlier["tension"] - without_outlier["tension"]) < 0.5
    assert abs(with_outlier["action"] - without_outlier["action"]) < 0.01


def test_recent_window_tracks_drift_above_old_corpus():
    refs = _corpus()
    record = {"scale_mm": 630, "gauge_index": 11.0, "alloy_index": 0.5,
              "baseline_action": 2.2, "bridge_type": "fixed"}
    payload, digest, bundle = pls_model.estimate(record, refs)
    assert payload["model_version"] == pls_model.MODEL_VERSION
    assert payload["window"]["sample_codes"] and payload["window"]["started_at"]
    assert len(digest) == 64

    old = PLSRegression(n_components=3).fit(
        np.array([[r[k] for k in INPUTS] for r in refs if r["code"] != "HUM-OUT"], float),
        np.array([[r[k] for k in OUTPUTS] for r in refs if r["code"] != "HUM-OUT"], float),
    ).predict(np.array([[record[k] for k in INPUTS]], float))[0]
    # 近况窗口估值明显高于被旧样本拉低的全量模型，且贴近漂移后的水平
    assert payload["tension"] > old[0] + 6
    expected = 173 + 8 * 11 + 55 * 0.5 + 0.25 * 30 + 16
    assert abs(payload["tension"] - expected) < 12


def test_infer_backward_compatible_tuple():
    prediction, digest = pls_model.infer(
        {"scale_mm": 630, "gauge_index": 11.0, "alloy_index": 0.5,
         "baseline_action": 2.2, "bridge_type": "fixed"},
        _corpus(),
    )
    assert set(("tension", "action", "training_rows", "latent_components")).issubset(prediction)
    assert len(digest) == 64


def test_too_few_references_raises_domain_error():
    from core.errors import DomainError
    with pytest.raises(DomainError):
        pls_model.select_window(_corpus()[:10])
