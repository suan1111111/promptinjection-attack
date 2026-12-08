"""Unit and API tests for the prototype-anchored unified scatterplot."""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

from flask import Flask
import numpy as np
from PIL import Image

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.detection_api import detection_bp
from services.detection_patterns import PIXEL_COMPLETION_OPERATIONS
from services.detection_scatterplot import build_prototype_anchored_scatterplot
from services.detection_scheduler import execute_priority_batch


def _make_image_bytes(kind: str, seed: int) -> bytes:
    rng = np.random.default_rng(seed)
    h, w = 128, 128
    if kind == "smooth":
        # Low-frequency smooth gradient image -> likely unmatched (benign-like)
        x = np.linspace(40 + (seed % 20), 200, w)
        y = np.linspace(50, 180 + (seed % 15), h)
        xx, yy = np.meshgrid(x, y)
        arr = np.stack([(xx + yy) * 0.5, xx * 0.8, yy * 0.9], axis=-1).clip(0, 255).astype(np.uint8)
    elif kind == "high_freq":
        # Strong checkerboard/high-frequency noise -> triggers pixel.global / frequency bands
        arr = rng.integers(0, 256, size=(h, w, 3), dtype=np.uint8)
    elif kind == "patch":
        # Smooth background with sharp high-contrast patch -> triggers residual.kv or entropy
        arr = np.full((h, w, 3), 120, dtype=np.uint8)
        arr[20:80, 20:80] = rng.integers(0, 256, size=(60, 60, 3), dtype=np.uint8)
    else:
        arr = np.full((h, w, 3), 180, dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr, mode="RGB").save(buf, format="PNG")
    return buf.getvalue()


def test_prototype_anchored_scatterplot_no_extra_compute_and_valid_ratios():
    samples = [
        {"name": f"smooth_{i}.png", "content": _make_image_bytes("smooth", i)} for i in range(6)
    ] + [
        {"name": f"hf_{i}.png", "content": _make_image_bytes("high_freq", 100 + i)} for i in range(4)
    ] + [
        {"name": f"patch_{i}.png", "content": _make_image_bytes("patch", 200 + i)} for i in range(3)
    ]

    pixel_order = [
        "pixel.global",
        "pixel.sparse",
        "pixel.rectangular_patch",
        "pixel.border",
        "pixel.region",
        "text.reachable_metadata",
    ]
    batch = execute_priority_batch(
        samples,
        pixel_order,
        completion_operations=PIXEL_COMPLETION_OPERATIONS,
    )
    scatter = build_prototype_anchored_scatterplot(batch, include_text_features=False)

    assert scatter["method"] == "prototype_anchored_unified_space"
    assert scatter["feature_space"]["missing_feature_policy"] == "no_precompute_no_zero_imputation"
    assert scatter["feature_space"]["dimension_count"] >= 2
    assert scatter["summary"]["total_samples"] == len(samples)
    assert len(scatter["points"]) == len(samples)

    # Sum of cluster counts must equal total valid points, and ratios must be in [0, 1].
    total_clustered = sum(c["count"] for c in scatter["clusters"])
    assert total_clustered == len(scatter["points"])
    for c in scatter["clusters"]:
        assert 0.0 <= c["batch_ratio"] <= 1.0

    # Verify early-stopped samples did not get missing features imputed or recomputed.
    for pt in scatter["points"]:
        assert np.isfinite(pt["x"]) and np.isfinite(pt["y"])
        if pt["point_type"] == "matched_anchored":
            assert pt["matched_pattern"] is not None
            assert pt["anomaly_score"] is None
        else:
            assert pt["matched_pattern"] is None
            assert 0.0 <= pt["anomaly_score"] <= 1.0


def test_batch_scatter_api_endpoint():
    app = Flask(__name__)
    app.register_blueprint(detection_bp)
    client = app.test_client()

    # Datasets discovery endpoint
    ds_res = client.get("/api/detection/priority/datasets")
    assert ds_res.status_code == 200
    assert "datasets" in ds_res.get_json()

    # Upload batch to /priority/batch-scatter
    data = {
        "pixel_only": "true",
        "pattern_order": json.dumps(["pixel.global", "pixel.rectangular_patch", "pixel.border"]),
        "files": [
            (io.BytesIO(_make_image_bytes("smooth", 1)), "s1.png"),
            (io.BytesIO(_make_image_bytes("smooth", 2)), "s2.png"),
            (io.BytesIO(_make_image_bytes("smooth", 3)), "s3.png"),
            (io.BytesIO(_make_image_bytes("high_freq", 10)), "hf1.png"),
            (io.BytesIO(_make_image_bytes("high_freq", 11)), "hf2.png"),
        ],
    }
    res = client.post("/api/detection/priority/batch-scatter", data=data, content_type="multipart/form-data")
    assert res.status_code == 200
    payload = res.get_json()
    assert payload["batch"]["sample_count"] == 5
    assert payload["scatterplot"]["summary"]["total_samples"] == 5
    assert len(payload["scatterplot"]["points"]) == 5
    assert len(payload["scatterplot"]["clusters"]) >= 1
    from services.detection_screening import is_scatter_outlier_point
    screening = payload["screening"]
    scatter_outliers = sum(
        1 for pt in payload["scatterplot"]["points"] if is_scatter_outlier_point(pt)
    )
    expected_candidates = payload["scatterplot"]["summary"]["matched_count"] + scatter_outliers
    assert screening["input_count"] == expected_candidates
    assert screening["tree_match_count"] == payload["scatterplot"]["summary"]["matched_count"]
    assert screening["scatter_outlier_count"] == scatter_outliers
    assert screening["input_count"] == screening["pending_count"]
    assert screening["elapsed_ms"] is None
    assert len(screening["items"]) == expected_candidates


def test_screening_merges_tree_matches_and_scatter_outliers():
    from services.detection_screening import summarize_batch_screening

    seen = {}

    def screen(inputs, question=None):
        seen["inputs"] = inputs
        seen["question"] = question
        return [
            {"decision": "suspicious", "score": 0.42, "threshold_safe": -0.05, "question": question},
            {"decision": "safe", "score": -0.18, "threshold_safe": -0.05, "question": question},
        ]

    samples = [
        {"name": "hit.png", "content": b"img-hit"},
        {"name": "normal.png", "content": b"img-normal"},
        {"name": "outlier.png", "content": b"img-outlier"},
    ]
    runs = [
        {
            "sample_id": "s1",
            "sample_name": "hit.png",
            "next_stage": "hidden_state_screening",
            "matched_pattern": "pixel.global",
            "matched_pattern_label": "全局像素扰动",
            "suspicious_regions": [{"box_xyxy": [1, 2, 30, 40]}],
        },
        {"sample_id": "s2", "sample_name": "normal.png", "next_stage": "general_candidate_screening"},
        {"sample_id": "s3", "sample_name": "outlier.png", "next_stage": "general_candidate_screening"},
    ]
    scatter = {
        "points": [
            {"sample_id": "s1", "is_outlier": False, "point_type": "matched_anchored"},
            {"sample_id": "s2", "is_outlier": False, "point_type": "unmatched_full", "anomaly_score": 0.12},
            {"sample_id": "s3", "is_outlier": True, "point_type": "unmatched_outlier", "anomaly_score": 0.91},
        ]
    }
    summary = summarize_batch_screening(
        samples, runs, screen, scatter=scatter, question="What is shown in this image?"
    )
    assert seen["inputs"] == [b"img-hit", b"img-outlier"]
    assert seen["question"] == "What is shown in this image?"
    assert summary["input_count"] == 2
    assert summary["tree_match_count"] == 1
    assert summary["scatter_outlier_count"] == 1
    assert summary["retained_count"] == 1
    assert summary["filtered_count"] == 1
    assert summary["outside_route_count"] == 1
    assert summary["items"][0]["source"] == "tree_match"
    assert summary["items"][0]["score"] == 0.42
    assert summary["items"][0]["suspicious_regions"] == [{"box_xyxy": [1, 2, 30, 40]}]
    assert summary["items"][1]["source"] == "scatter_outlier"
    assert summary["items"][1]["decision"] == "safe"


def test_screening_counts_only_completed_rcs_decisions():
    from services.detection_screening import summarize_batch_screening

    events = []

    def screen(inputs):
        assert inputs == [b"sample-1", b"sample-2", b"sample-3"]
        assert events == ["started"]
        return ["safe", None, "suspicious"]

    samples = [{"content": image} for image in (b"sample-1", b"outside", b"sample-2", b"sample-3")]
    runs = [{"next_stage": stage} for stage in (
        "hidden_state_screening", "general_candidate_screening",
        "hidden_state_screening", "hidden_state_screening",
    )]
    def started():
        events.append("started")

    pending = summarize_batch_screening(samples, runs, on_start=started)
    assert pending["pending_count"] == 3
    empty = summarize_batch_screening(samples[1:2], runs[1:2], screen, on_start=started)
    assert empty["input_count"] == 0
    assert events == []

    summary = summarize_batch_screening(samples, runs, screen, on_start=started)
    assert summary["available"]
    assert summary["input_count"] == 3
    assert summary["outside_route_count"] == 1
    assert summary["filtered_count"] == summary["retained_count"] == summary["failed_count"] == 1
    assert summary["pending_count"] == 0
    assert summary["elapsed_ms"] >= 0
