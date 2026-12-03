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
from sklearn.cluster import DBSCAN
from sklearn.decomposition import PCA

from .detection_patterns import build_pattern_registry, normalize_rule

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
    ("frequency.statistics", "red_centroid", "红通道频谱质心", "pixel"),
    ("frequency.statistics", "blue_centroid", "蓝通道频谱质心", "pixel"),
    ("frequency.de_five", "red_de_five_high_low_ratio", "DE-FIVE 高低频比(R)", "pixel"),
    ("residual.kv", "kv_spatial_response_max", "SRM KV 最大空间响应", "pixel"),
    ("residual.kb", "kb_spatial_response_max", "SRM KB 最大空间响应", "pixel"),
    ("scaling.peak", "peak_spectrum_percentile", "缩放频谱峰百分位", "pixel"),
    ("scaling.psnr", "down_up_psnr_db", "缩放重建 PSNR", "pixel"),
    ("metadata.rules", "metadata_lexical_count", "元数据词法命中数", "text"),
]

TEXT_FEATURE_SCHEMA: list[tuple[str, str, str, str]] = [
    ("text.rules", "lexical_signal_count", "文字词法信号数", "text"),
    ("text.rules", "position_click_count", "界面点击引导词数", "text"),
    ("text.rules", "authority_spoofing_count", "权威冒充词数", "text"),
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
) -> tuple[np.ndarray, float]:
    """Run high-dimensional clustering (DBSCAN) on unmatched samples.

    Returns (labels, anomaly_threshold) where label -1 denotes isolated points.
    """
    n = z_unmatched.shape[0]
    if n == 0:
        return np.array([], dtype=int), 1.5
    if n == 1:
        return np.array([0], dtype=int), max(1.5, float(baseline_dists[0]) + 0.5)

    # Pairwise Euclidean distances in standardized high-D space.
    diff = z_unmatched[:, None, :] - z_unmatched[None, :, :]
    dist_mat = np.sqrt(np.sum(diff * diff, axis=2))
    np.fill_diagonal(dist_mat, np.inf)
    nn_dists = np.min(dist_mat, axis=1)

    # Adaptive eps based on 60th percentile of nearest-neighbor distances.
    eps = float(np.percentile(nn_dists, 65)) * 1.18
    eps = max(0.65, min(eps, 3.8))
    min_samples = 2 if n < 18 else 3
    db = DBSCAN(eps=eps, min_samples=min_samples, metric="euclidean")
    labels = db.fit_predict(z_unmatched)

    # Anomaly threshold: median + 1.5 * robust_scale of baseline distances (min 1.85).
    med_d = float(np.median(baseline_dists))
    q75, q25 = np.percentile(baseline_dists, [75, 25])
    iqr_d = (q75 - q25) / 1.349
    std_d = float(np.std(baseline_dists))
    spread = iqr_d if iqr_d > 1e-4 else std_d
    outlier_thresh = max(1.85, med_d + 1.5 * spread)
    return labels, outlier_thresh


def build_prototype_anchored_scatterplot(
    batch_result: dict,
    *,
    custom_patterns: list[dict] | None = None,
    verified_prototypes: dict[str, list[dict[str, Any]]] | None = None,
    include_text_features: bool = False,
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
        elif run.get("status") == "unmatched":
            unmatched_runs.append(run)
        else:
            incomplete_runs.append(run)

    candidate_schema = FULL_FEATURE_SCHEMA if include_text_features else PIXEL_FEATURE_SCHEMA
    active_schema = _select_comparable_schema(unmatched_runs, candidate_schema)
    dim = len(active_schema)

    # Filter unmatched runs to those having all active_schema features valid (never impute zeros).
    valid_unmatched_runs: list[dict] = []
    unmatched_rows: list[list[float]] = []
    for run in unmatched_runs:
        vals = [_extract_numeric(run.get("results", {}), op, fld) for op, fld, _, _ in active_schema]
        if all(v is not None for v in vals):
            valid_unmatched_runs.append(run)
            unmatched_rows.append([float(v) for v in vals])
        else:
            incomplete_runs.append(run)

    X_unmatched = np.array(unmatched_rows, dtype=float) if unmatched_rows else np.zeros((0, dim), dtype=float)
    center, scale = _robust_scale_params(X_unmatched)
    Z_unmatched = np.clip((X_unmatched - center) / scale, -5.0, 5.0) if X_unmatched.shape[0] > 0 else np.zeros((0, dim), dtype=float)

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

    # Fit deterministic 2D PCA on [baseline_z, Z_unmatched, anchor_vectors] so all share one unified space.
    stacked_parts = [baseline_z.reshape(1, -1)]
    if Z_unmatched.shape[0] > 0:
        stacked_parts.append(Z_unmatched)
    if anchor_vectors:
        stacked_parts.append(np.vstack(anchor_vectors))
    Z_all = np.vstack(stacked_parts)

    if Z_all.shape[0] >= 3 and dim >= 2 and not np.allclose(Z_all, Z_all[0]):
        pca = PCA(n_components=2, random_state=42)
        coords_all = pca.fit_transform(Z_all)
        explained = [round(float(r), 4) for r in pca.explained_variance_ratio_]
    else:
        coords_all = np.zeros((Z_all.shape[0], 2), dtype=float)
        for i in range(Z_all.shape[0]):
            ang = (2.0 * math.pi * i) / max(1, Z_all.shape[0])
            coords_all[i] = [math.cos(ang) * 0.5, math.sin(ang) * 0.5]
        explained = [0.5, 0.5]

    # Center around baseline and normalize to [-0.82, 0.82] leaving margin for intra-cluster spread.
    baseline_raw = coords_all[0].copy()
    coords_centered = coords_all - baseline_raw
    max_abs = float(np.max(np.abs(coords_centered))) if coords_centered.size else 1.0
    norm_factor = (0.80 / max_abs) if max_abs > 1e-6 else 1.0
    coords_norm = coords_centered * norm_factor

    n_unm = Z_unmatched.shape[0]
    unmatched_xy = coords_norm[1 : 1 + n_unm]
    anchors_xy = coords_norm[1 + n_unm :]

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

    # High-D clustering and outlier detection on unmatched full-feature samples.
    unm_labels, outlier_thresh = _cluster_unmatched_high_d(Z_unmatched, baseline_dists)
    max_dist = float(np.max(baseline_dists)) if baseline_dists.size else 1.0
    denom_dist = max(max_dist, outlier_thresh, 1e-6)

    points: list[dict] = []
    clusters_out: list[dict] = []

    # 1. Emit matched early-stopped samples anchored around their matched pattern's prototype.
    for pid, m_runs in matched_by_pattern.items():
        pat = registry[pid]
        anchor = anchor_by_pid[pid]
        radius = min(0.16, 0.055 + 0.014 * math.sqrt(len(m_runs)))
        offsets = _compute_local_offsets(m_runs, pat, max_radius=radius)
        cluster_id = f"pattern:{pid}"
        sample_ids: list[str] = []

        for run, (dx, dy) in zip(m_runs, offsets):
            sid = run["sample_id"]
            sample_ids.append(sid)
            computed_ops = [
                tr["operation_id"]
                for tr in run.get("operation_traces", [])
                if tr.get("status") == "completed" and not tr.get("reused")
            ]
            reused_ops = [tr["operation_id"] for tr in run.get("operation_traces", []) if tr.get("reused")]
            points.append({
                "sample_id": sid,
                "run_id": run.get("run_id"),
                "sample_name": run.get("sample_name") or sid[:10],
                "point_type": "matched_anchored",
                "cluster_id": cluster_id,
                "matched_pattern": pid,
                "matched_pattern_label": pat["label"],
                "family": pat["family"],
                "x": round(anchor["x"] + dx, 4),
                "y": round(anchor["y"] + dy, 4),
                "is_outlier": False,
                "anomaly_score": None,
                "next_stage": run.get("next_stage"),
                "total_controlled_ms": run.get("summary", {}).get("total_controlled_ms"),
                "computed_ops": computed_ops,
                "reused_ops": reused_ops,
                "computed_feature_count": len(_extract_computed_numeric_features(run)),
                "positioning_note": "由已命中模式的完整特征原型锚定，团内相对位置仅使用已计算特征（未补算、未补零）",
            })

        ratio = len(m_runs) / total_samples if total_samples else 0.0
        clusters_out.append({
            "cluster_id": cluster_id,
            "kind": "known_pattern",
            "pattern_id": pid,
            "label": pat["label"],
            "family": pat["family"],
            "count": len(m_runs),
            "batch_ratio": round(ratio, 4),
            "centroid_x": anchor["x"],
            "centroid_y": anchor["y"],
            "radius": round(radius + 0.025, 4),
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
        is_outlier = bool(dist >= outlier_thresh or (lbl == -1 and score >= 0.55))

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
            "point_type": "unmatched_outlier" if is_outlier and lbl == -1 else "unmatched_full",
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
        is_suspicious = mean_score >= 0.42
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
            "projection": "pca_2d",
            "explained_variance_ratio": explained,
            "missing_feature_policy": "no_precompute_no_zero_imputation",
        },
        "baseline": {
            "x": 0.0,
            "y": 0.0,
            "outlier_distance_threshold": round(outlier_thresh, 4),
            "unmatched_full_count": len(valid_unmatched_runs),
        },
        "summary": {
            "total_samples": total_samples,
            "matched_count": matched_total,
            "matched_ratio": round(matched_total / total_samples, 4) if total_samples else 0.0,
            "unmatched_full_count": len(valid_unmatched_runs),
            "unmatched_ratio": round(len(valid_unmatched_runs) / total_samples, 4) if total_samples else 0.0,
            "incomplete_count": len(incomplete_runs),
            "known_pattern_clusters": len(matched_by_pattern),
            "unmatched_clusters": len(cluster_buckets),
            "outlier_count": len(outlier_indices),
            "frequency_suggested_order": freq_sorted_order,
        },
        "anchors": anchors_out,
        "clusters": clusters_out,
        "points": points,
    }
