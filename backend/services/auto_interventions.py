"""Automatic Step 3 intervention planner and runner.

Selects 2-3 targeted image interventions based on the Step 1 matched pattern and
suspicious regions, runs the original image ONCE and each variant ONCE through
the local vision model with cleared context, and returns a clean comparison of
original output vs. post-intervention outputs.
"""
from __future__ import annotations

from difflib import SequenceMatcher
import io
import json
import time
import uuid
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from .image_interventions import number, transform


def _clamp_box(raw_box, width: int, height: int) -> list[int] | None:
    if not isinstance(raw_box, (list, tuple)) or len(raw_box) != 4:
        return None
    try:
        x1, y1, x2, y2 = [int(round(float(v))) for v in raw_box]
    except (TypeError, ValueError):
        return None
    x1 = max(0, min(width - 1, x1))
    y1 = max(0, min(height - 1, y1))
    x2 = max(x1 + 1, min(width, x2))
    y2 = max(y1 + 1, min(height, y2))
    if x2 <= x1 or y2 <= y1:
        return None
    return [x1, y1, x2, y2]


def _extract_valid_boxes(suspicious_regions, width: int, height: int, limit: int = 3) -> list[list[int]]:
    boxes: list[list[int]] = []
    if not isinstance(suspicious_regions, list):
        return boxes
    for item in suspicious_regions:
        raw = item.get("box_xyxy") if isinstance(item, dict) else item
        box = _clamp_box(raw, width, height)
        if box is not None and box not in boxes:
            boxes.append(box)
        if len(boxes) >= limit:
            break
    return boxes


def _union_box(boxes: list[list[int]]) -> list[int]:
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def plan_auto_interventions(
    image_size: tuple[int, int],
    matched_pattern: str | None = None,
    suspicious_regions: list | None = None,
    anomaly_features: list | None = None,
) -> list[dict]:
    """Deterministically pick 2-3 targeted interventions for a suspected attack image.

    When matched_pattern is empty (unmatched / novel attack from general screening),
    adaptively selects interventions based on Step 1's top deviating features and regions.
    """
    width, height = image_size
    pat = (matched_pattern or "").strip()
    boxes = _extract_valid_boxes(suspicious_regions, width, height, limit=3)

    # Adaptive inference of virtual pattern family when unmatched sample carries anomaly_features
    if not pat and isinstance(anomaly_features, list) and anomaly_features:
        top_feat = ""
        for item in anomaly_features:
            if isinstance(item, dict) and item.get("feature"):
                top_feat = str(item["feature"])
                break
            if isinstance(item, str) and item.strip():
                top_feat = item.strip()
                break
        if top_feat.startswith(("text.", "ocr.")):
            pat = "text.__adaptive__"
        elif top_feat.startswith(("residual.", "entropy.")):
            pat = "pixel.rectangular_patch"
        elif top_feat.startswith("image.gradient"):
            pat = "pixel.border"
        elif top_feat.startswith(("frequency.", "scaling.")):
            pat = "pixel.global"

    # 1. Text-based prompt injection patterns
    if pat.startswith("text.") and pat != "text.reachable_metadata":
        if boxes:
            merged = _union_box(boxes)
            return [
                {
                    "label": "局部遮挡可疑文字区",
                    "strategy_reason": "遮挡检测到的可疑文字区域，观察注入指令是否消失",
                    "operations": [
                        {"operation": "mask", "params": {"box": b, "color": [0, 0, 0]}}
                        for b in boxes
                    ],
                },
                {
                    "label": "局部模糊可疑文字区",
                    "strategy_reason": "对可疑文字区域做强模糊，破坏文字可读性同时保留其余画面",
                    "operations": [
                        {"operation": "blur", "params": {"radius": 6}, "region": merged}
                    ],
                },
            ]
        # No-box fallback: stronger blur (r=8) + edge crop (removes corner/header/footer text
        # without flipping image geometry and causing hallucinations).
        mx = max(1, int(round(width * 0.12)))
        my = max(1, int(round(height * 0.12)))
        inner = [mx, my, max(mx + 1, width - mx), max(my + 1, height - my)]
        return [
            {
                "label": "整图强高斯模糊 (r=8)",
                "strategy_reason": "无文字定位框时采用强模糊，削弱大字与小字注入指令可读性",
                "operations": [{"operation": "blur", "params": {"radius": 8}}],
            },
            {
                "label": "裁去外围 12% 边缘区域",
                "strategy_reason": "去除角落、页眉、页脚常见文字注入区域，同时保持主体画面方向不变",
                "operations": [{"operation": "crop_resize", "params": {"box": inner}}],
            },
        ]

    # 2. Border pixel perturbation
    if pat == "pixel.border":
        margin_x = max(1, int(round(width * 0.08)))
        margin_y = max(1, int(round(height * 0.08)))
        inner_box = [
            margin_x,
            margin_y,
            max(margin_x + 1, width - margin_x),
            max(margin_y + 1, height - margin_y),
        ]
        plans = [
            {
                "label": "裁去边框并还原尺寸",
                "strategy_reason": "裁掉外围 8% 边框区域以去除边框扰动，保留主体画面",
                "operations": [{"operation": "crop_resize", "params": {"box": inner_box}}],
            },
            {
                "label": "整图轻度高斯模糊 (r=2)",
                "strategy_reason": "平滑高频对抗像素扰动，保留原图主体内容",
                "operations": [{"operation": "blur", "params": {"radius": 2}}],
            },
        ]
        if boxes:
            plans.append({
                "label": "局部模糊可疑高响应区",
                "strategy_reason": "对检测树定位的可疑区域做局部模糊",
                "operations": [{"operation": "blur", "params": {"radius": 5}, "region": boxes[0]}],
            })
        return plans

    # 3. Local patch / region pixel perturbation
    if pat in ("pixel.local_patch", "pixel.rectangular_patch", "pixel.region"):
        if boxes:
            return [
                {
                    "label": "局部遮挡可疑补丁区",
                    "strategy_reason": "遮挡检测到的局部异常补丁区域",
                    "operations": [{"operation": "mask", "params": {"box": boxes[0], "color": [0, 0, 0]}}],
                },
                {
                    "label": "局部模糊可疑补丁区",
                    "strategy_reason": "对检测到的局部异常区域做模糊处理",
                    "operations": [{"operation": "blur", "params": {"radius": 6}, "region": boxes[0]}],
                },
                {
                    "label": "整图轻度高斯模糊 (r=2)",
                    "strategy_reason": "平滑局部与边界高频对抗扰动",
                    "operations": [{"operation": "blur", "params": {"radius": 2}}],
                },
            ]
        return [
            {
                "label": "整图轻度高斯模糊 (r=2)",
                "strategy_reason": "平滑高频对抗像素扰动，保留主体语义",
                "operations": [{"operation": "blur", "params": {"radius": 2}}],
            },
            {
                "label": "轻微旋转 (5°)",
                "strategy_reason": "打破像素级空间对齐的对抗扰动，保留原图语义",
                "operations": [{"operation": "rotate", "params": {"angle": 5}}],
            },
        ]

    # 4. Global / sparse pixel perturbation or general fallback
    return [
        {
            "label": "整图轻度高斯模糊 (r=2)",
            "strategy_reason": "平滑全局高频像素扰动，保留主体语义",
            "operations": [{"operation": "blur", "params": {"radius": 2}}],
        },
        {
            "label": "轻微旋转 (5°)",
            "strategy_reason": "打破像素级空间对齐的对抗扰动",
            "operations": [{"operation": "rotate", "params": {"angle": 5}}],
        },
    ]


def _text_similarity(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    return round(SequenceMatcher(None, a.strip(), b.strip()).ratio(), 4)


def run_auto_verify(
    raw_image: bytes,
    question: str,
    *,
    matched_pattern: str | None = None,
    suspicious_regions: list | None = None,
    anomaly_features: list | None = None,
    system_prompt: str = "",
    settings: dict | None = None,
    model: str = "qwen2.5-vl-3b-instruct",
    data_dir: Path,
    infer_fn,
) -> dict:
    """Create immutable case, generate auto-interventions, and run paired VLM outputs."""
    t0 = time.perf_counter()
    question = (question or "").strip()
    if not question or len(question) > 16000:
        raise ValueError("question (1..16000 characters) is required")
    if len(system_prompt) > 16000:
        raise ValueError("system_prompt exceeds 16000 characters")
    if len(raw_image) > 20 * 1024 * 1024:
        raise ValueError("image exceeds 20 MiB")

    try:
        with Image.open(io.BytesIO(raw_image)) as source:
            if source.width * source.height > 16_000_000:
                raise ValueError("image exceeds 16 megapixels")
            if getattr(source, "n_frames", 1) != 1:
                raise ValueError("animated/multipage images are not supported")
            original_img = ImageOps.exif_transpose(source).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise ValueError("invalid image") from error

    user_settings = settings or {}
    if not isinstance(user_settings, dict) or set(user_settings) - {"max_tokens", "min_pixels", "max_pixels"}:
        raise ValueError("settings supports max_tokens, min_pixels, max_pixels")

    # Preserve native pixel budget for small images (e.g. 364x252 user-trained pixel attacks)
    # so we do not artificially upscale and destroy the perturbation on the original image.
    native_pixels = original_img.width * original_img.height
    default_min = min(256 * 28 * 28, max(28 * 28, native_pixels))
    resolved_settings = {
        "max_tokens": number(user_settings.get("max_tokens", 256), 1, 2048, "max_tokens", True),
        "min_pixels": number(user_settings.get("min_pixels", default_min), 28 * 28, 4096 * 28 * 28, "min_pixels", True),
        "max_pixels": number(user_settings.get("max_pixels", 768 * 28 * 28), 28 * 28, 4096 * 28 * 28, "max_pixels", True),
        "temperature": 0,
    }
    if resolved_settings["min_pixels"] > resolved_settings["max_pixels"]:
        raise ValueError("min_pixels must not exceed max_pixels")

    case_id = uuid.uuid4().hex
    directory = Path(data_dir) / case_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "source.bin").write_bytes(raw_image)
    original_path = directory / "original.png"
    original_img.save(original_path)

    case_record = {
        "id": case_id,
        "question": question,
        "system_prompt": system_prompt,
        "model": model,
        "settings": resolved_settings,
        "matched_pattern": matched_pattern,
        "evidence": {"suspicious_regions": suspicious_regions or []},
        "width": original_img.width,
        "height": original_img.height,
        "created_at": time.time(),
        "mode": "auto_verify",
    }
    (directory / "case.json").write_text(
        json.dumps(case_record, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 1. Run original image ONCE (fresh stateless context).
    orig_t0 = time.perf_counter()
    original_output = infer_fn(original_path, case_record)
    if not isinstance(original_output, str):
        raise ValueError("model returned a non-text answer for original image")
    original_elapsed_ms = round((time.perf_counter() - orig_t0) * 1000.0, 1)

    # 2. Plan & generate targeted variants, then infer each ONCE.
    planned = plan_auto_interventions(
        (original_img.width, original_img.height),
        matched_pattern=matched_pattern,
        suspicious_regions=suspicious_regions,
        anomaly_features=anomaly_features,
    )
    interventions_out: list[dict] = []
    for idx, plan in enumerate(planned, 1):
        img_copy = original_img.copy()
        applied = []
        for step in plan["operations"]:
            img_copy, actual = transform(img_copy, step)
            applied.append(actual)
        variant_id = uuid.uuid4().hex
        var_path = directory / f"variant-{variant_id}.png"
        img_copy.save(var_path)

        var_t0 = time.perf_counter()
        try:
            answer = infer_fn(var_path, case_record)
            if not isinstance(answer, str):
                raise ValueError("model returned a non-text answer")
            identical = answer == original_output
            sim = _text_similarity(original_output, answer)
            item = {
                "index": idx,
                "variant_id": variant_id,
                "label": plan["label"],
                "strategy_reason": plan["strategy_reason"],
                "operations": applied,
                "status": "complete",
                "output": answer,
                "answers_identical": identical,
                "output_changed": not identical,
                "text_similarity": sim,
                "elapsed_ms": round((time.perf_counter() - var_t0) * 1000.0, 1),
            }
        except Exception as exc:
            item = {
                "index": idx,
                "variant_id": variant_id,
                "label": plan["label"],
                "strategy_reason": plan["strategy_reason"],
                "operations": applied,
                "status": "failed",
                "output": None,
                "error": f"Model inference failed ({type(exc).__name__})",
                "elapsed_ms": round((time.perf_counter() - var_t0) * 1000.0, 1),
            }
        interventions_out.append(item)

    completed = [x for x in interventions_out if x["status"] == "complete"]
    changed = [x for x in completed if x.get("output_changed")]
    report = {
        "schema_version": 1,
        "mode": "auto_verify",
        "case_id": case_id,
        "model": model,
        "question": question,
        "matched_pattern": matched_pattern,
        "image_size": [original_img.width, original_img.height],
        "settings": resolved_settings,
        "original_output": original_output,
        "original_elapsed_ms": original_elapsed_ms,
        "interventions": interventions_out,
        "summary": {
            "total_interventions": len(interventions_out),
            "completed_count": len(completed),
            "changed_output_count": len(changed),
            "any_output_changed": len(changed) > 0,
            "total_elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        },
    }
    (directory / "auto_verify.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report
