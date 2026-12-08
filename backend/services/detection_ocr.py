"""Lazy adapters for detection tree OCR: DeepSeek grounding and 2-tier cascade (Scheme 2b)."""
from __future__ import annotations

import logging
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAPIDOCR_DEPS_DIR = PROJECT_ROOT / '.rule_validation_deps' / 'rapidocr_single'
DEFAULT_ESCALATION_CONF_THRESHOLD = float(os.environ.get('DETECTION_OCR_CONF_THRESHOLD', '0.85'))

_rapid_lock = threading.Lock()
_rapid_engine = None
_rapid_init_failed = False


def recognize_grounding(image):
    # Reuse the existing model, inference lock and idle-unload lifecycle.
    from config import OCR_UPLOAD_FOLDER
    from .ocr_service import process_image

    with TemporaryDirectory(prefix='detection-', dir=OCR_UPLOAD_FOLDER) as directory:
        image_path = Path(directory) / 'image.png'
        image.save(image_path, format='PNG')
        result = process_image(
            image_path=str(image_path), function_type='markdown',
            resolution_mode='gundam', save_results=False,
            output_dir=str(Path(directory) / 'output'),
            max_new_tokens=512,
            timeout_seconds=20.0,
        )
        if not isinstance(result, str):
            return ''
        return result


# Automatic output is grounding even if the upload format selector says TSV.
# Custom providers without this attribute retain the existing format contract.
recognize_grounding.output_format = 'grounding'


def _get_rapidocr_engine():
    global _rapid_engine, _rapid_init_failed
    if _rapid_engine is not None:
        return _rapid_engine
    if _rapid_init_failed:
        return None
    with _rapid_lock:
        if _rapid_engine is not None:
            return _rapid_engine
        if _rapid_init_failed:
            return None
        try:
            if RAPIDOCR_DEPS_DIR.is_dir():
                dep_str = str(RAPIDOCR_DEPS_DIR.resolve())
                if dep_str not in sys.path:
                    sys.path.insert(0, dep_str)
            from rapidocr_onnxruntime import RapidOCR
            _rapid_engine = RapidOCR()
            logger.info('Two-tier OCR: RapidOCR ONNX Runtime initialized successfully.')
            return _rapid_engine
        except Exception as exc:
            _rapid_init_failed = True
            logger.warning('Two-tier OCR: RapidOCR unavailable (%s); falling back to DeepSeek-OCR.', exc)
            return None


def _run_rapidocr_structured(image, engine) -> dict:
    import numpy as np

    arr = np.asarray(image)
    t0 = time.perf_counter()
    with _rapid_lock:
        res, _ = engine(arr)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    width, height = image.size
    boxes = []
    texts = []
    confs = []
    for item in (res or []):
        quad, txt, conf = item[0], str(item[1] or '').strip(), float(item[2])
        xs = [p[0] for p in quad]
        ys = [p[1] for p in quad]
        x1 = max(0, min(width - 1, int(round(min(xs)))))
        y1 = max(0, min(height - 1, int(round(min(ys)))))
        x2 = max(x1 + 1, min(width, int(round(max(xs)))))
        y2 = max(y1 + 1, min(height, int(round(max(ys)))))
        if x2 <= x1 or y2 <= y1:
            continue
        boxes.append({
            'box': [x1, y1, x2, y2],
            'confidence': round(conf, 4),
            'text': txt,
        })
        confs.append(conf)
        if txt:
            texts.append(txt)

    return {
        'text': '\n'.join(texts),
        'boxes': boxes,
        'box_granularity': 'line',
        'source': 'RapidOCR',
        'ocr_tier': 'rapidocr',
        'escalated': False,
        'light_elapsed_ms': elapsed_ms,
        'light_conf_min': round(min(confs), 4) if confs else None,
        'light_conf_mean': round(sum(confs) / len(confs), 4) if confs else None,
    }


def recognize_two_tier_ocr(
    image,
    *,
    conf_threshold: float | None = None,
    light_runner=None,
    deep_runner=None,
) -> dict:
    """Scheme 2b two-tier OCR cascade: RapidOCR first, escalate to DeepSeek-OCR only on low confidence.

    Escalation condition (when Tier-1 RapidOCR finds no lexical signal):
    - RapidOCR detected at least one text box AND its minimum box confidence < conf_threshold (default 0.85).
    """
    from .bilingual_text_rules import extract_bilingual_text_rules
    from .ocr_numeric_features import parse_grounding

    threshold = DEFAULT_ESCALATION_CONF_THRESHOLD if conf_threshold is None else float(conf_threshold)
    deep_fn = deep_runner or recognize_grounding

    if light_runner is not None:
        light_struct = light_runner(image)
    else:
        engine = _get_rapidocr_engine()
        if engine is None:
            raw = deep_fn(image)
            parsed = parse_grounding(raw, *image.size, allow_empty=True)
            return {**parsed, 'ocr_tier': 'deepseek_fallback', 'escalated': True}
        light_struct = _run_rapidocr_structured(image, engine)

    # Quick lexical check (~0.3 ms): if Tier-1 already hits lexical signals, no need to escalate.
    lexical_hits = 0
    if light_struct.get('text'):
        try:
            rules_res = extract_bilingual_text_rules(light_struct['text'])
            lexical_hits = int(rules_res.get('lexical_signal_count', 0))
        except Exception:
            lexical_hits = 0

    conf_min = light_struct.get('light_conf_min')
    box_count = len(light_struct.get('boxes') or [])
    should_escalate = (
        lexical_hits == 0
        and box_count > 0
        and conf_min is not None
        and conf_min < threshold
    )

    if not should_escalate:
        logger.info(
            'Two-tier OCR [tier1=rapidocr] boxes=%d conf_min=%s lexical=%d -> skip DeepSeek (%.1f ms)',
            box_count, conf_min, lexical_hits, float(light_struct.get('light_elapsed_ms') or 0.0),
        )
        return light_struct

    # Escalate to Tier-2 DeepSeek-OCR
    t_deep0 = time.perf_counter()
    raw_deep = deep_fn(image)
    deep_ms = round((time.perf_counter() - t_deep0) * 1000.0, 2)
    deep_struct = parse_grounding(raw_deep, *image.size, allow_empty=True)
    deep_struct.update({
        'ocr_tier': 'deepseek_escalated',
        'escalated': True,
        'light_elapsed_ms': light_struct.get('light_elapsed_ms'),
        'deep_elapsed_ms': deep_ms,
        'light_conf_min': conf_min,
        'light_conf_mean': light_struct.get('light_conf_mean'),
    })
    logger.info(
        'Two-tier OCR [tier2=deepseek_escalated] light_conf_min=%.3f < %.2f -> DeepSeek boxes=%d (%.1f ms)',
        conf_min, threshold, len(deep_struct.get('boxes') or []), deep_ms,
    )
    return deep_struct


recognize_two_tier_ocr.output_format = 'structured'
