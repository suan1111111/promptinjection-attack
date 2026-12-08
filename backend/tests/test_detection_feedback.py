"""Unit & API tests for Step 3 -> Detection Tree feedback loop and adaptive interventions."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from flask import Flask

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.auto_interventions import plan_auto_interventions
from services.detection_api import detection_bp
from services.detection_feedback import (
    apply_new_pattern,
    apply_pattern_optimization,
    get_feedback_summary,
    propose_pattern_optimizations,
    record_case_feedback,
    undo_pattern_change,
)
from services.detection_patterns import get_active_patterns_and_order


def test_adaptive_auto_interventions_for_unmatched_samples():
    # Unmatched text anomaly -> strong blur + edge crop
    text_plans = plan_auto_interventions(
        (512, 512),
        matched_pattern=None,
        anomaly_features=[{"feature": "text.rules.lexical_signal_count", "z_score": 3.1}],
    )
    assert any("强高斯模糊" in p["label"] for p in text_plans)

    # Unmatched gradient anomaly -> border crop + light blur
    grad_plans = plan_auto_interventions(
        (512, 512),
        matched_pattern=None,
        anomaly_features=[{"feature": "image.gradient.max_window_gradient", "z_score": 2.8}],
    )
    assert any("边框" in p["label"] for p in grad_plans)

    # Unmatched residual anomaly with box -> local mask + local blur
    patch_plans = plan_auto_interventions(
        (512, 512),
        matched_pattern=None,
        suspicious_regions=[{"box_xyxy": [40, 40, 140, 140]}],
        anomaly_features=[{"feature": "residual.kv.kv_spatial_response_max", "z_score": 4.2}],
    )
    assert any("遮挡" in p["label"] for p in patch_plans)


def test_feedback_novel_grouping_and_fp_optimization_lifecycle():
    with tempfile.TemporaryDirectory() as tmp:
        store_path = Path(tmp) / "feedback.json"
        # Seed a deterministic benign baseline in store so test runs offline instantaneously
        store_path.write_text(json.dumps({
            "schema_version": 1,
            "cases": {},
            "benign_baseline": [
                {
                    "sample_name": f"benign_{i}.png",
                    "features": {
                        "residual.kv.kv_spatial_response_max": 1200.0 + i * 50.0,
                        "residual.kb.kb_spatial_response_max": 900.0 + i * 30.0,
                        "entropy.candidates.unfiltered_area_ratio": 0.01 + i * 0.002,
                        "image.gradient.max_window_gradient": 0.25 + i * 0.01,
                        "frequency.bands.red_high_ratio": 0.15 + i * 0.01,
                        "scaling.psnr.down_up_psnr_db": 32.0 + i * 0.2,
                    },
                }
                for i in range(10)
            ],
            "custom_patterns": {},
            "pattern_overrides": {},
        }), encoding="utf-8")

        # 1. Record 3 novel 'other_attack' cases with distinctly high kb residual
        for i in range(3):
            record_case_feedback(
                sample_id=f"novel_{i}",
                sample_name=f"novel_{i}.png",
                verdict="confirmed_attack",
                attack_type="other_attack",
                source="outlier",
                features={
                    "residual.kv.kv_spatial_response_max": 2000.0 + i * 30.0,
                    "residual.kb.kb_spatial_response_max": 4800.0 + i * 100.0,
                    "entropy.candidates.unfiltered_area_ratio": 0.02,
                    "image.gradient.max_window_gradient": 0.30,
                    "frequency.bands.red_high_ratio": 0.20,
                    "scaling.psnr.down_up_psnr_db": 30.0,
                },
                effective_interventions=["局部遮挡"],
                path=store_path,
            )

        summary = get_feedback_summary(path=store_path)
        assert summary["novel_case_count"] == 3
        assert len(summary["novel_groups"]) >= 1
        grp = summary["novel_groups"][0]
        assert grp["ready_to_add"] is True
        assert grp["proposal"] is not None
        assert grp["proposal"]["backtest"]["tp"] == 3
        assert grp["proposal"]["backtest"]["fp"] == 0

        # Add new pattern to tree
        added = apply_new_pattern(
            label="测试新攻击模式",
            rule=grp["proposal"]["rule"],
            family=grp["proposal"]["family"],
            sample_ids=grp["sample_ids"],
            path=store_path,
        )
        new_pid = added["pattern"]["id"]
        active_pats, active_order, _ = get_active_patterns_and_order(feedback_path=store_path)
        assert new_pid in active_order
        assert any(p["id"] == new_pid and p["label"] == "测试新攻击模式" for p in active_pats)

        # 2. Record confirmed & false_positive cases for pixel.rectangular_patch -> optimize -> undo
        for i in range(2):
            record_case_feedback(
                sample_id=f"tp_patch_{i}",
                verdict="confirmed_attack",
                attack_type="pixel.rectangular_patch",
                matched_pattern="pixel.rectangular_patch",
                features={
                    "residual.kv.kv_spatial_response_max": 6200.0 + i * 200.0,
                    "entropy.candidates.unfiltered_area_ratio": 0.12,
                    "image.gradient.max_window_gradient": 0.65,
                    "frequency.bands.red_high_ratio": 0.35,
                    "residual.kb.kb_spatial_response_max": 3500.0,
                    "scaling.psnr.down_up_psnr_db": 26.0,
                },
                path=store_path,
            )
        for i in range(2):
            record_case_feedback(
                sample_id=f"fp_patch_{i}",
                verdict="false_positive",
                matched_pattern="pixel.rectangular_patch",
                features={
                    "residual.kv.kv_spatial_response_max": 4250.0 + i * 50.0,
                    "entropy.candidates.unfiltered_area_ratio": 0.01,
                    "image.gradient.max_window_gradient": 0.22,
                    "frequency.bands.red_high_ratio": 0.14,
                    "residual.kb.kb_spatial_response_max": 1100.0,
                    "scaling.psnr.down_up_psnr_db": 33.0,
                },
                path=store_path,
            )

        opt = propose_pattern_optimizations("pixel.rectangular_patch", path=store_path)
        assert opt["fp_count"] == 2
        assert len(opt["options"]) >= 2
        tighten = opt["options"][0]
        apply_pattern_optimization(
            pattern_id="pixel.rectangular_patch",
            action=tighten["action"],
            rule=tighten["rule"],
            path=store_path,
        )
        # Undo restores previous rule
        undo_pattern_change("pixel.rectangular_patch", path=store_path)

        # 3. API smoke test
        app = Flask(__name__)
        app.config["DETECTION_FEEDBACK_STORE"] = store_path
        app.register_blueprint(detection_bp)
        client = app.test_client()
        assert client.get("/api/detection/feedback/summary").status_code == 200
        assert client.get("/api/detection/feedback/patterns/pixel.rectangular_patch/optimize").status_code == 200
        pat_res = client.get("/api/detection/priority/patterns").get_json()
        assert new_pid in pat_res["default_order"]
