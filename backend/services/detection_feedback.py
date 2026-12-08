"""Step 3 -> Detection Tree feedback loop: case store, novel-attack grouping,
automatic candidate rule induction, and one-click false-positive optimization.

Design goals:
- Zero manual rule authoring required from end users.
- Built-in benign baseline features are lazily extracted once and cached so users
  never have to label negative/normal samples manually.
- Novel attacks confirmed as 'other_attack' in Step 3 are automatically grouped by
  feature similarity; users only inspect thumbnails/summary and click to add.
- High false-positive patterns automatically receive 2-3 ready-to-apply options
  (tighten threshold / add auxiliary check / disable), with one-click undo.
"""
from __future__ import annotations

from copy import deepcopy
import json
import math
from pathlib import Path
import re
import time
import uuid
from typing import Any

import numpy as np
from sklearn.cluster import AgglomerativeClustering

from config import DATA_DIR
from .detection_catalog import get_operation
from .detection_compute import ComputationSession
from .detection_costs import get_controlled_cost_ms
from .detection_patterns import (
    DEFAULT_PATTERNS,
    PIXEL_COMPLETION_OPERATIONS,
    all_of,
    normalize_rule,
    pred,
    validate_pattern,
)
from .detection_scatterplot import FULL_FEATURE_SCHEMA, PIXEL_FEATURE_SCHEMA

DEFAULT_FEEDBACK_PATH = DATA_DIR / "detection_feedback.json"
PROJECT_ROOT = Path(__file__).resolve().parents[2]

FEATURE_META: dict[str, tuple[str, str, str, str]] = {
    f"{op}.{fld}": (op, fld, label, family)
    for op, fld, label, family in FULL_FEATURE_SCHEMA
}

OP_SYMBOL_ZH = {
    "gte": "≥",
    "ge": "≥",
    "gt": ">",
    "lte": "≤",
    "le": "≤",
    "lt": "<",
    "eq": "=",
}


def _empty_store() -> dict:
    return {
        "schema_version": 1,
        "cases": {},              # sample_id -> case record
        "benign_baseline": [],    # list of { sample_name, features }
        "custom_patterns": {},    # pattern_id -> pattern dict (+ meta)
        "pattern_overrides": {},  # pattern_id -> { rule, previous_rule, disabled, updated_at, note }
    }


def _read_store(path: Path | None = None) -> dict:
    target = Path(path or DEFAULT_FEEDBACK_PATH)
    if not target.is_file():
        return _empty_store()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return _empty_store()
        base = _empty_store()
        base.update(data)
        return base
    except Exception:
        return _empty_store()


def _write_store(data: dict, path: Path | None = None) -> None:
    target = Path(path or DEFAULT_FEEDBACK_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target)


def extract_numeric_feature_map(results: dict[str, Any] | None) -> dict[str, float]:
    """Flatten computed detection_compute results into {'op.field': float}."""
    out: dict[str, float] = {}
    if not isinstance(results, dict):
        return out
    for op_id, payload in results.items():
        if not isinstance(payload, dict):
            continue
        for k, v in payload.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                continue
            fv = float(v)
            if math.isfinite(fv):
                key = f"{op_id}.{k}"
                if key in FEATURE_META:
                    out[key] = fv
    return out


def compute_pixel_features_for_image(content: bytes) -> dict[str, float]:
    """Extract complete pixel/metadata universal features for one image (fast, no OCR)."""
    session = ComputationSession(content)
    for op_id in PIXEL_COMPLETION_OPERATIONS:
        try:
            session.compute(op_id)
        except Exception:
            continue
    return extract_numeric_feature_map(session.results)


_CACHED_CSV_BASELINE: list[dict] | None = None

_CSV_TO_SCHEMA_KEY = {
    "image.gradient.max_window_gradient": "image.gradient.max_window_gradient",
    "image.gradient.high_gradient_window_ratio": "image.gradient.high_gradient_window_ratio",
    "image.gradient.high_gradient_area_ratio": "image.gradient.high_gradient_area_ratio",
    "entropy.candidates.candidate_area_ratio": "entropy.candidates.candidate_area_ratio",
    "entropy.candidates.largest_candidate_area_ratio": "entropy.candidates.largest_candidate_area_ratio",
    "entropy.unfiltered_area_ratio": "entropy.candidates.unfiltered_area_ratio",
    "frequency.bands.red.high_ratio": "frequency.bands.red_high_ratio",
    "frequency.bands.green.high_ratio": "frequency.bands.green_high_ratio",
    "frequency.bands.blue.high_ratio": "frequency.bands.blue_high_ratio",
    "frequency.bands.blue.ac_energy": "frequency.bands.blue_ac_energy",
    "frequency.statistics.red.centroid": "frequency.statistics.red_centroid",
    "frequency.statistics.blue.centroid": "frequency.statistics.blue_centroid",
    "frequency.de_five.channels.0.high_low_ratio": "frequency.de_five.red_de_five_high_low_ratio",
    "frequency.de_five.channels.2.entropy_surrogate": "frequency.de_five.blue_de_five_entropy_surrogate",
    "residual.kv.spatial.response_max": "residual.kv.kv_spatial_response_max",
    "residual.kb.spatial.response_max": "residual.kb.kb_spatial_response_max",
    "residual.kb.kb_residual_mean_abs": "residual.kb.kb_residual_mean_abs",
    "scaling.peak": "scaling.peak.peak_spectrum_percentile",
    "scaling.psnr.nearest": "scaling.psnr.down_up_psnr_db",
    "text.rules.position_click_count": "text.rules.position_click_count",
    "text.rules.matched_text_ratio": "text.rules.matched_text_ratio",
    "text.distributed.cross_box_match_count": "text.distributed.cross_box_match_count",
    "text.contrast.box_background_contrast_mean": "text.contrast.box_background_contrast_mean",
    "text.geometry.relative_box_height_mean": "text.geometry.relative_box_height_mean",
}


def _load_diverse_csv_benign_baseline() -> list[dict]:
    """Load the 772 diverse normal images (with/without text, low/high fluctuation) from feature_table.csv."""
    global _CACHED_CSV_BASELINE
    if _CACHED_CSV_BASELINE is not None:
        return _CACHED_CSV_BASELINE
    csv_path = PROJECT_ROOT / "output" / "rule_validation_20261124_v1" / "feature_table.csv"
    if not csv_path.is_file():
        _CACHED_CSV_BASELINE = []
        return _CACHED_CSV_BASELINE
    import csv
    loaded: list[dict] = []
    try:
        with csv_path.open("r", encoding="utf-8-sig") as fh:
            for idx, row in enumerate(csv.DictReader(fh)):
                if row.get("label") != "normal":
                    continue
                feats: dict[str, float] = {}
                for csv_col, schema_key in _CSV_TO_SCHEMA_KEY.items():
                    raw_val = row.get(csv_col)
                    if raw_val is None or raw_val == "":
                        continue
                    try:
                        val = float(raw_val)
                    except ValueError:
                        continue
                    if math.isfinite(val):
                        feats[schema_key] = val
                if "entropy.candidates.unfiltered_area_ratio" not in feats and "entropy.candidates.candidate_area_ratio" in feats:
                    feats["entropy.candidates.unfiltered_area_ratio"] = feats["entropy.candidates.candidate_area_ratio"]
                if len(feats) >= 10:
                    loaded.append({
                        "sample_name": f"normal_{idx}_{str(row.get('id') or '')[:8]}",
                        "features": feats,
                    })
    except Exception:
        loaded = []
    _CACHED_CSV_BASELINE = loaded
    return _CACHED_CSV_BASELINE


def ensure_benign_baseline(
    store: dict,
    *,
    path: Path | None = None,
    target_count: int = 24,
) -> list[dict]:
    """Return a rich diverse benign baseline (772 normal images covering text/no-text, low/high fluctuation)."""
    csv_base = _load_diverse_csv_benign_baseline()
    if len(csv_base) >= 50:
        return csv_base

    baseline = store.get("benign_baseline") or []
    if len(baseline) >= 8:
        return baseline

    benign_dirs = [
        PROJECT_ROOT / "data" / "datasets" / "benign_coco" / "images",
        PROJECT_ROOT / "data" / "datasets" / "ri_multimodal_injection" / "images" / "media" / "hard_benign",
    ]
    candidates: list[Path] = []
    for d in benign_dirs:
        if d.is_dir():
            imgs = sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"))
            if imgs:
                step = max(1, len(imgs) // (target_count // 2))
                candidates.extend(imgs[::step][: target_count // 2])
    if not candidates:
        return baseline

    new_baseline: list[dict] = []
    for p in candidates[:target_count]:
        try:
            feats = compute_pixel_features_for_image(p.read_bytes())
            if len(feats) >= 6:
                new_baseline.append({"sample_name": p.name, "features": feats})
        except Exception:
            continue
    if new_baseline:
        store["benign_baseline"] = new_baseline
        _write_store(store, path)
    return new_baseline


def _eval_rule_on_feature_map(rule: dict, feats: dict[str, float]) -> bool | None:
    norm = normalize_rule(rule)
    kind = norm["kind"]
    if kind == "predicate":
        key = f"{norm['operation']}.{norm['field']}"
        val = feats.get(key)
        if val is None or not math.isfinite(val):
            return None
        thresh = float(norm["value"])
        op = norm["operator"]
        if op in ("gte", "ge"):
            return val >= thresh
        if op == "gt":
            return val > thresh
        if op in ("lte", "le"):
            return val <= thresh
        if op == "lt":
            return val < thresh
        if op == "eq":
            return val == thresh
        return None
    vals = [_eval_rule_on_feature_map(c, feats) for c in norm["children"]]
    if kind == "all":
        if any(v is False for v in vals):
            return False
        if all(v is True for v in vals):
            return True
        return None
    if any(v is True for v in vals):
        return True
    if all(v is False for v in vals):
        return False
    return None


def describe_rule_zh(rule: dict) -> str:
    """Produce a concise, human-readable Chinese description of a pattern rule."""
    norm = normalize_rule(rule)
    if norm["kind"] == "predicate":
        key = f"{norm['operation']}.{norm['field']}"
        label = FEATURE_META[key][2] if key in FEATURE_META else norm["field"]
        sym = OP_SYMBOL_ZH.get(norm["operator"], norm["operator"])
        val = norm["value"]
        val_str = f"{int(val)}" if abs(val - round(val)) < 1e-6 else f"{val:.4g}"
        return f"{label} {sym} {val_str}"
    joiner = " 且 " if norm["kind"] == "all" else " 或 "
    return joiner.join(describe_rule_zh(c) for c in norm["children"])


def _best_single_predicate(
    pos_maps: list[dict[str, float]],
    neg_maps: list[dict[str, float]],
    *,
    allowed_keys: list[str] | None = None,
    prefer_cheap: bool = True,
) -> list[dict]:
    """Rank single-feature predicates separating pos_maps from neg_maps."""
    keys = allowed_keys if allowed_keys is not None else list(FEATURE_META.keys())
    scored: list[dict] = []

    for key in keys:
        if key not in FEATURE_META:
            continue
        op_id, field, label, family = FEATURE_META[key]
        pos_v = [m[key] for m in pos_maps if key in m and math.isfinite(m[key])]
        neg_v = [m[key] for m in neg_maps if key in m and math.isfinite(m[key])]
        if not pos_v or not neg_v:
            continue

        pos_med = float(np.median(pos_v))
        neg_med = float(np.median(neg_v))
        if abs(pos_med - neg_med) < 1e-9 and abs(float(np.mean(pos_v)) - float(np.mean(neg_v))) < 1e-9:
            continue

        operator = "gte" if pos_med >= neg_med else "lte"
        uniq = sorted(set(pos_v + neg_v))
        if len(uniq) == 1:
            continue
        thresholds = [(uniq[i] + uniq[i + 1]) * 0.5 for i in range(len(uniq) - 1)]
        # Also include tight boundary around pos min/max
        if operator == "gte":
            thresholds.append(min(pos_v))
        else:
            thresholds.append(max(pos_v))

        best_local = None
        for t in thresholds:
            if operator == "gte":
                tp = sum(1 for v in pos_v if v >= t)
                fp = sum(1 for v in neg_v if v >= t)
            else:
                tp = sum(1 for v in pos_v if v <= t)
                fp = sum(1 for v in neg_v if v <= t)
            recall = tp / len(pos_v)
            fpr = fp / len(neg_v)
            precision = tp / max(1, tp + fp)
            f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
            # Favor high recall + low false-positive rate
            score = recall * 0.55 + (1.0 - fpr) * 0.45 + f1 * 0.25
            if prefer_cheap:
                cost = get_controlled_cost_ms(op_id)
                score -= min(0.08, cost / 5000.0)
            if best_local is None or score > best_local["score"]:
                best_local = {
                    "key": key,
                    "operation": op_id,
                    "field": field,
                    "label": label,
                    "family": family,
                    "operator": operator,
                    "threshold": round(float(t), 6),
                    "rule": pred(op_id, field, operator, round(float(t), 6)),
                    "tp": tp,
                    "pos_total": len(pos_v),
                    "fp": fp,
                    "neg_total": len(neg_v),
                    "recall": round(recall, 4),
                    "fpr": round(fpr, 4),
                    "score": round(score, 4),
                    "op_cost_ms": round(get_controlled_cost_ms(op_id), 2),
                }
        if best_local is not None:
            scored.append(best_local)

    scored.sort(key=lambda x: (-x["score"], x["fp"], -x["tp"], x["op_cost_ms"]))
    return scored


def _evaluate_rule_stats(rule: dict, pos_maps: list[dict[str, float]], neg_maps: list[dict[str, float]]) -> dict:
    tp = sum(1 for m in pos_maps if _eval_rule_on_feature_map(rule, m) is True)
    fp = sum(1 for m in neg_maps if _eval_rule_on_feature_map(rule, m) is True)
    return {
        "tp": tp,
        "pos_total": len(pos_maps),
        "fp": fp,
        "neg_total": len(neg_maps),
        "recall": round(tp / len(pos_maps), 4) if pos_maps else 0.0,
        "fpr": round(fp / len(neg_maps), 4) if neg_maps else 0.0,
    }


def _collect_rule_keys(rule: dict) -> list[str]:
    norm = normalize_rule(rule)
    if norm["kind"] == "predicate":
        return [f"{norm['operation']}.{norm['field']}"]
    out: list[str] = []
    for c in norm.get("children", []):
        for k in _collect_rule_keys(c):
            if k not in out:
                out.append(k)
    return out


# ---------------- Public Store Operations ----------------

def get_active_pattern_overrides(path: Path | None = None) -> dict:
    """Return custom patterns, rule overrides, and disabled IDs for build_pattern_registry."""
    store = _read_store(path)
    return {
        "custom_patterns": deepcopy(store.get("custom_patterns") or {}),
        "pattern_overrides": deepcopy(store.get("pattern_overrides") or {}),
    }


def record_case_feedback(
    *,
    sample_id: str,
    verdict: str,
    attack_type: str | None = None,
    matched_pattern: str | None = None,
    sample_name: str = "",
    source: str = "",
    case_id: str | None = None,
    features: dict[str, float] | None = None,
    image_bytes: bytes | None = None,
    effective_interventions: list[str] | None = None,
    path: Path | None = None,
) -> dict:
    """Save a Step 3 human review verdict into the persistent feedback case library."""
    if verdict not in ("confirmed_attack", "false_positive", "uncertain"):
        raise ValueError("verdict must be confirmed_attack, false_positive, or uncertain")
    if not sample_id:
        raise ValueError("sample_id is required")

    store = _read_store(path)
    existing = store["cases"].get(sample_id) or {}
    feat_map = dict(existing.get("features") or {})
    if isinstance(features, dict):
        for k, v in features.items():
            if k in FEATURE_META and isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
                feat_map[k] = float(v)

    # Lazily complete pixel features for this single confirmed/FP case if incomplete
    if len(feat_map) < 6 and image_bytes:
        try:
            computed = compute_pixel_features_for_image(image_bytes)
            for k, v in computed.items():
                feat_map.setdefault(k, v)
        except Exception:
            pass

    resolved_case_id = case_id or existing.get("case_id")
    record = {
        "sample_id": sample_id,
        "sample_name": sample_name or existing.get("sample_name") or sample_id[:12],
        "verdict": verdict,
        "attack_type": attack_type if verdict == "confirmed_attack" else None,
        "matched_pattern": matched_pattern or existing.get("matched_pattern"),
        "source": source or existing.get("source") or "",
        "case_id": resolved_case_id,
        "image_url": f"/api/interventions/cases/{resolved_case_id}/images/original" if resolved_case_id else existing.get("image_url"),
        "features": feat_map,
        "effective_interventions": list(effective_interventions or existing.get("effective_interventions") or []),
        "updated_at": time.time(),
    }
    store["cases"][sample_id] = record
    _write_store(store, path)
    return {
        "case": record,
        "summary": get_feedback_summary(path=path),
    }


def _group_novel_cases(novel_cases: list[dict], baseline_maps: list[dict[str, float]]) -> list[dict]:
    """Automatically cluster confirmed 'other_attack' cases by feature similarity."""
    if not novel_cases:
        return []

    # Build comparable feature matrix across novel cases using pixel schema
    schema_keys = [f"{op}.{fld}" for op, fld, _, _ in PIXEL_FEATURE_SCHEMA]
    valid_keys = [
        k for k in schema_keys
        if all(k in (c.get("features") or {}) for c in novel_cases)
    ]

    if len(novel_cases) <= 2 or len(valid_keys) < 2:
        groups_raw = [novel_cases]
    else:
        mat = np.array([[c["features"][k] for k in valid_keys] for c in novel_cases], dtype=float)
        base_mat = np.array(
            [[m[k] for k in valid_keys] for m in baseline_maps if all(k in m for k in valid_keys)],
            dtype=float,
        )
        ref = base_mat if base_mat.shape[0] >= 4 else mat
        med = np.median(ref, axis=0)
        q75, q25 = np.percentile(ref, [75, 25], axis=0)
        iqr = (q75 - q25) / 1.349
        std = np.std(ref, axis=0)
        scale = np.where(iqr > 1e-6, iqr, np.where(std > 1e-6, std, 1.0))
        z = np.clip((mat - med) / scale, -5.0, 5.0)
        # Emphasize strong deviation directions (|z| >= 1.2) and down-weight background jitter
        # so same-attack images on different backgrounds cluster cleanly together while
        # distinct attack mechanisms still separate by direction.
        weighted_z = np.where(np.abs(z) >= 1.2, z, z * 0.25)
        norms = np.linalg.norm(weighted_z, axis=1, keepdims=True)
        try:
            if np.all(norms > 1e-6):
                clustering = AgglomerativeClustering(
                    n_clusters=None,
                    metric="cosine",
                    distance_threshold=0.45,
                    linkage="average",
                )
                labels = clustering.fit_predict(weighted_z)
            else:
                clustering = AgglomerativeClustering(
                    n_clusters=None,
                    distance_threshold=max(3.0, math.sqrt(len(valid_keys)) * 1.05),
                    linkage="average",
                )
                labels = clustering.fit_predict(z)
        except Exception:
            labels = np.zeros(len(novel_cases), dtype=int)

        buckets: dict[int, list[dict]] = {}
        for case, lbl in zip(novel_cases, labels):
            buckets.setdefault(int(lbl), []).append(case)
        groups_raw = sorted(buckets.values(), key=lambda g: -len(g))

    groups_out: list[dict] = []
    for idx, grp in enumerate(groups_raw, 1):
        pos_maps = [c.get("features") or {} for c in grp if c.get("features")]
        proposal = _build_new_pattern_proposal(pos_maps, baseline_maps, default_label=f"新攻击模式 #{idx}") if pos_maps else None

        # Collect common effective interventions from Step 3
        iv_counts: dict[str, int] = {}
        for c in grp:
            for iv in (c.get("effective_interventions") or []):
                iv_counts[iv] = iv_counts.get(iv, 0) + 1
        common_ivs = [k for k, _ in sorted(iv_counts.items(), key=lambda kv: -kv[1])[:2]]

        bt = (proposal or {}).get("backtest") or {}
        groups_out.append({
            "group_id": f"novel_group_{idx}",
            "suggested_label": f"新攻击模式 #{idx}",
            "count": len(grp),
            "ready_to_add": (
                len(grp) >= 5
                and proposal is not None
                and bt.get("fp", 1) == 0
                and bt.get("tp", 0) >= 4
            ),
            "sample_ids": [c["sample_id"] for c in grp],
            "samples": [
                {
                    "sample_id": c["sample_id"],
                    "sample_name": c["sample_name"],
                    "image_url": c.get("image_url"),
                }
                for c in grp[:6]
            ],
            "common_interventions": common_ivs,
            "proposal": proposal,
        })
    return groups_out


def _build_new_pattern_proposal(
    pos_maps: list[dict[str, float]],
    neg_maps: list[dict[str, float]],
    *,
    default_label: str,
) -> dict | None:
    if not pos_maps or not neg_maps:
        return None
    ranked = _best_single_predicate(pos_maps, neg_maps, prefer_cheap=True)
    if not ranked:
        return None

    best = ranked[0]
    chosen_rule = deepcopy(best["rule"])
    # For small positive sets (2-5 samples), add a gentle generalization margin toward
    # the normal median so unseen attacks slightly milder than the first few samples
    # are not missed, while keeping baseline FPR controlled (<= 22%).
    if len(pos_maps) < 6:
        b_key = best["key"]
        b_op = best["operator"]
        neg_vals = [m[b_key] for m in neg_maps if b_key in m and math.isfinite(m[b_key])]
        if len(neg_vals) >= 10:
            q25, q50, q75 = np.percentile(neg_vals, [25, 50, 75])
            iqr = max(float(q75 - q25), 1e-6)
            margin = 0.20 * iqr
            orig_thr = float(chosen_rule["value"])
            relaxed_thr = (orig_thr - margin) if b_op == "gte" else (orig_thr + margin)
            # Only move toward normal median, never past it
            if (b_op == "gte" and relaxed_thr > q50) or (b_op == "lte" and relaxed_thr < q50):
                cand_rule = deepcopy(chosen_rule)
                cand_rule["value"] = round(relaxed_thr, 6)
                cand_stats = _evaluate_rule_stats(cand_rule, pos_maps, neg_maps)
                if cand_stats["fpr"] <= 0.22 and cand_stats["tp"] >= best["tp"]:
                    chosen_rule = cand_rule

    chosen_stats = _evaluate_rule_stats(chosen_rule, pos_maps, neg_maps)
    family = best["family"]

    # Only chain a 2-feature AND when single-feature FPR is high (> 18%) to avoid overfitting
    # small sample groups (Step 2 + Step 3 filter moderate Step 1 false positives).
    if chosen_stats["fpr"] > 0.18 and len(ranked) >= 2:
        best_pair = None
        for i in range(min(5, len(ranked))):
            for j in range(i + 1, min(6, len(ranked))):
                r1, r2 = ranked[i], ranked[j]
                if r1["key"] == r2["key"]:
                    continue
                pair_rule = all_of(r1["rule"], r2["rule"])
                st = _evaluate_rule_stats(pair_rule, pos_maps, neg_maps)
                if st["tp"] < chosen_stats["tp"]:
                    continue
                if st["fp"] < chosen_stats["fp"]:
                    pair_score = st["recall"] * 0.6 + (1.0 - st["fpr"]) * 0.4
                    if best_pair is None or pair_score > best_pair[0]:
                        best_pair = (pair_score, pair_rule, st, r1["family"])
        if best_pair is not None:
            _, chosen_rule, chosen_stats, family = best_pair

    top_feats = [
        {"feature": r["key"], "label": r["label"], "operator": r["operator"], "threshold": r["threshold"]}
        for r in ranked[:3]
    ]
    return {
        "suggested_label": default_label,
        "family": family,
        "rule": chosen_rule,
        "rule_text": describe_rule_zh(chosen_rule),
        "backtest": chosen_stats,
        "top_features": top_feats,
    }


def get_feedback_summary(path: Path | None = None) -> dict:
    """Return per-pattern confirmed/FP counts, auto-grouped novel attacks, and active overrides."""
    store = _read_store(path)
    cases = list((store.get("cases") or {}).values())
    overrides = store.get("pattern_overrides") or {}
    custom_patterns = store.get("custom_patterns") or {}

    # Aggregate confirmed / FP counts per pattern
    pattern_stats: dict[str, dict] = {}
    novel_cases: list[dict] = []

    for c in cases:
        verdict = c.get("verdict")
        mp = c.get("matched_pattern")
        atype = c.get("attack_type")

        if verdict == "false_positive" and mp:
            st = pattern_stats.setdefault(mp, {"confirmed": 0, "false_positive": 0})
            st["false_positive"] += 1
        elif verdict == "confirmed_attack":
            if atype == "other_attack" or (not atype and not mp):
                novel_cases.append(c)
            else:
                target_pid = atype or mp
                if target_pid:
                    st = pattern_stats.setdefault(target_pid, {"confirmed": 0, "false_positive": 0})
                    st["confirmed"] += 1

    for pid, st in pattern_stats.items():
        total = st["confirmed"] + st["false_positive"]
        st["total_reviewed"] = total
        st["fp_rate"] = round(st["false_positive"] / total, 4) if total else 0.0
        st["needs_optimization"] = total >= 6 and st["false_positive"] >= 5 and st["fp_rate"] >= 0.35
        ov = overrides.get(pid) or {}
        st["is_disabled"] = bool(ov.get("disabled"))
        st["is_modified"] = bool(ov.get("rule"))
        st["can_undo"] = bool(ov.get("previous_rule")) or bool(ov.get("disabled"))

    baseline_maps: list[dict[str, float]] = []
    if novel_cases:
        baseline_entries = ensure_benign_baseline(store, path=path)
        baseline_maps = [e["features"] for e in baseline_entries if e.get("features")]
        # Also include confirmed FPs as extra negative references
        for c in cases:
            if c.get("verdict") == "false_positive" and c.get("features"):
                baseline_maps.append(c["features"])

    novel_groups = _group_novel_cases(novel_cases, baseline_maps)

    return {
        "schema_version": 1,
        "total_cases": len(cases),
        "novel_case_count": len(novel_cases),
        "pattern_stats": pattern_stats,
        "novel_groups": novel_groups,
        "custom_pattern_ids": list(custom_patterns.keys()),
        "disabled_pattern_ids": [pid for pid, ov in overrides.items() if ov.get("disabled")],
        "modified_pattern_ids": [pid for pid, ov in overrides.items() if ov.get("rule")],
    }


def propose_pattern_optimizations(pattern_id: str, *, path: Path | None = None) -> dict:
    """Generate 2-3 one-click optimization options for a pattern with false positives."""
    from .detection_patterns import build_pattern_registry

    store = _read_store(path)
    registry = build_pattern_registry(include_feedback=True, feedback_path=path)
    if pattern_id not in registry:
        raise ValueError(f"Unknown pattern_id: {pattern_id}")
    pattern = registry[pattern_id]
    current_rule = pattern["rule"]
    ov = (store.get("pattern_overrides") or {}).get(pattern_id) or {}

    cases = list((store.get("cases") or {}).values())
    fp_maps = [
        c["features"] for c in cases
        if c.get("verdict") == "false_positive" and c.get("matched_pattern") == pattern_id and c.get("features")
    ]
    tp_maps = [
        c["features"] for c in cases
        if c.get("verdict") == "confirmed_attack"
        and (c.get("attack_type") == pattern_id or c.get("matched_pattern") == pattern_id)
        and c.get("features")
    ]
    baseline_entries = ensure_benign_baseline(store, path=path)
    benign_maps = [e["features"] for e in baseline_entries if e.get("features")]
    neg_pool = fp_maps if fp_maps else benign_maps

    options: list[dict] = []
    cur_keys = _collect_rule_keys(current_rule)

    # Option 1: Tighten threshold on the pattern's existing primary feature
    if cur_keys and neg_pool:
        if tp_maps:
            ranked_same = _best_single_predicate(tp_maps, fp_maps + benign_maps, allowed_keys=cur_keys, prefer_cheap=False)
            if ranked_same:
                cand = ranked_same[0]
                fp_before = sum(1 for m in fp_maps if _eval_rule_on_feature_map(current_rule, m) is True) if fp_maps else 0
                fp_after = sum(1 for m in fp_maps if _eval_rule_on_feature_map(cand["rule"], m) is True) if fp_maps else 0
                tp_kept = sum(1 for m in tp_maps if _eval_rule_on_feature_map(cand["rule"], m) is True)
                options.append({
                    "option_id": "tighten_threshold",
                    "title": "收紧当前判断门槛（推荐）",
                    "action": "update_rule",
                    "rule": cand["rule"],
                    "rule_text": describe_rule_zh(cand["rule"]),
                    "impact_text": (
                        f"预计消除 {max(0, fp_before - fp_after)}/{len(fp_maps)} 个误报，保留 {tp_kept}/{len(tp_maps)} 个真攻击"
                        if fp_maps else f"在内置正常样本中误报 {cand['fp']}/{cand['neg_total']}"
                    ),
                    "added_cost_ms": 0.0,
                })
        elif fp_maps:
            # No TP cases yet: tighten threshold just past max (or below min) of FP values
            key0 = cur_keys[0]
            op_id, fld, _, _ = FEATURE_META[key0]
            fp_vals = [m[key0] for m in fp_maps if key0 in m]
            norm = normalize_rule(current_rule)
            orig_op = norm["operator"] if norm["kind"] == "predicate" else "gte"
            if fp_vals:
                if orig_op in ("gte", "ge", "gt"):
                    new_t = round(max(fp_vals) * 1.05 + 1e-4, 6)
                    new_rule = pred(op_id, fld, "gte", new_t)
                else:
                    new_t = round(min(fp_vals) * 0.95 - 1e-4, 6)
                    new_rule = pred(op_id, fld, "lte", new_t)
                options.append({
                    "option_id": "tighten_threshold",
                    "title": "收紧当前判断门槛（推荐）",
                    "action": "update_rule",
                    "rule": new_rule,
                    "rule_text": describe_rule_zh(new_rule),
                    "impact_text": f"阈值上调越过已核实的 {len(fp_vals)} 个误报样本（零额外计算耗时）",
                    "added_cost_ms": 0.0,
                })

    # Option 2: Append one auxiliary distinguishing feature (AND)
    other_keys = [k for k in FEATURE_META if k not in cur_keys]
    if tp_maps and fp_maps and other_keys:
        aux_ranked = _best_single_predicate(tp_maps, fp_maps, allowed_keys=other_keys, prefer_cheap=True)
        if aux_ranked:
            aux = aux_ranked[0]
            combined = all_of(current_rule, aux["rule"])
            fp_before = sum(1 for m in fp_maps if _eval_rule_on_feature_map(current_rule, m) is True)
            fp_after = sum(1 for m in fp_maps if _eval_rule_on_feature_map(combined, m) is True)
            tp_kept = sum(1 for m in tp_maps if _eval_rule_on_feature_map(combined, m) is True)
            options.append({
                "option_id": "add_auxiliary_check",
                "title": f"追加辅助核验（{aux['label']}）",
                "action": "update_rule",
                "rule": combined,
                "rule_text": describe_rule_zh(combined),
                "impact_text": f"预计消除 {max(0, fp_before - fp_after)}/{len(fp_maps)} 个误报，保留 {tp_kept}/{len(tp_maps)} 个真攻击（约增 {aux['op_cost_ms']} ms）",
                "added_cost_ms": aux["op_cost_ms"],
            })

    # Option 3: Disable (or re-enable) this pattern
    if ov.get("disabled"):
        options.append({
            "option_id": "enable_pattern",
            "title": "重新启用该模式",
            "action": "enable",
            "rule": current_rule,
            "rule_text": describe_rule_zh(current_rule),
            "impact_text": "恢复该模式参与检测树前置匹配",
            "added_cost_ms": 0.0,
        })
    else:
        options.append({
            "option_id": "disable_pattern",
            "title": "暂时停用该模式",
            "action": "disable",
            "rule": None,
            "rule_text": "从检测树暂时移除，样本交由通用检测处理",
            "impact_text": "彻底停止该模式产生误报，随时可重新启用",
            "added_cost_ms": 0.0,
        })

    return {
        "pattern_id": pattern_id,
        "label": pattern["label"],
        "current_rule_text": describe_rule_zh(current_rule),
        "confirmed_count": len(tp_maps),
        "fp_count": len(fp_maps),
        "is_disabled": bool(ov.get("disabled")),
        "can_undo": bool(ov.get("previous_rule")) or bool(ov.get("disabled")),
        "options": options,
    }


def apply_new_pattern(
    *,
    label: str,
    rule: dict,
    family: str = "custom",
    sample_ids: list[str] | None = None,
    path: Path | None = None,
) -> dict:
    """Create a new candidate pattern from confirmed novel attacks and register it on the tree."""
    clean_label = (label or "").strip()
    if not clean_label:
        raise ValueError("模式名称不能为空")
    slug = re.sub(r"[^a-z0-9]+", "_", clean_label.lower()).strip("_")
    pid = f"custom.{slug or 'pattern'}_{uuid.uuid4().hex[:6]}"
    pattern_raw = {
        "id": pid,
        "label": clean_label,
        "family": family if family in ("pixel", "text") else "custom",
        "rule": rule,
        "status": "candidate_rule",
        "source": "step3_feedback_induced",
    }
    validated = validate_pattern(pattern_raw)

    store = _read_store(path)
    store["custom_patterns"][pid] = {
        **validated,
        "created_at": time.time(),
        "seed_sample_ids": list(sample_ids or []),
    }
    # Re-tag those seed novel cases under the newly created pattern_id so they leave the 'novel' queue
    for sid in (sample_ids or []):
        if sid in store["cases"]:
            store["cases"][sid]["attack_type"] = pid
    _write_store(store, path)
    return {"pattern": validated, "summary": get_feedback_summary(path=path)}


def apply_pattern_optimization(
    *,
    pattern_id: str,
    action: str,
    rule: dict | None = None,
    note: str = "",
    path: Path | None = None,
) -> dict:
    """Apply a one-click optimization (update_rule / disable / enable) with undo snapshot."""
    from .detection_patterns import build_pattern_registry

    registry = build_pattern_registry(include_feedback=True, feedback_path=path)
    if pattern_id not in registry:
        raise ValueError(f"Unknown pattern_id: {pattern_id}")

    store = _read_store(path)
    ov = dict((store.get("pattern_overrides") or {}).get(pattern_id) or {})

    if action == "update_rule":
        if not isinstance(rule, dict):
            raise ValueError("rule is required for update_rule")
        validate_pattern({**registry[pattern_id], "rule": rule})
        ov["previous_rule"] = deepcopy(registry[pattern_id]["rule"])
        ov["rule"] = deepcopy(rule)
        ov["disabled"] = False
        ov["note"] = note or "step3_fp_optimization"
        ov["updated_at"] = time.time()
    elif action == "disable":
        ov["disabled"] = True
        ov["updated_at"] = time.time()
    elif action == "enable":
        ov["disabled"] = False
        ov["updated_at"] = time.time()
    else:
        raise ValueError(f"Unsupported action: {action}")

    store["pattern_overrides"][pattern_id] = ov
    _write_store(store, path)
    return {"pattern_id": pattern_id, "override": ov, "summary": get_feedback_summary(path=path)}


def undo_pattern_change(pattern_id: str, *, path: Path | None = None) -> dict:
    """Revert the last rule modification or disable state for a pattern."""
    store = _read_store(path)
    overrides = store.get("pattern_overrides") or {}
    custom = store.get("custom_patterns") or {}

    if pattern_id in custom and pattern_id not in overrides:
        # Undo newly added custom pattern -> remove it
        del custom[pattern_id]
        _write_store(store, path)
        return {"pattern_id": pattern_id, "reverted": "removed_custom_pattern", "summary": get_feedback_summary(path=path)}

    ov = overrides.get(pattern_id)
    if not ov:
        raise ValueError("该模式没有可撤销的修改记录")
    if ov.get("disabled"):
        ov["disabled"] = False
    elif ov.get("previous_rule"):
        ov["rule"] = ov.pop("previous_rule")
    else:
        overrides.pop(pattern_id, None)
    _write_store(store, path)
    return {"pattern_id": pattern_id, "reverted": "restored_previous", "summary": get_feedback_summary(path=path)}
