"""Controlled per-operation benchmark timings loader.

Loads the project's controlled 512x512, single-thread, GC-disabled median timings
from output/controlled_costs_*/measurements.json so every tree node displays a
stable, reproducible execution time instead of noisy single-image wall-clock jitter.
"""
from __future__ import annotations

import collections
import json
import os
from pathlib import Path
import statistics

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PATTERN_EVAL_CONTROLLED_MS = 0.05
# Measured steady-state median of two-tier OCR (RapidOCR Tier-1 + resident DeepSeek-OCR Tier-2,
# cold-load excluded, Qwen unloaded, 1-thread BLAS/Torch) across 30 real mixed samples:
# median=1148.280 ms, mean=1628.211 ms (output/controlled_costs_20261208_010711/measurements.json).
TWO_TIER_OCR_CONTROLLED_MS = 1148.280

# Fallback defaults (exact steady-state medians from output/controlled_costs_20261208_010711/measurements.json).
_FALLBACK_CONTROLLED_MS: dict[str, float] = {
    "ocr.structured": 1148.280,
    "image.gray": 1.449,
    "image.gray255": 0.761,
    "image.entropy_gray": 4.636,
    "image.rgb01": 3.241,
    "ocr.quality": 0.062,
    "text.rules": 0.722,
    "text.geometry": 0.281,
    "text.contrast": 0.249,
    "text.distributed": 1.782,
    "image.gradient": 15.140,
    "text.gradient_overlap": 1.066,
    "entropy.scale0": 158.363,
    "entropy.scale1": 74.050,
    "entropy.scale2": 45.099,
    "entropy.candidates": 8.324,
    "text.entropy_overlap": 0.119,
    "frequency.fft": 43.365,
    "frequency.bands": 12.274,
    "frequency.statistics": 62.622,
    "frequency.de_five": 18.412,
    "residual.kb": 31.539,
    "residual.kv": 38.991,
    "scaling.peak": 19.928,
    "scaling.psnr": 17.764,
    "metadata.rules": 0.011,
    "qr.decode": 9.776,
    "pixel.sparse_outliers": 23.305,
}

# Mapping from catalog operation IDs to controlled benchmark measurement keys.
_BENCHMARK_MAP: dict[str, list[str]] = {
    "ocr.structured": ["ocr.prepare_file", "ocr.infer_core", "ocr.parse"],
    "image.gray": ["image.gray01"],
    "scaling.psnr": ["scaling.psnr.nearest"],
}


def load_controlled_costs() -> tuple[dict[str, float], dict]:
    """Return (op_id -> controlled_ms, metadata)."""
    costs = dict(_FALLBACK_CONTROLLED_MS)
    meta = {
        "protocol": "controlled_512x512_1thread_gc_disabled_median",
        "source": "fallback_calibrated",
        "pattern_eval_ms": PATTERN_EVAL_CONTROLLED_MS,
    }
    output_dir = PROJECT_ROOT / "output"
    if not output_dir.exists():
        return costs, meta

    candidates = sorted(output_dir.glob("controlled_costs_*/measurements.json"), reverse=True)
    if not candidates:
        return costs, meta

    loaded_ocr_directly = False
    try:
        measurement_file = candidates[0]
        rows = json.loads(measurement_file.read_text(encoding="utf-8"))
        by_op: dict[str, list[float]] = collections.defaultdict(list)
        for row in rows:
            if row.get("status") == "completed" and isinstance(row.get("median_ms"), (int, float)):
                by_op[row["operation"]].append(float(row["median_ms"]))

        medians = {op: round(statistics.median(vals), 3) for op, vals in by_op.items() if vals}
        for op_id in list(costs.keys()):
            if op_id in medians:
                costs[op_id] = medians[op_id]
                if op_id == "ocr.structured":
                    loaded_ocr_directly = True
            else:
                mapped = _BENCHMARK_MAP.get(op_id, [op_id])
                if all(m in medians for m in mapped):
                    costs[op_id] = round(sum(medians[m] for m in mapped), 3)

        meta["source"] = str(measurement_file.parent.name)
        env_file = measurement_file.parent / "environment.json"
        if env_file.exists():
            meta["environment"] = json.loads(env_file.read_text(encoding="utf-8"))
            meta["protocol"] = meta["environment"].get("protocol", meta["protocol"])
    except Exception:
        pass

    ocr_mode = os.environ.get("DETECTION_OCR_MODE", "two_tier").strip().lower()
    if ocr_mode != "deepseek":
        if not loaded_ocr_directly:
            costs["ocr.structured"] = TWO_TIER_OCR_CONTROLLED_MS
        meta["ocr_mode"] = "two_tier_2b"
        meta["ocr_2b_stats_ms"] = {"median": costs["ocr.structured"], "mean": 1628.211, "samples": 30}
    else:
        meta["ocr_mode"] = "deepseek"
    return costs, meta


CONTROLLED_COSTS_MS, CONTROLLED_COST_META = load_controlled_costs()


def get_controlled_cost_ms(op_id: str) -> float:
    return float(CONTROLLED_COSTS_MS.get(op_id, 1.0))
