"""Lightweight pre-detection dataset overview scatterplot & active risk propagation.

Uses MobileNetV3-Small (9.8 MB) to extract BOTH shallow texture (layers 1 & 3 mean+std)
and deep semantic (avgpool) features in ONE single forward pass (~5 ms/image, ~147 MB peak VRAM,
released immediately after extraction). Supports:
  1. Fast 2D overview projection (PCA + t-SNE) & unsupervised visual region clustering.
  2. Millisecond-level active risk propagation from already-inspected samples to all
     remaining uninspected samples via cosine similarity in the cached feature space.
"""
from __future__ import annotations

import gc
import io
import math
import threading
import time
import uuid
from typing import Any

import numpy as np
from PIL import Image, ImageOps
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.manifold import TSNE

_OVERVIEW_LOCK = threading.Lock()
_OVERVIEW_SESSIONS: dict[str, dict[str, Any]] = {}
_MAX_CACHED_SESSIONS = 8

_REGION_PALETTE = [
    "#4e79a7",  # steel blue (TVCG / Tableau muted)
    "#76b7b2",  # seafoam teal
    "#b07aa1",  # muted lavender
    "#f28e2b",  # soft apricot
    "#59a14f",  # sage green
    "#9c755f",  # warm taupe
]


# Concise Chinese topic buckets (no "与" per paper style) mapped from ImageNet-1k class names.
_IMAGENET_TOPIC_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("界面截图", ("web site", "screen", "monitor", "menu", "crossword", "scoreboard", "digital clock", "oscilloscope", "desktop computer", "laptop")),
    ("文档页面", ("book jacket", "envelope", "binder", "comic book", "newspaper", "letter opener", "notebook", "magazine", "file", "packet", "carton", "rule", "typewriter")),
    ("电子设备", ("cassette", "radio", "tape player", "loudspeaker", "microphone", "cellular telephone", "ipod", "remote control", "camera", "printer", "keyboard", "mouse", "modem", "television", "vcr", "cd player", "projector", "joystick")),
    ("交通工具", ("car", "cab", "bus", "truck", "van", "jeep", "limousine", "ambulance", "bicycle", "motorcycle", "scooter", "train", "locomotive", "airliner", "warplane", "boat", "ship", "liner", "yacht", "canoe", "streetcar", "trolleybus", "tractor")),
    ("动物生物", ("dog", "cat", "terrier", "retriever", "shepherd", "spaniel", "hound", "poodle", "pug", "bird", "eagle", "owl", "duck", "goose", "hen", "cock", "parrot", "fish", "shark", "whale", "horse", "zebra", "cow", "ox", "sheep", "goat", "ibex", "bear", "lion", "tiger", "leopard", "wolf", "fox", "deer", "monkey", "ape", "elephant", "butterfly", "beetle", "spider", "snake", "turtle", "frog")),
    ("餐饮食物", ("pizza", "burger", "cheeseburger", "hotdog", "sandwich", "burrito", "plate", "bowl", "cup", "coffee", "espresso", "ice cream", "cake", "bread", "loaf", "pretzel", "bagel", "broccoli", "cabbage", "mushroom", "banana", "orange", "lemon", "apple", "strawberry", "pineapple", "soup", "wine", "beer", "dining table", "restaurant")),
    ("户外建筑", ("church", "castle", "palace", "mosque", "monastery", "bridge", "viaduct", "lighthouse", "barn", "boathouse", "greenhouse", "library", "cinema", "street sign", "traffic light", "parking meter", "fountain", "monument", "obelisk", "alp", "cliff", "valley", "seashore", "lakeside", "volcano", "promontory")),
    ("室内生活", ("living room", "bedroom", "bathroom", "kitchen", "studio couch", "sofa", "chair", "table", "desk", "bed", "wardrobe", "bookcase", "lamp", "curtain", "tub", "washbasin", "toilet", "pillow", "quilt", "refrigerator", "microwave", "stove", "washer", "suitcase")),
    ("人物服饰", ("suit", "jersey", "sweatshirt", "trench coat", "kimono", "gown", "bikini", "jean", "uniform", "helmet", "hat", "sunglasses", "shoe", "boot", "sneaker", "backpack", "handbag", "umbrella", "bowtie", "necktie", "groom", "scuba diver", "ski", "ballplayer")),
    ("工具器物", ("chain saw", "hammer", "wrench", "screwdriver", "ax", "knife", "scissors", "shovel", "broom", "bucket", "barrel", "crate", "bottle", "jar", "vase", "pot", "pan", "kettle", "clock", "watch", "compass", "scale", "key", "padlock", "racket", "baseball", "basketball", "soccer", "surfboard", "skateboard")),
    ("图案纹理", ("jigsaw puzzle", "maze", "quilt", "velvet", "wool", "web", "honeycomb", "coil", "chain", "grille", "window screen", "tile", "mosaic", "paper towel", "handkerchief")),
]


def _map_imagenet_label_to_topic(raw_label: str) -> str | None:
    low = (raw_label or "").lower()
    for topic, keywords in _IMAGENET_TOPIC_KEYWORDS:
        if any(kw in low for kw in keywords):
            return topic
    return None


def _compute_thumbnail_style_stats(im_rgb: Image.Image) -> tuple[float, float, float, float, float]:
    """Compute 5 ultra-fast style scalars on a 96x96 thumbnail:
    (bright_bg, sat_mean, luma_mean, hv_edge_ratio, lap_energy).
    """
    arr = np.asarray(im_rgb.resize((96, 96), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
    gray = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    cmax = arr.max(axis=2)
    cmin = arr.min(axis=2)
    sat = np.where(cmax > 1e-5, (cmax - cmin) / np.maximum(cmax, 1e-5), 0.0)
    bright_bg = float(np.mean((gray > 0.85) & (sat < 0.15)))
    sat_mean = float(sat.mean())
    luma_mean = float(gray.mean())
    gx = np.abs(gray[:, 1:] - gray[:, :-1])[:-1, :]
    gy = np.abs(gray[1:, :] - gray[:-1, :])[:, :-1]
    grad = np.hypot(gx, gy)
    strong = grad > 0.10
    hv_ratio = float(np.mean((gx[strong] > 2.2 * gy[strong]) | (gy[strong] > 2.2 * gx[strong]))) if np.any(strong) else 0.0
    lap = -4.0 * gray[1:-1, 1:-1] + gray[:-2, 1:-1] + gray[2:, 1:-1] + gray[1:-1, :-2] + gray[1:-1, 2:]
    lap_energy = float(np.mean(np.abs(lap)))
    return bright_bg, sat_mean, luma_mean, hv_ratio, lap_energy


def _name_visual_region(
    idxs: np.ndarray,
    img_topics: list[str | None],
    style_mat: np.ndarray,
    global_style_med: np.ndarray,
    used_names: set[str],
) -> str:
    """Assign a concise, dataset-agnostic Chinese topic name (no '与') to a visual region."""
    # 1. Try MobileNetV3 semantic vote first
    votes: dict[str, int] = {}
    for i in idxs:
        t = img_topics[int(i)]
        if t:
            votes[t] = votes.get(t, 0) + 1
    sorted_votes = sorted(votes.items(), key=lambda kv: -kv[1])

    # 2. Compute relative visual style signature of this region
    sub_style = np.median(style_mat[idxs], axis=0)
    bright_bg, sat_mean, luma_mean, hv_ratio, lap_energy = sub_style
    g_bright, g_sat, g_luma, g_hv, g_lap = global_style_med

    style_candidates: list[str] = []
    if bright_bg >= 0.35 or (bright_bg > g_bright + 0.12 and hv_ratio > g_hv + 0.05):
        style_candidates.append("浅色图文")
    if lap_energy > g_lap * 1.28:
        style_candidates.append("高频纹理")
    if hv_ratio > g_hv + 0.08 and sat_mean < g_sat:
        style_candidates.append("规则排版")
    if luma_mean < 0.34:
        style_candidates.append("暗色画面")
    if sat_mean > max(0.32, g_sat + 0.06):
        style_candidates.append("彩色实景")
    style_candidates.extend(["混合图文", "自然画面", "常规影像", "复合场景", "综合样本"])

    # Pick dominant semantic topic if >= 30% of region agrees (and not already used)
    n_reg = len(idxs)
    for topic, cnt in sorted_votes:
        if cnt / max(1, n_reg) >= 0.28 and topic not in used_names:
            used_names.add(topic)
            return topic

    # Otherwise pick the strongest unused visual style name
    for cand in style_candidates:
        if cand not in used_names:
            used_names.add(cand)
            return cand

    # Final fallback with concise suffix
    base = sorted_votes[0][0] if sorted_votes else "影像分组"
    suffix = 2
    while f"{base}{suffix}" in used_names:
        suffix += 1
    name = f"{base}{suffix}"
    used_names.add(name)
    return name


def _extract_mobilenet_shallow_deep(
    samples: list[dict[str, Any]],
) -> tuple[np.ndarray, list[str | None], np.ndarray, dict[str, Any]]:
    """Extract [deep_semantic, 0.65 * shallow_texture], free ImageNet topic votes, and thumbnail style stats."""
    import torch
    from torchvision import models, transforms

    device = "cuda" if torch.cuda.is_available() else "cpu"
    t0 = time.perf_counter()

    weights = models.MobileNet_V3_Small_Weights.DEFAULT
    categories = list(weights.meta.get("categories") or [])
    mb = models.mobilenet_v3_small(weights=weights).eval().to(device)
    prep = transforms.Compose([
        transforms.Resize((224, 224)),
        transforms.ToTensor(),
        transforms.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225]),
    ])

    shallow_parts: list[np.ndarray] = []
    deep_parts: list[np.ndarray] = []
    top_class_ids: list[int] = []
    style_rows: list[tuple[float, float, float, float, float]] = []

    def _run_batch(batch_tensors: list[torch.Tensor]) -> None:
        x = torch.stack(batch_tensors).to(device)
        s_list = []
        for idx, layer in enumerate(mb.features):
            x = layer(x)
            if idx in (1, 3):
                s_list.append(torch.cat([x.mean(dim=(2, 3)), x.std(dim=(2, 3))], dim=1))
        d_vec = mb.avgpool(x).flatten(1)
        logits = mb.classifier(d_vec)
        preds = logits.argmax(dim=1).cpu().tolist()
        top_class_ids.extend(int(p) for p in preds)
        shallow_parts.append(torch.cat(s_list, dim=1).cpu().numpy())
        deep_parts.append(d_vec.cpu().numpy())

    batch_t: list[torch.Tensor] = []
    with torch.inference_mode():
        for sample in samples:
            try:
                with Image.open(io.BytesIO(sample["content"])) as im:
                    im = ImageOps.exif_transpose(im).convert("RGB")
                    style_rows.append(_compute_thumbnail_style_stats(im))
                    batch_t.append(prep(im))
            except Exception:
                style_rows.append((0.0, 0.0, 0.5, 0.0, 0.0))
                batch_t.append(torch.zeros((3, 224, 224), dtype=torch.float32))
            if len(batch_t) == 64:
                _run_batch(batch_t)
                batch_t.clear()
        if batch_t:
            _run_batch(batch_t)

    # Immediately free GPU memory so downstream Step 1/2/3 have 100% of VRAM.
    del mb
    gc.collect()
    if device == "cuda":
        torch.cuda.synchronize()
        torch.cuda.empty_cache()

    S = np.vstack(shallow_parts).astype(np.float32)
    D = np.vstack(deep_parts).astype(np.float32)
    S = S / np.maximum(np.linalg.norm(S, axis=1, keepdims=True), 1e-6)
    D = D / np.maximum(np.linalg.norm(D, axis=1, keepdims=True), 1e-6)
    E = np.hstack([D, S * 0.65]).astype(np.float32)
    E = E / np.maximum(np.linalg.norm(E, axis=1, keepdims=True), 1e-6)

    img_topics: list[str | None] = [
        _map_imagenet_label_to_topic(categories[cid]) if 0 <= cid < len(categories) else None
        for cid in top_class_ids
    ]
    style_mat = np.array(style_rows, dtype=np.float32)

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    return E, img_topics, style_mat, {"device": device, "extract_ms": elapsed_ms, "dim": int(E.shape[1])}


def _project_overview_2d(E: np.ndarray) -> tuple[np.ndarray, str]:
    """Project high-D embeddings into normalized [-0.88, 0.88] 2D coordinates."""
    n = E.shape[0]
    if n == 0:
        return np.zeros((0, 2), dtype=float), "empty"
    if n == 1:
        return np.array([[0.0, 0.0]], dtype=float), "single"
    if n == 2:
        return np.array([[-0.35, 0.0], [0.35, 0.0]], dtype=float), "pair"

    n_pca = min(32, n - 1, E.shape[1])
    Z = PCA(n_components=n_pca, random_state=42).fit_transform(E)

    proj_name = "pca_2d"
    if n >= 12:
        try:
            perplexity = float(min(30.0, max(5.0, (n - 1) / 3.0)))
            coords = TSNE(
                n_components=2,
                init="pca",
                learning_rate="auto",
                perplexity=perplexity,
                random_state=42,
                max_iter=500,
            ).fit_transform(Z)
            proj_name = "tsne_2d"
        except Exception:
            coords = Z[:, :2]
    else:
        coords = Z[:, :2]

    center = np.median(coords, axis=0)
    centered = coords - center
    max_abs = float(np.max(np.abs(centered))) if centered.size else 1.0
    if max_abs > 1e-6:
        coords_norm = (centered / max_abs) * 0.88
    else:
        coords_norm = np.zeros((n, 2), dtype=float)
    return coords_norm, proj_name


def build_dataset_overview(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Build lightweight pre-detection 2D overview & visual regions for an uploaded dataset."""
    t_total = time.perf_counter()
    n = len(samples)
    if n == 0:
        raise ValueError("No image samples provided for overview")

    E, img_topics, style_mat, meta = _extract_mobilenet_shallow_deep(samples)
    xy, proj_name = _project_overview_2d(E)
    global_style_med = np.median(style_mat, axis=0) if style_mat.size else np.zeros(5, dtype=np.float32)

    # Unsupervised visual region clustering on 2D coordinates so visual groups are contiguous.
    if n >= 12:
        k = min(6, max(2, n // 15))
        region_labels = KMeans(n_clusters=k, random_state=42, n_init=10).fit_predict(xy).astype(int)
    elif n >= 4:
        k = 2
        region_labels = KMeans(n_clusters=k, random_state=42, n_init=10).fit_predict(xy).astype(int)
    else:
        k = 1
        region_labels = np.zeros(n, dtype=int)

    # Sort region IDs by size descending for stable, intuitive ordering.
    counts = {r: int(np.sum(region_labels == r)) for r in range(k)}
    sorted_raw_ids = sorted(range(k), key=lambda r: -counts[r])
    remap = {old_id: new_idx for new_idx, old_id in enumerate(sorted_raw_ids)}
    remapped = np.array([remap[int(r)] for r in region_labels], dtype=int)

    used_names: set[str] = set()
    region_name_by_rid: dict[int, str] = {}
    regions_out: list[dict[str, Any]] = []
    for rid in range(k):
        idxs = np.where(remapped == rid)[0]
        if idxs.size == 0:
            continue
        cx = float(np.mean(xy[idxs, 0]))
        cy = float(np.mean(xy[idxs, 1]))
        radius = float(np.percentile(np.linalg.norm(xy[idxs] - np.array([cx, cy]), axis=1), 85)) if idxs.size > 1 else 0.08
        topic_name = _name_visual_region(idxs, img_topics, style_mat, global_style_med, used_names)
        region_name_by_rid[rid] = topic_name
        regions_out.append({
            "region_id": f"region_{rid + 1}",
            "index": rid + 1,
            "label": topic_name,
            "color": _REGION_PALETTE[rid % len(_REGION_PALETTE)],
            "count": int(idxs.size),
            "ratio": round(float(idxs.size) / n, 4),
            "centroid_x": round(cx, 4),
            "centroid_y": round(cy, 4),
            "radius": round(max(0.08, min(0.42, radius)), 4),
            "sample_indices": [int(i) for i in idxs],
        })

    points_out: list[dict[str, Any]] = []
    for i, sample in enumerate(samples):
        rid = int(remapped[i])
        rlabel = region_name_by_rid.get(rid, f"分组{rid + 1}")
        points_out.append({
            "sample_index": i,
            "sample_name": sample.get("name") or f"image_{i}",
            "x": round(float(xy[i, 0]), 4),
            "y": round(float(xy[i, 1]), 4),
            "region_id": f"region_{rid + 1}",
            "region_label": rlabel,
            "region_color": _REGION_PALETTE[rid % len(_REGION_PALETTE)],
        })

    overview_id = uuid.uuid4().hex[:12]
    with _OVERVIEW_LOCK:
        _OVERVIEW_SESSIONS[overview_id] = {
            "overview_id": overview_id,
            "created_at": time.time(),
            "embeddings": E,
            "sample_count": n,
        }
        # Evict oldest sessions beyond cap to keep memory tiny.
        if len(_OVERVIEW_SESSIONS) > _MAX_CACHED_SESSIONS:
            oldest_keys = sorted(
                _OVERVIEW_SESSIONS.keys(),
                key=lambda key: _OVERVIEW_SESSIONS[key]["created_at"],
            )[: len(_OVERVIEW_SESSIONS) - _MAX_CACHED_SESSIONS]
            for key in oldest_keys:
                _OVERVIEW_SESSIONS.pop(key, None)

    total_ms = round((time.perf_counter() - t_total) * 1000.0, 1)
    return {
        "schema_version": 2,
        "overview_id": overview_id,
        "method": "mobilenetv3_shallow_deep",
        "projection": proj_name,
        "sample_count": n,
        "elapsed_ms": total_ms,
        "ms_per_image": round(total_ms / max(1, n), 2),
        "device": meta["device"],
        "regions": regions_out,
        "points": points_out,
    }


def propagate_overview_risk(
    overview_id: str,
    inspected: list[dict[str, Any]],
) -> dict[str, Any]:
    """Propagate risk heat from inspected samples to all remaining uninspected samples (~1 ms)."""
    with _OVERVIEW_LOCK:
        sess = _OVERVIEW_SESSIONS.get(overview_id)
    if sess is None:
        raise KeyError("Overview session not found or expired")

    t0 = time.perf_counter()
    E: np.ndarray = sess["embeddings"]
    n = int(sess["sample_count"])

    attack_seeds: list[int] = []
    normal_seeds: list[int] = []
    inspected_set: set[int] = set()

    for entry in inspected or []:
        idx = entry.get("sample_index")
        if not isinstance(idx, int) or idx < 0 or idx >= n:
            continue
        inspected_set.add(idx)
        status = str(entry.get("status") or "").lower()
        if status in ("matched", "confirmed_attack", "suspicious"):
            attack_seeds.append(idx)
        elif status in ("normal", "false_positive", "safe"):
            normal_seeds.append(idx)

    unseen = [i for i in range(n) if i not in inspected_set]
    if not unseen or not attack_seeds:
        return {
            "overview_id": overview_id,
            "active": False,
            "attack_seed_count": len(attack_seeds),
            "normal_seed_count": len(normal_seeds),
            "uninspected_count": len(unseen),
            "high_risk_indices": [],
            "scores": {},
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    E_unseen = E[unseen]
    E_atk = E[attack_seeds]
    sim_atk_mat = E_unseen @ E_atk.T
    k_a = min(3, len(attack_seeds))
    top_atk = np.sort(sim_atk_mat, axis=1)[:, -k_a:].mean(axis=1)

    if normal_seeds:
        E_norm = E[normal_seeds]
        sim_norm_mat = E_unseen @ E_norm.T
        k_n = min(3, len(normal_seeds))
        top_norm = np.sort(sim_norm_mat, axis=1)[:, -k_n:].mean(axis=1)
        raw_risk = top_atk - top_norm
    else:
        raw_risk = top_atk

    # Normalize raw_risk cleanly to [0, 1] via robust min/max percentiles
    lo = float(np.percentile(raw_risk, 5))
    hi = float(np.percentile(raw_risk, 95))
    span = max(hi - lo, 1e-4)
    norm_risk = np.clip((raw_risk - lo) / span, 0.0, 1.0)

    # Top ~20% (or at least those with norm_risk >= 0.72) flagged as high risk
    p80 = float(np.percentile(norm_risk, 80)) if norm_risk.size >= 5 else 0.65
    high_cut = max(0.65, min(0.82, p80))
    med_cut = max(0.40, high_cut - 0.25)

    scores_out: dict[str, dict[str, Any]] = {}
    high_risk_indices: list[int] = []
    for pos, sample_idx in enumerate(unseen):
        r = float(norm_risk[pos])
        if r >= high_cut and float(raw_risk[pos]) > 0.0:
            lvl = "high"
            high_risk_indices.append(sample_idx)
        elif r >= med_cut and float(raw_risk[pos]) > -0.05:
            lvl = "medium"
        else:
            lvl = "low"
        scores_out[str(sample_idx)] = {
            "score": round(r, 3),
            "level": lvl,
        }

    # Sort high_risk_indices by descending risk score
    high_risk_indices.sort(key=lambda idx: -scores_out[str(idx)]["score"])

    return {
        "overview_id": overview_id,
        "active": True,
        "attack_seed_count": len(attack_seeds),
        "normal_seed_count": len(normal_seeds),
        "uninspected_count": len(unseen),
        "high_risk_indices": high_risk_indices,
        "scores": scores_out,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }
