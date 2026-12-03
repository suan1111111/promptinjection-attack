"""Controlled per-operation benchmark timings loader.

Loads the project's controlled 512x512, single-thread, GC-disabled median timings
from output/controlled_costs_*/measurements.json so every tree node displays a
stable, reproducible execution time instead of noisy single-image wall-clock jitter.
"""
from __future__ import annotations

import collections
import json
from pathlib import Path
import statistics

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PATTERN_EVAL_CONTROLLED_MS = 0.05

# Fallback defaults (exact medians from output/controlled_costs_20261127_143253/measurements.json).
_FALLBACK_CONTROLLED_MS: dict[str, float] = {
    "ocr.structured": 2855.589,
    "image.gray": 1.351,
    "image.gray255": 0.698,
    "image.entropy_gray": 4.605,
    "image.rgb01": 3.809,
    "ocr.quality": 0.005,
    "text.rules": 0.496,
    "text.geometry": 0.177,
    "text.contrast": 0.136,
    "text.distributed": 0.902,
    "image.gradient": 14.300,
    "text.gradient_overlap": 0.047,
    "entropy.scale0": 105.744,
    "entropy.scale1": 51.060,
    "entropy.scale2": 30.519,
    "entropy.candidates": 2.494,
    "text.entropy_overlap": 0.042,
    "frequency.fft": 32.793,
    "frequency.bands": 11.094,
    "frequency.statistics": 56.007,
    "frequency.de_five": 18.736,
    "residual.kb": 9.343,
    "residual.kv": 20.046,
    "scaling.peak": 16.094,
    "scaling.psnr": 8.955,
    "metadata.rules": 0.450,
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

    try:
        measurement_file = candidates[0]
        rows = json.loads(measurement_file.read_text(encoding="utf-8"))
        by_op: dict[str, list[float]] = collections.defaultdict(list)
        for row in rows:
            if row.get("status") == "completed" and isinstance(row.get("median_ms"), (int, float)):
                by_op[row["operation"]].append(float(row["median_ms"]))

        medians = {op: round(statistics.median(vals), 3) for op, vals in by_op.items() if vals}
        for op_id in list(costs.keys()):
            mapped = _BENCHMARK_MAP.get(op_id, [op_id])
            if all(m in medians for m in mapped):
                costs[op_id] = round(sum(medians[m] for m in mapped), 3)

        meta["source"] = str(measurement_file.parent.name)
    except Exception:
        pass
    return costs, meta


CONTROLLED_COSTS_MS, CONTROLLED_COST_META = load_controlled_costs()


def get_controlled_cost_ms(op_id: str) -> float:
    return float(CONTROLLED_COSTS_MS.get(op_id, 1.0))
