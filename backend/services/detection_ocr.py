"""Adapters for OCR providers that receive a normalized detection image."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

DEFAULT_OCR_ENGINE = 'deepseek'
PADDLE_ENGINE = 'pp-ocrv6-small'
PADDLE_LABEL = 'PP-OCRv6-small'
PADDLE_FORMAT = 'paddle-lines'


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
        )
        if not isinstance(result, str) or not result.strip():
            raise RuntimeError('OCR returned no structured output')
        return result


# Automatic output is grounding even if the upload format selector says TSV.
# Custom providers without this attribute retain the existing format contract.
recognize_grounding.output_format = 'grounding'


def register_paddle_ocr(app, recognize_lines):
    """Register a callable that returns text, confidence and pixel box per line."""
    if not callable(recognize_lines):
        raise TypeError('Paddle OCR provider must be callable')

    def provider(image):
        return json.dumps(list(recognize_lines(image)), ensure_ascii=False, allow_nan=False)

    provider.output_format = PADDLE_FORMAT
    app.config['DETECTION_PADDLE_OCR_PROVIDER'] = provider


def ocr_providers(config):
    return {
        DEFAULT_OCR_ENGINE: ('DeepSeek OCR', config.get('DETECTION_OCR_PROVIDER')),
        PADDLE_ENGINE: (PADDLE_LABEL, config.get('DETECTION_PADDLE_OCR_PROVIDER')),
    }


def parse_paddle_lines(raw, width, height):
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError('PP-OCR 结果应为逐行数据。')
    boxes = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('text'), str):
            raise ValueError('PP-OCR 文字行格式无效。')
        box, confidence = row.get('box'), row.get('confidence')
        if not isinstance(box, list) or len(box) != 4 or any(type(value) is not int for value in box):
            raise ValueError('PP-OCR 文字框需要四个整数像素坐标。')
        if not (0 <= box[0] < box[2] <= width and 0 <= box[1] < box[3] <= height):
            raise ValueError('PP-OCR 文字框超出原图范围。')
        if confidence is not None and (
            type(confidence) not in (int, float) or not 0 <= confidence <= 1 or not math.isfinite(confidence)
        ):
            raise ValueError('PP-OCR 文字行置信度无效。')
        if text := row['text'].strip():
            boxes.append({'box': box, 'text': text, 'confidence': confidence})
    return {'text': '\n'.join(row['text'] for row in boxes), 'boxes': boxes,
            'box_granularity': 'line', 'source': PADDLE_LABEL}
