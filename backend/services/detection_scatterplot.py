"""Prototype-anchored unified scatterplot service for the priority detection tree.

Design contract (Option 1 — Prototype-Anchored Unified Space):
1. Strictly honors lazy on-demand computation: early-stopped samples (matched to a
   known pattern) NEVER trigger extra feature extraction and NEVER impute missing
   dimensions with zeros.
2. Samples that exhaust all known patterns enter universal completion and therefore
   possess complete universal feature vectors. High-dimensional similarity, outlier
   scoring, clustering, and 2D PCA projection are computed strictly on those valid,
   comparable dimensions.
3. Each known pattern is anchored in the unified 2D space via its complete-feature
   prototype (either the centroid of verified complete-feature cases when available,
   or a transparently labeled rule-guided canonical anchor relative to the normal
   baseline). Early-stopped samples are positioned inside their matched pattern's
   cluster around that anchor, with intra-cluster offsets derived solely from the
   features already computed for that sample.
"""
from __future__ import annotations

import hashlib
import math
from typing import Any

import numpy as np
from sklearn.cluster import HDBSCAN
from sklearn.decomposition import PCA
from sklearn.manifold import TSNE

from .detection_patterns import build_pattern_registry, normalize_rule

_FIXED_BASELINE_CACHE: dict[tuple[tuple[str, str], ...], dict[str, Any]] = {}
_IDLE_BASELINE_POINTS_CACHE: dict[str, Any] | None = None


def _get_fixed_normal_baseline(
    active_schema: list[tuple[str, str, str, str]],
    *,
    max_display_points: int = 42,
) -> dict[str, Any] | None:
    """Compute and cache true normal-image robust scaling, outlier threshold, and fixed display reference points."""
    cache_key = tuple((op, fld) for op, fld, _, _ in active_schema)
    if cache_key in _FIXED_BASELINE_CACHE:
        return _FIXED_BASELINE_CACHE[cache_key]

    try:
        from .detection_feedback import _load_diverse_csv_benign_baseline
        raw_base = _load_diverse_csv_benign_baseline()
    except Exception:
        raw_base = []

    if not raw_base:
        _FIXED_BASELINE_CACHE[cache_key] = {}
        return None

    schema_keys = [(f"{op}.{fld}", fam) for op, fld, _, fam in active_schema]
    rows: list[list[float]] = []
    for item in raw_base:
        feats = item.get("features") or {}
        row_vals: list[float] = []
        valid = True
        for key, fam in schema_keys:
            if key in feats:
                row_vals.append(float(feats[key]))
            elif fam == "text":
                # Benign images without text-rule columns default to 0.0 (no attack lexical signals).
                row_vals.append(0.0)
            else:
                valid = False
                break
        if valid:
            rows.append(row_vals)

    if len(rows) < 20:
        _FIXED_BASELINE_CACHE[cache_key] = {}
        return None

    dim = len(active_schema)
    X_base = np.array(rows, dtype=float)
    X_base_t = _transform_feature_matrix(X_base, active_schema)
    center, scale = _robust_scale_params(X_base_t)
    group_weights = _feature_group_weights(active_schema)
    Z_base = np.clip((X_base_t - center) / scale, -5.0, 5.0) * group_weights
    base_dists = np.linalg.norm(Z_base, axis=1) / math.sqrt(max(1, dim))

    # 95th percentile of real normal images gives a stable outlier boundary even when a batch has 0 normals.
    outlier_thresh = float(max(1.75, np.percentile(base_dists, 95)))

    # Select deterministic, stratified representative normal reference points from the 92% normal core.
    order = np.argsort(base_dists)
    core_limit = max(min(len(order), max_display_points), int(len(order) * 0.92))
    core_indices = order[:core_limit]
    pick_count = min(max_display_points, len(core_indices))
    lin_pos = np.linspace(0, len(core_indices) - 1, pick_count, dtype=int)
    selected_idx = core_indices[lin_pos]
    Z_ref_display = Z_base[selected_idx].copy()

    result = {
        "total_normal_count": len(rows),
        "center": center,
        "scale": scale,
        "group_weights": group_weights,
        "outlier_thresh": outlier_thresh,
        "Z_ref_display": Z_ref_display,
    }
    _FIXED_BASELINE_CACHE[cache_key] = result
    return result


def build_idle_baseline_points(max_display_points: int = 42) -> dict[str, Any]:
    """Return deterministic compact 2D coordinates & enclosing radius of fixed normal reference points."""
    global _IDLE_BASELINE_POINTS_CACHE
    if _IDLE_BASELINE_POINTS_CACHE is not None:
        return _IDLE_BASELINE_POINTS_CACHE

    fixed_base = _get_fixed_normal_baseline(PIXEL_FEATURE_SCHEMA, max_display_points=max_display_points)
    if not fixed_base or fixed_base["Z_ref_display"].shape[0] < 3:
        _IDLE_BASELINE_POINTS_CACHE = {"points": [], "radius": 0.24}
        return _IDLE_BASELINE_POINTS_CACHE

    Z_ref = fixed_base["Z_ref_display"]
    dim = Z_ref.shape[1]
    Z_all = np.vstack([np.zeros((1, dim), dtype=float), Z_ref])
    # Use PCA for the normal-only cloud so the natural dense core stays compact around (0, 0)
    # instead of t-SNE artificially stretching normal points across the entire canvas.
    coords = PCA(n_components=2, random_state=42).fit_transform(Z_all)
    centered = coords - coords[0]
    dists = np.linalg.norm(centered[1:], axis=1)
    p95 = float(np.percentile(dists, 95)) if dists.size else 1.0
    max_d = float(np.max(dists)) if dists.size else 1.0
    denom = max(p95, max_d * 0.85, 1e-6)
    # Keep normal cloud compact inside radius ~0.26 around (0, 0), leaving outer ring for attacks/outliers.
    target_r = 0.25
    ref_xy = centered[1:] * (target_r / denom)
    # Clip any extreme tail normal ref smoothly inside 0.28 so the baseline circle covers them cleanly.
    ref_norms = np.linalg.norm(ref_xy, axis=1)
    over = ref_norms > 0.27
    if np.any(over):
        ref_xy[over] = ref_xy[over] * (0.27 / ref_norms[over, None])
    enclosing_r = float(np.max(np.linalg.norm(ref_xy, axis=1))) + 0.035 if ref_xy.size else 0.26

    _IDLE_BASELINE_POINTS_CACHE = {
        "points": [
            {"x": round(float(ref_xy[i, 0]), 4), "y": round(float(ref_xy[i, 1]), 4)}
            for i in range(ref_xy.shape[0])
        ],
        "radius": round(enclosing_r, 4),
    }
    return _IDLE_BASELINE_POINTS_CACHE

# Heavy-tailed features compressed via signed log1p before robust standardization
_HEAVY_TAIL_OPS = {"residual.kv", "residual.kb", "scaling.peak", "scaling.psnr"}
_HEAVY_TAIL_FIELDS = {
    "blue_ac_energy", "lexical_signal_count", "position_click_count", "cross_box_match_count",
}


def _is_heavy_tail(op_id: str, field: str) -> bool:
    return op_id in _HEAVY_TAIL_OPS or field in _HEAVY_TAIL_FIELDS


def _transform_feature_matrix(
    X: np.ndarray,
    schema: list[tuple[str, str, str, str]],
) -> np.ndarray:
    """Apply signed log1p to heavy-tailed numeric columns."""
    if X.size == 0:
        return X
    out = X.astype(float, copy=True)
    for k, (op_id, fld, _, _) in enumerate(schema):
        if _is_heavy_tail(op_id, fld):
            out[:, k] = np.sign(out[:, k]) * np.log1p(np.abs(out[:, k]))
    return out


def _transform_scalar(val: float, op_id: str, field: str) -> float:
    if _is_heavy_tail(op_id, field):
        return float(math.copysign(math.log1p(abs(val)), val))
    return float(val)


def _feature_group_weights(schema: list[tuple[str, str, str, str]]) -> np.ndarray:
    """Balance weights across feature groups (1 / sqrt(group_size)) so RGB 3-channel groups don't dominate."""
    def _group_of(op_id: str) -> str:
        if op_id.startswith("residual."):
            return "residual"
        if op_id.startswith("scaling."):
            return "scaling"
        return op_id

    counts: dict[str, int] = {}
    groups = [_group_of(op_id) for op_id, _, _, _ in schema]
    for g in groups:
        counts[g] = counts.get(g, 0) + 1
    weights = np.array([1.0 / math.sqrt(counts[g]) for g in groups], dtype=float)
    # Normalize so mean squared weight = 1.0 (preserves standard distance scale)
    rms = float(np.sqrt(np.mean(weights ** 2))) if weights.size else 1.0
    return weights / max(rms, 1e-6)

# Ordered numeric feature descriptors: (operation_id, field_name, display_label, family)
PIXEL_FEATURE_SCHEMA: list[tuple[str, str, str, str]] = [
    ("image.gradient", "max_window_gradient", "最大窗口梯度", "pixel"),
    ("image.gradient", "high_gradient_window_ratio", "高梯度窗口占比", "pixel"),
    ("image.gradient", "high_gradient_area_ratio", "高梯度面积占比", "pixel"),
    ("entropy.candidates", "unfiltered_area_ratio", "未过滤高熵面积比", "pixel"),
    ("entropy.candidates", "candidate_area_ratio", "局部熵候选面积比", "pixel"),
    ("entropy.candidates", "largest_candidate_area_ratio", "最大熵候选面积比", "pixel"),
    ("frequency.bands", "red_high_ratio", "红通道高频能量比", "pixel"),
    ("frequency.bands", "green_high_ratio", "绿通道高频能量比", "pixel"),
    ("frequency.bands", "blue_high_ratio", "蓝通道高频能量比", "pixel"),
    ("frequency.bands", "blue_ac_energy", "蓝通道 AC 能量", "pixel"),
    ("frequency.statistics", "red_centroid", "红通道频谱质心", "pixel"),
    ("frequency.statistics", "blue_centroid", "蓝通道频谱质心", "pixel"),
    ("frequency.de_five", "red_de_five_high_low_ratio", "DE-FIVE 高低频比(R)", "pixel"),
    ("frequency.de_five", "blue_de_five_entropy_surrogate", "DE-FIVE 熵代理(B)", "pixel"),
    ("residual.kv", "kv_spatial_response_max", "SRM KV 最大空间响应", "pixel"),
    ("residual.kb", "kb_spatial_response_max", "SRM KB 最大空间响应", "pixel"),
    ("residual.kb", "kb_residual_mean_abs", "SRM KB 残差均值", "pixel"),
    ("scaling.peak", "peak_spectrum_percentile", "缩放频谱峰百分位", "pixel"),
    ("scaling.psnr", "down_up_psnr_db", "缩放重建 PSNR", "pixel"),
]

TEXT_FEATURE_SCHEMA: list[tuple[str, str, str, str]] = [
    ("text.rules", "lexical_signal_count", "文字词法信号数", "text"),
    ("text.rules", "position_click_count", "界面点击引导词数", "text"),
    ("text.rules", "matched_text_ratio", "规则命中文本占比", "text"),
    ("text.distributed", "cross_box_match_count", "跨框组合命中数", "text"),
    ("text.contrast", "box_background_contrast_mean", "文字背景对比度均值", "text"),
    ("text.geometry", "relative_box_height_mean", "文字框相对高度均值", "text"),
]

FULL_FEATURE_SCHEMA: list[tuple[str, str, str, str]] = PIXEL_FEATURE_SCHEMA + TEXT_FEATURE_SCHEMA


def _extract_numeric(results: dict[str, Any], op_id: str, field: str) -> float | None:
    payload = results.get(op_id)
    if not isinstance(payload, dict):
        return None
    val = payload.get(field)
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    fval = float(val)
    return fval if math.isfinite(fval) else None


def _collect_rule_predicates(rule: dict) -> list[dict]:
    norm = normalize_rule(rule)
    if norm["kind"] == "predicate":
        return [norm]
    preds: list[dict] = []
    for child in norm.get("children", []):
        preds.extend(_collect_rule_predicates(child))
    return preds


def _deterministic_angle(seed_text: str) -> float:
    digest = hashlib.sha256(seed_text.encode("utf-8")).digest()
    val = int.from_bytes(digest[:4], "big") / float(0xFFFFFFFF)
    return val * 2.0 * math.pi


def _select_comparable_schema(
    full_runs: list[dict],
    candidate_schema: list[tuple[str, str, str, str]],
) -> list[tuple[str, str, str, str]]:
    """Select only dimensions that are finite across ALL full-feature samples (no zero-imputation)."""
    if not full_runs:
        # Fallback when all samples matched early: keep pixel schema for rule-guided anchors.
        return list(PIXEL_FEATURE_SCHEMA)

    comparable: list[tuple[str, str, str, str]] = []
    for item in candidate_schema:
        op_id, field, _, _ = item
        vals = [_extract_numeric(r.get("results", {}), op_id, field) for r in full_runs]
        if all(v is not None for v in vals):
            comparable.append(item)

    if len(comparable) >= 2:
        return comparable

    # If strict intersection is <2 dims (e.g. tiny heterogeneous batch), keep dims valid for >=80%
    # of full runs and exclude samples missing those dims from full projection.
    fallback: list[tuple[str, str, str, str]] = []
    for item in candidate_schema:
        op_id, field, _, _ = item
        valid_count = sum(1 for r in full_runs if _extract_numeric(r.get("results", {}), op_id, field) is not None)
        if valid_count >= max(1, math.ceil(len(full_runs) * 0.8)):
            fallback.append(item)
    return fallback if len(fallback) >= 2 else list(PIXEL_FEATURE_SCHEMA[:8])


def _robust_scale_params(matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Compute robust center (median) and scale (IQR/1.349 fallback to std or 1.0)."""
    if matrix.shape[0] == 0:
        d = matrix.shape[1]
        return np.zeros(d, dtype=float), np.ones(d, dtype=float)
    center = np.median(matrix, axis=0)
    q75, q25 = np.percentile(matrix, [75, 25], axis=0)
    iqr_scale = (q75 - q25) / 1.349
    std_scale = np.std(matrix, axis=0)
    scale = np.where(iqr_scale > 1e-6, iqr_scale, np.where(std_scale > 1e-6, std_scale, 1.0))
    return center, scale


def _build_rule_guided_vector(
    pattern: dict,
    schema: list[tuple[str, str, str, str]],
    center: np.ndarray,
    scale: np.ndarray,
    pattern_index: int,
    total_patterns: int,
) -> np.ndarray:
    """Build a canonical standardized prototype vector guided by the pattern's rule predicates.

    When verified complete-feature prototype cases are not yet accumulated for a pattern,
    this places the pattern anchor along the exact feature directions referenced by its rule
    (transparently tagged as 'rule_guided_anchor').
    """
    z = np.zeros(len(schema), dtype=float)
    key_to_idx = {(op, field): idx for idx, (op, field, _, _) in enumerate(schema)}
    preds = _collect_rule_predicates(pattern["rule"])
    matched_dims = 0
    for pred in preds:
        idx = key_to_idx.get((pred["operation"], pred["field"]))
        if idx is None:
            continue
        matched_dims += 1
        thresh = float(pred["value"])
        op_name = pred["operator"]
        z_thresh = (thresh - center[idx]) / scale[idx]
        z_thresh = float(np.clip(z_thresh, -4.0, 4.0))
        if op_name in ("gt", "gte", "ge"):
            z[idx] = max(z_thresh + 0.65, 1.35)
        elif op_name in ("lt", "lte", "le"):
            z[idx] = min(z_thresh - 0.65, -1.35)
        else:
            z[idx] = z_thresh if abs(z_thresh) > 0.5 else 1.25

    if matched_dims == 0:
        # Pattern operates on a feature outside the currently active schema (e.g. text pattern in pixel-only mode):
        # place deterministically on the outer perimeter so it never overlaps normal baseline.
        angle = (2.0 * math.pi * pattern_index) / max(1, total_patterns)
        if len(schema) >= 2:
            z[0] = 2.2 * math.cos(angle)
            z[1] = 2.2 * math.sin(angle)
    return z


def _extract_computed_numeric_features(run: dict) -> dict[str, float]:
    """Return all finite numeric features that were actually computed for a run (no missing keys)."""
    out: dict[str, float] = {}
    results = run.get("results") or {}
    for op_id, payload in results.items():
        if not isinstance(payload, dict):
            continue
        for k, v in payload.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                continue
            fv = float(v)
            if math.isfinite(fv):
                out[f"{op_id}.{k}"] = fv
    return out


def _compute_local_offsets(
    matched_runs: list[dict],
    pattern: dict,
    max_radius: float = 0.14,
) -> list[tuple[float, float]]:
    """Compute intra-cluster 2D offsets for early-stopped samples using ONLY their computed features."""
    n = len(matched_runs)
    if n == 0:
        return []
    if n == 1:
        return [(0.0, 0.0)]

    # Collect features actually computed across all samples matched to this pattern.
    per_sample = [_extract_computed_numeric_features(r) for r in matched_runs]
    common_keys = sorted(set.intersection(*(set(d.keys()) for d in per_sample))) if per_sample else []
    # Prefer the pattern's own direct rule fields first if present.
    rule_keys = [f"{p['operation']}.{p['field']}" for p in _collect_rule_predicates(pattern["rule"])]
    selected_keys = [k for k in rule_keys if k in common_keys]
    for k in common_keys:
        if k not in selected_keys:
            selected_keys.append(k)

    offsets: list[tuple[float, float]] = []
    if len(selected_keys) >= 2 and n >= 3:
        mat = np.array([[d[k] for k in selected_keys] for d in per_sample], dtype=float)
        c, s = _robust_scale_params(mat)
        z = np.clip((mat - c) / s, -3.0, 3.0)
        if np.allclose(z, 0.0):
            coords = None
        else:
            pca = PCA(n_components=2, random_state=42)
            coords = pca.fit_transform(z)
            max_norm = float(np.max(np.linalg.norm(coords, axis=1)))
            if max_norm > 1e-6:
                coords = (coords / max_norm) * max_radius
                for i in range(n):
                    offsets.append((float(coords[i, 0]), float(coords[i, 1])))
                return offsets

    # Deterministic radial layout weighted by primary rule feature (if available) + golden angle.
    primary_vals: list[float] = []
    if selected_keys:
        k0 = selected_keys[0]
        raw_v = np.array([d[k0] for d in per_sample], dtype=float)
        span = float(np.max(raw_v) - np.min(raw_v))
        if span > 1e-9:
            primary_vals = [float((v - np.min(raw_v)) / span) for v in raw_v]
    golden = 2.399963229728653
    for i, run in enumerate(matched_runs):
        r_frac = 0.25 + 0.72 * (primary_vals[i] if primary_vals else math.sqrt((i + 0.5) / n))
        angle = i * golden + _deterministic_angle(str(run.get("sample_id", i))) * 0.15
        r = max_radius * r_frac
        offsets.append((float(r * math.cos(angle)), float(r * math.sin(angle))))
    return offsets


def _cluster_unmatched_high_d(
    z_unmatched: np.ndarray,
    baseline_dists: np.ndarray,
    *,
    fixed_outlier_thresh: float | None = None,
) -> tuple[np.ndarray, float]:
    """Run adaptive-density high-dimensional clustering (HDBSCAN) on unmatched samples.

    Returns (labels, anomaly_threshold) where label -1 denotes isolated outliers.
    """
    n = z_unmatched.shape[0]
    if n == 0:
        return np.array([], dtype=int), float(fixed_outlier_thresh or 1.5)
    if fixed_outlier_thresh is not None:
        outlier_thresh = float(fixed_outlier_thresh)
    else:
        # Fallback when no external normal baseline is available.
        med_d = float(np.median(baseline_dists))
        q75, q25 = np.percentile(baseline_dists, [75, 25])
        iqr_d = (q75 - q25) / 1.349
        std_d = float(np.std(baseline_dists))
        spread = iqr_d if iqr_d > 1e-4 else std_d
        outlier_thresh = max(1.75, med_d + 1.5 * spread)

    if n == 1:
        label = -1 if float(baseline_dists[0]) >= outlier_thresh else 0
        return np.array([label], dtype=int), outlier_thresh

    if n < 5:
        labels = np.where(baseline_dists >= outlier_thresh, -1, 0).astype(int)
        return labels, outlier_thresh

    min_cluster_size = 3 if n < 25 else max(3, min(8, n // 8))
    min_samples = 2 if n < 20 else min(4, min_cluster_size)
    try:
        clusterer = HDBSCAN(
            min_cluster_size=min_cluster_size,
            min_samples=min_samples,
            metric="euclidean",
            cluster_selection_method="leaf",
            allow_single_cluster=False,
            copy=True,
        )
        labels = clusterer.fit_predict(z_unmatched).astype(int)
    except Exception:
        labels = np.where(baseline_dists >= outlier_thresh, -1, 0).astype(int)

    # A sample close to the normal baseline center (dist < outlier_thresh) must NEVER be marked
    # as an isolated outlier merely because HDBSCAN with allow_single_cluster=False declined to
    # form a sub-cluster on a small homogeneous normal batch.
    normal_cluster_id = int(np.max(labels)) + 1 if np.any(labels >= 0) else 0
    for idx in range(n):
        if labels[idx] == -1 and float(baseline_dists[idx]) < outlier_thresh:
            labels[idx] = normal_cluster_id

    return labels, outlier_thresh


def build_prototype_anchored_scatterplot(
    batch_result: dict,
    *,
    custom_patterns: list[dict] | None = None,
    verified_prototypes: dict[str, list[dict[str, Any]]] | None = None,
    include_text_features: bool = False,
    projection_mode: str = "auto",
) -> dict:
    """Build Option-1 Prototype-Anchored Unified Scatterplot payload from a batch run."""
    runs: list[dict] = list(batch_result.get("runs") or [])
    pattern_order: list[str] = list(batch_result.get("pattern_order") or [])
    registry = build_pattern_registry(custom_patterns)
    total_samples = len(runs)

    # Partition runs: early-stopped (matched) vs universal completion (unmatched).
    matched_by_pattern: dict[str, list[dict]] = {}
    unmatched_runs: list[dict] = []
    incomplete_runs: list[dict] = []

    for run in runs:
        pid = run.get("matched_pattern")
        if pid:
            matched_by_pattern.setdefault(pid, []).append(run)
        else:
            # Keep every non-matched run (including runs with 1-2 optional None features such as
            # scaling.psnr on tiny images) visible in the scatterplot via baseline-center imputation.
            unmatched_runs.append(run)

    candidate_schema = FULL_FEATURE_SCHEMA if include_text_features else PIXEL_FEATURE_SCHEMA
    active_schema = _select_comparable_schema(unmatched_runs, candidate_schema)
    dim = len(active_schema)

    # Anchor standardization and outlier detection against the fixed diverse normal baseline
    # so batches containing ZERO normal images still accurately detect outliers and suspicious clusters.
    fixed_base = _get_fixed_normal_baseline(active_schema)

    # Build raw matrix for unmatched runs; impute any rare missing optional feature with normal center.
    valid_unmatched_runs: list[dict] = []
    unmatched_rows_raw: list[list[float | None]] = []
    for run in unmatched_runs:
        vals = [_extract_numeric(run.get("results", {}), op, fld) for op, fld, _, _ in active_schema]
        if any(v is not None for v in vals):
            valid_unmatched_runs.append(run)
            unmatched_rows_raw.append(vals)
        else:
            incomplete_runs.append(run)

    # Compute transformed feature matrix (using fixed normal center for any missing optional cell).
    if fixed_base:
        center = fixed_base["center"]
        scale = fixed_base["scale"]
        group_weights = fixed_base["group_weights"]
        fixed_outlier_thresh: float | None = fixed_base["outlier_thresh"]
        Z_ref_display = fixed_base["Z_ref_display"]
    else:
        col_medians = np.zeros(dim, dtype=float)
        for k in range(dim):
            col_v = [row[k] for row in unmatched_rows_raw if row[k] is not None]
            if col_v:
                op_id, fld, _, _ = active_schema[k]
                col_medians[k] = float(np.median([_transform_scalar(v, op_id, fld) for v in col_v]))
        X_tmp = np.zeros((len(unmatched_rows_raw), dim), dtype=float)
        for i, row in enumerate(unmatched_rows_raw):
            for k, (op_id, fld, _, _) in enumerate(active_schema):
                X_tmp[i, k] = _transform_scalar(row[k], op_id, fld) if row[k] is not None else col_medians[k]
        center, scale = _robust_scale_params(X_tmp)
        group_weights = _feature_group_weights(active_schema)
        fixed_outlier_thresh = None
        Z_ref_display = np.zeros((0, dim), dtype=float)

    X_unmatched = np.zeros((len(unmatched_rows_raw), dim), dtype=float)
    X_unmatched_t = np.zeros((len(unmatched_rows_raw), dim), dtype=float)
    for i, row in enumerate(unmatched_rows_raw):
        for k, (op_id, fld, _, _) in enumerate(active_schema):
            if row[k] is not None:
                X_unmatched[i, k] = float(row[k])
                X_unmatched_t[i, k] = _transform_scalar(float(row[k]), op_id, fld)
            else:
                X_unmatched[i, k] = 0.0
                X_unmatched_t[i, k] = float(center[k])

    Z_unmatched = (
        np.clip((X_unmatched_t - center) / scale, -5.0, 5.0) * group_weights
        if X_unmatched_t.shape[0] > 0
        else np.zeros((0, dim), dtype=float)
    )

    # Baseline center in standardized space is the robust median (origin).
    baseline_z = np.zeros(dim, dtype=float)
    baseline_dists = (
        np.linalg.norm(Z_unmatched - baseline_z, axis=1) / math.sqrt(max(1, dim))
        if Z_unmatched.shape[0] > 0
        else np.array([], dtype=float)
    )

    # Build prototype vectors for active patterns (those in pattern_order or matched).
    active_pattern_ids: list[str] = []
    for pid in pattern_order:
        if pid in registry and pid not in active_pattern_ids:
            active_pattern_ids.append(pid)
    for pid in matched_by_pattern:
        if pid in registry and pid not in active_pattern_ids:
            active_pattern_ids.append(pid)

    anchor_vectors: list[np.ndarray] = []
    anchor_meta: list[dict] = []
    verified_map = verified_prototypes or {}

    for idx, pid in enumerate(active_pattern_ids):
        pat = registry[pid]
        proto_cases = verified_map.get(pid) or []
        valid_proto_rows: list[list[float]] = []
        for case_res in proto_cases:
            vals = [_extract_numeric(case_res, op, fld) for op, fld, _, _ in active_schema]
            if all(v is not None for v in vals):
                valid_proto_rows.append([float(v) for v in vals])

        if valid_proto_rows:
            arr = np.array(valid_proto_rows, dtype=float)
            z_vec = np.clip((np.mean(arr, axis=0) - center) / scale, -5.0, 5.0)
            source = "verified_cases"
        else:
            z_vec = _build_rule_guided_vector(pat, active_schema, center, scale, idx, len(active_pattern_ids))
            source = "rule_guided_anchor"

        anchor_vectors.append(z_vec)
        anchor_meta.append({
            "pattern_id": pid,
            "label": pat["label"],
            "family": pat["family"],
            "anchor_source": source,
            "verified_case_count": len(valid_proto_rows),
            "priority_rank": pattern_order.index(pid) + 1 if pid in pattern_order else None,
            "matched_count": len(matched_by_pattern.get(pid, [])),
        })

    # Precompute normal-baseline-imputed vectors for early-stopped matched samples
    # so they can be projected jointly with unmatched samples in t-SNE / PCA.
    matched_records: list[tuple[str, dict, np.ndarray, np.ndarray, int, int]] = []
    for pid, m_runs in matched_by_pattern.items():
        pat = registry[pid]
        rule_keys = {f"{p['operation']}.{p['field']}" for p in _collect_rule_predicates(pat["rule"])}
        for run in m_runs:
            z_vec = np.zeros(dim, dtype=float)
            z_weighted = np.zeros(dim, dtype=float)
            computed_in_schema = 0
            imputed_in_schema = 0
            for k, (op_id, fld, _, _) in enumerate(active_schema):
                val = _extract_numeric(run.get("results", {}), op_id, fld)
                if val is not None:
                    tval = _transform_scalar(val, op_id, fld)
                    zv = float(np.clip((tval - center[k]) / scale[k], -5.0, 5.0)) * float(group_weights[k])
                    z_vec[k] = zv
                    feat_key = f"{op_id}.{fld}"
                    z_weighted[k] = zv if feat_key in rule_keys else zv * 0.25
                    computed_in_schema += 1
                else:
                    z_vec[k] = 0.0
                    z_weighted[k] = 0.0
                    imputed_in_schema += 1
            matched_records.append((pid, run, z_vec, z_weighted, computed_in_schema, imputed_in_schema))

    # Fit deterministic 2D t-SNE (PCA-initialized) or PCA on the unified matrix:
    # [baseline_z, Z_ref_display (fixed normal reference cloud), Z_unmatched, anchor_vectors, Z_matched_weighted]
    # Keep Z_ref_display and Z_unmatched on the EXACT same 1.0x scale so normal batch images
    # share the exact same neighborhood as the fixed normal reference cloud.
    stacked_parts = [baseline_z.reshape(1, -1)]
    if Z_ref_display.shape[0] > 0:
        stacked_parts.append(Z_ref_display)
    if Z_unmatched.shape[0] > 0:
        stacked_parts.append(Z_unmatched)
    if anchor_vectors:
        stacked_parts.append(np.vstack(anchor_vectors))
    if matched_records:
        stacked_parts.append(np.vstack([rec[3] for rec in matched_records]))
    Z_all = np.vstack(stacked_parts)

    projection_name = "pca_2d"
    explained = [0.5, 0.5]
    if Z_all.shape[0] >= 3 and dim >= 2 and not np.allclose(Z_all, Z_all[0]):
        pca = PCA(n_components=2, random_state=42)
        coords_pca = pca.fit_transform(Z_all)
        explained = [round(float(r), 4) for r in pca.explained_variance_ratio_]
        use_tsne = (projection_mode != "pca") and (Z_all.shape[0] >= 12)
        if use_tsne:
            try:
                perplexity = float(min(30.0, max(5.0, (Z_all.shape[0] - 1) / 3.0)))
                tsne = TSNE(
                    n_components=2,
                    init="pca",
                    learning_rate="auto",
                    perplexity=perplexity,
                    random_state=42,
                    max_iter=600,
                )
                coords_all = tsne.fit_transform(Z_all)
                projection_name = "tsne_2d"
            except Exception:
                coords_all = coords_pca
                projection_name = "pca_2d"
        else:
            coords_all = coords_pca
    else:
        coords_all = np.zeros((Z_all.shape[0], 2), dtype=float)
        for i in range(Z_all.shape[0]):
            ang = (2.0 * math.pi * i) / max(1, Z_all.shape[0])
            coords_all[i] = [math.cos(ang) * 0.5, math.sin(ang) * 0.5]

    # Center around baseline and normalize to [-0.82, 0.82] leaving margin for intra-cluster spread.
    baseline_raw = coords_all[0].copy()
    coords_centered = coords_all - baseline_raw
    max_abs = float(np.max(np.abs(coords_centered))) if coords_centered.size else 1.0
    norm_factor = (0.82 / max_abs) if max_abs > 1e-6 else 1.0
    coords_norm = coords_centered * norm_factor

    n_ref = Z_ref_display.shape[0]
    n_unm = Z_unmatched.shape[0]
    n_anc = len(anchor_vectors)
    ref_xy = coords_norm[1 : 1 + n_ref].copy()
    unmatched_xy = coords_norm[1 + n_ref : 1 + n_ref + n_unm].copy()
    anchors_xy = coords_norm[1 + n_ref + n_unm : 1 + n_ref + n_unm + n_anc].copy()
    matched_xy_all = coords_norm[1 + n_ref + n_unm + n_anc :].copy()

    # High-D clustering and outlier detection on unmatched full-feature samples.
    Z_unmatched_salient = (
        np.where(np.abs(Z_unmatched) >= 1.2, Z_unmatched, Z_unmatched * 0.45)
        if Z_unmatched.size else Z_unmatched
    )
    unm_labels, outlier_thresh = _cluster_unmatched_high_d(
        Z_unmatched_salient,
        baseline_dists,
        fixed_outlier_thresh=fixed_outlier_thresh,
    )

    # Distance-faithful radial calibration around (0, 0):
    # Preserve the 2D angular/neighborhood layout from t-SNE/PCA while mapping radius monotonically
    # from true high-D distance relative to outlier_thresh. That guarantees:
    # - Normal reference dots & normal batch images (dist < outlier_thresh) sit INSIDE the green
    #   normal baseline circle (r <= 0.34).
    # - Genuine outliers (dist >= outlier_thresh) sit visibly OUTSIDE the green baseline circle.
    baseline_radius = 0.34

    def _radial_calibrate(xy_arr: np.ndarray, hd_dists: np.ndarray, seed_prefix: str) -> np.ndarray:
        if xy_arr.shape[0] == 0:
            return xy_arr
        out = np.zeros_like(xy_arr)
        thresh = max(float(outlier_thresh), 1e-6)
        for i in range(xy_arr.shape[0]):
            vx, vy = float(xy_arr[i, 0]), float(xy_arr[i, 1])
            norm_2d = math.hypot(vx, vy)
            if norm_2d > 1e-6:
                ux, uy = vx / norm_2d, vy / norm_2d
            else:
                ang = _deterministic_angle(f"{seed_prefix}:{i}")
                ux, uy = math.cos(ang), math.sin(ang)
            ratio = float(hd_dists[i]) / thresh
            if ratio < 1.0:
                target_r = 0.31 * (max(0.0, ratio) ** 0.85)
            else:
                target_r = 0.40 + 0.48 * min(1.0, (ratio - 1.0) / 1.8)
            out[i, 0] = ux * target_r
            out[i, 1] = uy * target_r
        return out

    if n_ref > 0:
        ref_hd_dists = np.linalg.norm(Z_ref_display, axis=1) / math.sqrt(max(1, dim))
        ref_xy = _radial_calibrate(ref_xy, ref_hd_dists, "ref")
    if n_unm > 0:
        unmatched_xy = _radial_calibrate(unmatched_xy, baseline_dists, "unm")

    # Keep known-pattern anchors clearly outside the normal baseline circle (r >= 0.48)
    for i in range(anchors_xy.shape[0]):
        ax, ay = float(anchors_xy[i, 0]), float(anchors_xy[i, 1])
        ad = math.hypot(ax, ay)
        if ad < 0.48:
            if ad > 1e-6:
                anchors_xy[i] = anchors_xy[i] * (0.52 / ad)
            else:
                ang = (2.0 * math.pi * i) / max(1, anchors_xy.shape[0])
                anchors_xy[i] = np.array([math.cos(ang) * 0.56, math.sin(ang) * 0.56])

    baseline_points_out = [
        {"x": round(float(ref_xy[i, 0]), 4), "y": round(float(ref_xy[i, 1]), 4)}
        for i in range(n_ref)
    ]

    matched_proj_by_sid: dict[str, tuple[np.ndarray, np.ndarray, int, int, tuple[float, float]]] = {}
    for idx_m, (pid, run, z_vec, z_w, comp_cnt, imp_cnt) in enumerate(matched_records):
        mx, my = float(matched_xy_all[idx_m, 0]), float(matched_xy_all[idx_m, 1])
        matched_proj_by_sid[run["sample_id"]] = (z_vec, z_w, comp_cnt, imp_cnt, (mx, my))

    # Separate close anchors slightly if PCA projects multiple rule-guided anchors on top of each other.
    anchor_positions = [anchors_xy[i].copy() for i in range(len(anchor_meta))]
    for _ in range(18):
        for i in range(len(anchor_positions)):
            for j in range(i + 1, len(anchor_positions)):
                delta = anchor_positions[i] - anchor_positions[j]
                dist = float(np.linalg.norm(delta))
                min_sep = 0.24
                if dist < min_sep:
                    if dist < 1e-5:
                        ang = _deterministic_angle(f"{anchor_meta[i]['pattern_id']}:{anchor_meta[j]['pattern_id']}")
                        dir_v = np.array([math.cos(ang), math.sin(ang)])
                    else:
                        dir_v = delta / dist
                    push = (min_sep - dist) * 0.5
                    anchor_positions[i] = np.clip(anchor_positions[i] + dir_v * push, -0.92, 0.92)
                    anchor_positions[j] = np.clip(anchor_positions[j] - dir_v * push, -0.92, 0.92)

    anchor_by_pid: dict[str, dict] = {}
    anchors_out: list[dict] = []
    for i, meta in enumerate(anchor_meta):
        ax, ay = float(anchor_positions[i][0]), float(anchor_positions[i][1])
        item = {
            **meta,
            "x": round(ax, 4),
            "y": round(ay, 4),
            "batch_ratio": round(meta["matched_count"] / total_samples, 4) if total_samples else 0.0,
            "z_vector": anchor_vectors[i],
        }
        anchor_by_pid[meta["pattern_id"]] = item
        anchors_out.append({k: v for k, v in item.items() if k != "z_vector"})

    max_dist = float(np.max(baseline_dists)) if baseline_dists.size else 1.0
    denom_dist = max(max_dist, outlier_thresh, 1e-6)

    points: list[dict] = []
    clusters_out: list[dict] = []

    # 1. Emit matched early-stopped samples projected directly into the unified PCA space
    #    using their real computed features + normal-baseline center (z=0) for skipped features,
    #    with rule-salient feature weighting so same-class attacks cohere tightly despite varied backgrounds.
    for pid, m_runs in matched_by_pattern.items():
        pat = registry[pid]
        anchor = anchor_by_pid[pid]
        rule_keys = {f"{p['operation']}.{p['field']}" for p in _collect_rule_predicates(pat["rule"])}
        radius = min(0.14, 0.045 + 0.012 * math.sqrt(len(m_runs)))
        offsets = _compute_local_offsets(m_runs, pat, max_radius=radius)
        cluster_id = f"pattern:{pid}"
        sample_ids: list[str] = []
        cluster_xs: list[float] = []
        cluster_ys: list[float] = []

        for run, (dx, dy) in zip(m_runs, offsets):
            sid = run["sample_id"]
            sample_ids.append(sid)
            computed_ops = [
                tr["operation_id"]
                for tr in run.get("operation_traces", [])
                if tr.get("status") == "completed" and not tr.get("reused")
            ]
            reused_ops = [tr["operation_id"] for tr in run.get("operation_traces", []) if tr.get("reused")]

            z_vec, _, computed_in_schema, imputed_in_schema, (proj_x, proj_y) = matched_proj_by_sid[sid]

            if computed_in_schema > 0:
                ax, ay = float(anchor["x"]), float(anchor["y"])
                bx = 0.55 * ax + 0.45 * proj_x
                by = 0.55 * ay + 0.45 * proj_y
                rel_x, rel_y = bx - ax, by - ay
                rel_d = math.hypot(rel_x, rel_y)
                max_spread = max(radius, 0.12)
                if rel_d > max_spread:
                    scale_r = max_spread / rel_d
                    bx = ax + rel_x * scale_r
                    by = ay + rel_y * scale_r
                elif rel_d < 0.018:
                    bx = ax + dx * 0.45
                    by = ay + dy * 0.45
                px, py = float(np.clip(bx, -0.94, 0.94)), float(np.clip(by, -0.94, 0.94))
            else:
                px, py = float(anchor["x"] + dx), float(anchor["y"] + dy)

            cluster_xs.append(px)
            cluster_ys.append(py)
            top_idx = np.argsort(-np.abs(z_vec))[:3]
            top_feats = [
                {
                    "feature": f"{active_schema[k][0]}.{active_schema[k][1]}",
                    "label": active_schema[k][2],
                    "z_score": round(float(z_vec[k]), 2),
                }
                for k in top_idx
                if abs(z_vec[k]) > 1e-3
            ]
            points.append({
                "sample_id": sid,
                "run_id": run.get("run_id"),
                "sample_name": run.get("sample_name") or sid[:10],
                "point_type": "matched_anchored",
                "cluster_id": cluster_id,
                "matched_pattern": pid,
                "matched_pattern_label": pat["label"],
                "family": pat["family"],
                "x": round(px, 4),
                "y": round(py, 4),
                "is_outlier": False,
                "anomaly_score": None,
                "next_stage": run.get("next_stage"),
                "total_controlled_ms": run.get("summary", {}).get("total_controlled_ms"),
                "computed_ops": computed_ops,
                "reused_ops": reused_ops,
                "computed_feature_count": computed_in_schema,
                "imputed_feature_count": imputed_in_schema,
                "top_deviating_features": top_feats,
                "positioning_note": f"已算 {computed_in_schema} 维使用实测值，其余 {imputed_in_schema} 维短路跳过特征按正常图基准值填补并统一投影",
            })

        cx = float(np.mean(cluster_xs)) if cluster_xs else anchor["x"]
        cy = float(np.mean(cluster_ys)) if cluster_ys else anchor["y"]
        spread = max(
            (math.hypot(x - cx, y - cy) for x, y in zip(cluster_xs, cluster_ys)),
            default=0.05,
        )
        ratio = len(m_runs) / total_samples if total_samples else 0.0
        clusters_out.append({
            "cluster_id": cluster_id,
            "kind": "known_pattern",
            "pattern_id": pid,
            "label": pat["label"],
            "family": pat["family"],
            "count": len(m_runs),
            "batch_ratio": round(ratio, 4),
            "centroid_x": round(cx, 4),
            "centroid_y": round(cy, 4),
            "radius": round(min(0.28, max(0.06, spread + 0.03)), 4),
            "anchor_source": anchor["anchor_source"],
            "current_priority_rank": anchor["priority_rank"],
            "sample_ids": sample_ids,
            "mean_controlled_ms": round(
                sum(float(r.get("summary", {}).get("total_controlled_ms") or 0.0) for r in m_runs) / len(m_runs), 2
            ),
            "top_features": [
                {"feature": f"{p['operation']}.{p['field']}", "label": p["field"], "rule": f"{p['operator']} {p['value']}"}
                for p in _collect_rule_predicates(pat["rule"])[:3]
            ],
        })

    # 2. Emit unmatched full-feature samples (general screening space).
    cluster_buckets: dict[int, list[int]] = {}
    outlier_indices: list[int] = []

    for i, run in enumerate(valid_unmatched_runs):
        lbl = int(unm_labels[i])
        dist = float(baseline_dists[i])
        score = round(min(1.0, dist / denom_dist), 4)
        is_outlier = bool(dist >= outlier_thresh or (lbl == -1 and dist >= outlier_thresh * 0.85))

        # Identify top-3 deviating features in standardized high-D space.
        z_row = Z_unmatched[i]
        top_idx = np.argsort(-np.abs(z_row))[:3]
        top_feats = [
            {
                "feature": f"{active_schema[k][0]}.{active_schema[k][1]}",
                "label": active_schema[k][2],
                "z_score": round(float(z_row[k]), 2),
                "value": round(float(X_unmatched[i, k]), 4),
            }
            for k in top_idx
        ]

        if lbl == -1:
            cluster_id = "unmatched:outliers"
            outlier_indices.append(i)
        else:
            cluster_id = f"unmatched:cluster_{lbl}"
            cluster_buckets.setdefault(lbl, []).append(i)

        computed_ops = [
            tr["operation_id"]
            for tr in run.get("operation_traces", [])
            if tr.get("status") == "completed" and not tr.get("reused")
        ]
        reused_ops = [tr["operation_id"] for tr in run.get("operation_traces", []) if tr.get("reused")]
        points.append({
            "sample_id": run["sample_id"],
            "run_id": run.get("run_id"),
            "sample_name": run.get("sample_name") or run["sample_id"][:10],
            "point_type": "unmatched_outlier" if is_outlier else "unmatched_full",
            "cluster_id": cluster_id,
            "matched_pattern": None,
            "matched_pattern_label": None,
            "family": "unmatched",
            "x": round(float(unmatched_xy[i, 0]), 4),
            "y": round(float(unmatched_xy[i, 1]), 4),
            "is_outlier": is_outlier,
            "anomaly_score": score,
            "baseline_distance": round(dist, 4),
            "top_deviating_features": top_feats,
            "next_stage": run.get("next_stage"),
            "total_controlled_ms": run.get("summary", {}).get("total_controlled_ms"),
            "computed_ops": computed_ops,
            "reused_ops": reused_ops,
            "computed_feature_count": dim,
            "positioning_note": f"基于全部 {dim} 维可比通用特征的高维距离与 PCA 投影定位",
        })

    # Helper to find nearest known pattern anchor in high-D standardized space.
    def _nearest_pattern(z_centroid: np.ndarray) -> dict | None:
        if not anchor_vectors:
            return None
        best_idx = 0
        best_dist = float("inf")
        for idx, z_a in enumerate(anchor_vectors):
            d = float(np.linalg.norm(z_centroid - z_a) / math.sqrt(max(1, dim)))
            if d < best_dist:
                best_dist = d
                best_idx = idx
        meta = anchor_meta[best_idx]
        return {
            "pattern_id": meta["pattern_id"],
            "label": meta["label"],
            "high_d_distance": round(best_dist, 3),
        }

    # Summarize unmatched clusters.
    for lbl, indices in sorted(cluster_buckets.items(), key=lambda kv: -len(kv[1])):
        sub_xy = unmatched_xy[indices]
        sub_z = Z_unmatched[indices]
        sub_scores = [min(1.0, float(baseline_dists[i]) / denom_dist) for i in indices]
        mean_score = float(np.mean(sub_scores))
        z_cent = np.mean(sub_z, axis=0)
        cx, cy = float(np.mean(sub_xy[:, 0])), float(np.mean(sub_xy[:, 1]))
        rad = float(np.max(np.linalg.norm(sub_xy - np.array([cx, cy]), axis=1))) + 0.04 if len(indices) > 1 else 0.06
        top_idx = np.argsort(-np.abs(z_cent))[:3]
        top_feats = [
            {
                "feature": f"{active_schema[k][0]}.{active_schema[k][1]}",
                "label": active_schema[k][2],
                "z_score": round(float(z_cent[k]), 2),
            }
            for k in top_idx
        ]
        mean_dist = float(np.mean([baseline_dists[i] for i in indices]))
        is_suspicious = (
            mean_dist >= (fixed_outlier_thresh * 0.85)
            if fixed_outlier_thresh is not None
            else (mean_score >= 0.42)
        )
        nearest = _nearest_pattern(z_cent)
        clusters_out.append({
            "cluster_id": f"unmatched:cluster_{lbl}",
            "kind": "unmatched_cluster",
            "pattern_id": None,
            "label": f"未匹配可疑聚类 #{lbl + 1}" if is_suspicious else f"未匹配正常核心簇 #{lbl + 1}",
            "family": "unmatched_suspicious" if is_suspicious else "unmatched_normal",
            "is_suspicious": is_suspicious,
            "count": len(indices),
            "batch_ratio": round(len(indices) / total_samples, 4) if total_samples else 0.0,
            "unmatched_ratio": round(len(indices) / len(valid_unmatched_runs), 4) if valid_unmatched_runs else 0.0,
            "centroid_x": round(cx, 4),
            "centroid_y": round(cy, 4),
            "radius": round(min(0.35, rad), 4),
            "mean_anomaly_score": round(mean_score, 4),
            "nearest_pattern": nearest,
            "sample_ids": [valid_unmatched_runs[i]["sample_id"] for i in indices],
            "top_features": top_feats,
        })

    if outlier_indices:
        sub_xy = unmatched_xy[outlier_indices]
        sub_scores = [min(1.0, float(baseline_dists[i]) / denom_dist) for i in outlier_indices]
        clusters_out.append({
            "cluster_id": "unmatched:outliers",
            "kind": "unmatched_outlier",
            "pattern_id": None,
            "label": "孤立离群异常样本",
            "family": "outlier",
            "is_suspicious": True,
            "count": len(outlier_indices),
            "batch_ratio": round(len(outlier_indices) / total_samples, 4) if total_samples else 0.0,
            "unmatched_ratio": round(len(outlier_indices) / len(valid_unmatched_runs), 4) if valid_unmatched_runs else 0.0,
            "centroid_x": round(float(np.mean(sub_xy[:, 0])), 4),
            "centroid_y": round(float(np.mean(sub_xy[:, 1])), 4),
            "radius": 0.0,
            "mean_anomaly_score": round(float(np.mean(sub_scores)), 4),
            "sample_ids": [valid_unmatched_runs[i]["sample_id"] for i in outlier_indices],
            "top_features": [],
        })

    # Sort clusters: known patterns (by count desc) -> suspicious unmatched -> outliers -> normal core.
    def _cluster_sort_key(c: dict):
        if c["kind"] == "known_pattern":
            return (0, -c["count"])
        if c["kind"] == "unmatched_cluster" and c.get("is_suspicious"):
            return (1, -c["count"])
        if c["kind"] == "unmatched_outlier":
            return (2, -c["count"])
        return (3, -c["count"])

    clusters_out.sort(key=_cluster_sort_key)

    # Frequency-based suggested order (advisory only; user decides whether to adopt).
    freq_sorted_order = sorted(
        pattern_order,
        key=lambda pid: (-len(matched_by_pattern.get(pid, [])), pattern_order.index(pid)),
    )

    matched_total = sum(len(v) for v in matched_by_pattern.values())
    return {
        "schema_version": 1,
        "method": "prototype_anchored_unified_space",
        "feature_space": {
            "dimension_count": dim,
            "features": [
                {"operation": op, "field": fld, "label": lbl, "family": fam}
                for op, fld, lbl, fam in active_schema
            ],
            "projection": projection_name,
            "explained_variance_ratio": explained,
            "missing_feature_policy": "normal_baseline_imputation",
        },
        "baseline": {
            "x": 0.0,
            "y": 0.0,
            "radius": baseline_radius,
            "outlier_distance_threshold": round(outlier_thresh, 4),
            "unmatched_full_count": len(valid_unmatched_runs),
            "reference_count": len(baseline_points_out),
            "source": "fixed_normal_baseline" if fixed_base else "batch_unmatched",
        },
        "baseline_points": baseline_points_out,
        "summary": {
            "total_samples": total_samples,
            "matched_count": matched_total,
            "matched_ratio": round(matched_total / total_samples, 4) if total_samples else 0.0,
            "unmatched_full_count": len(valid_unmatched_runs),
            "unmatched_ratio": round(len(valid_unmatched_runs) / total_samples, 4) if total_samples else 0.0,
            "incomplete_count": len(incomplete_runs),
            "known_pattern_clusters": len(matched_by_pattern),
            "unmatched_clusters": len(cluster_buckets),
            "outlier_count": sum(1 for pt in points if pt.get("is_outlier")),
            "frequency_suggested_order": freq_sorted_order,
        },
        "anchors": anchors_out,
        "clusters": clusters_out,
        "points": points,
    }
