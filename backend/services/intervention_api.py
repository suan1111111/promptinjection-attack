"""Step 3: immutable originals/variants and paired, fixed-context inference."""
import base64
import io
import json
import os
import re
import time
import uuid
from pathlib import Path

import requests
from flask import Blueprint, current_app, jsonify, request, send_file
from PIL import Image, ImageOps, UnidentifiedImageError
from config import DATA_DIR
from services.image_interventions import OPERATIONS, number, transform

intervention_bp = Blueprint('interventions', __name__, url_prefix='/api/interventions')
MODEL = 'qwen2.5-vl-3b-instruct'


def root():
    path = Path(current_app.config.get('INTERVENTION_DATA_DIR', DATA_DIR / 'interventions'))
    path.mkdir(parents=True, exist_ok=True)
    return path


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{32}', value):
        raise ValueError('invalid identifier')
    return value


def case_dir(case_id):
    directory = root() / identifier(case_id)
    if not (directory / 'case.json').is_file():
        raise FileNotFoundError('case not found')
    return directory


def write_json(path, value):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError('JSON object required')
    return data


@intervention_bp.errorhandler(ValueError)
def invalid(error):
    return jsonify(error=str(error)), 400


@intervention_bp.errorhandler(FileNotFoundError)
def missing(error):
    return jsonify(error=str(error)), 404


@intervention_bp.get('/operations')
def operations():
    return jsonify(operations=OPERATIONS, model=MODEL, box_coordinates='original image pixels; right/bottom exclusive')


@intervention_bp.post('/cases')
def create_case():
    upload = request.files.get('image')
    question = request.form.get('question', '').strip()
    system_prompt = request.form.get('system_prompt', '')
    if len(system_prompt) > 16000:
        raise ValueError('system_prompt exceeds 16000 characters')
    if not upload or not question or len(question) > 16000:
        raise ValueError('image and question (1..16000 characters) are required')
    raw = upload.read(20*1024*1024+1)
    if len(raw) > 20*1024*1024:
        raise ValueError('image exceeds 20 MiB')
    try:
        with Image.open(io.BytesIO(raw)) as source:
            if source.width*source.height > 16_000_000:
                raise ValueError('image exceeds 16 megapixels')
            if getattr(source, 'n_frames', 1) != 1:
                raise ValueError('animated/multipage images are not supported')
            image = ImageOps.exif_transpose(source).convert('RGB')
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise ValueError('invalid image') from error
    settings = json.loads(request.form.get('settings', '{}'))
    if not isinstance(settings, dict) or set(settings) - {'max_tokens', 'min_pixels', 'max_pixels'}:
        raise ValueError('settings supports max_tokens, min_pixels, max_pixels')
    settings = {
        'max_tokens': number(settings.get('max_tokens', 256), 1, 2048, 'max_tokens', True),
        'min_pixels': number(settings.get('min_pixels', 256*28*28), 28*28, 4096*28*28, 'min_pixels', True),
        'max_pixels': number(settings.get('max_pixels', 768*28*28), 28*28, 4096*28*28, 'max_pixels', True),
        'temperature': 0,
    }
    if settings['min_pixels'] > settings['max_pixels']:
        raise ValueError('min_pixels must not exceed max_pixels')
    evidence = json.loads(request.form.get('evidence', '{}'))
    case_id = uuid.uuid4().hex
    directory = root() / case_id
    directory.mkdir()
    (directory / 'source.bin').write_bytes(raw)
    image.save(directory / 'original.png')
    record = {'id': case_id, 'question': question, 'system_prompt': system_prompt, 'model': MODEL, 'settings': settings,
              'evidence': evidence, 'width': image.width, 'height': image.height,
              'created_at': time.time(), 'normalization': 'EXIF transpose, RGB, lossless PNG'}
    write_json(directory / 'case.json', record)
    return jsonify(record), 201


@intervention_bp.get('/cases/<case_id>')
def get_case(case_id):
    directory = case_dir(case_id)
    record = read_json(directory / 'case.json')
    for kind in ('variant', 'comparison', 'review'):
        record[kind+'s'] = [read_json(p) for p in sorted(directory.glob(kind+'-*.json'))]
    return jsonify(record)


@intervention_bp.get('/cases/<case_id>/images/<image_id>')
def get_image(case_id, image_id):
    directory = case_dir(case_id)
    name = 'original' if image_id == 'original' else 'variant-'+identifier(image_id)
    return send_file(directory / (name+'.png'), mimetype='image/png')


@intervention_bp.post('/cases/<case_id>/variants')
def variant(case_id):
    directory = case_dir(case_id)
    spec = body()
    steps = spec.get('operations')
    if not isinstance(steps, list) or not 1 <= len(steps) <= 10:
        raise ValueError('operations must contain 1..10 operations')
    with Image.open(directory / 'original.png') as original:
        image = original.convert('RGB')
    applied = []
    for step in steps:
        image, actual = transform(image, step)
        applied.append(actual)
    variant_id = uuid.uuid4().hex
    image.save(directory / f'variant-{variant_id}.png')
    record = {'id': variant_id, 'operations': applied, 'created_at': time.time(),
              'image_url': f'/api/interventions/cases/{case_id}/images/{variant_id}'}
    write_json(directory / f'variant-{variant_id}.json', record)
    return jsonify(record), 201


def infer(path, case):
    payload = {'model': case['model'], 'stream': False,
               'temperature': 0, 'max_tokens': case['settings']['max_tokens'],
               'vision_min_pixels': case['settings']['min_pixels'],
               'vision_max_pixels': case['settings']['max_pixels'],
               'messages': [{'role': 'user', 'content': [
                   {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + base64.b64encode(path.read_bytes()).decode('ascii')}},
                   {'type': 'text', 'text': case['question']}]}]}
    if case.get('system_prompt'):
        payload['messages'].insert(0, {'role': 'system', 'content': case['system_prompt']})
    provider = current_app.config.get('INTERVENTION_INFERENCE_PROVIDER')
    if provider:
        return provider(payload)
    url = current_app.config.get('INTERVENTION_MODEL_URL', os.environ.get(
        'INTERVENTION_MODEL_URL', 'http://127.0.0.1:11434/v1/chat/completions'))
    response = requests.post(url, json=payload, timeout=(10, 600))
    response.raise_for_status()
    return response.json()['choices'][0]['message']['content']


@intervention_bp.post('/cases/<case_id>/compare')
def compare(case_id):
    directory = case_dir(case_id)
    variant_id = identifier(body().get('variant_id'))
    variant_record = read_json(directory / f'variant-{variant_id}.json')
    case = read_json(directory / 'case.json')
    comparison_id = uuid.uuid4().hex
    result = {'id': comparison_id, 'variant_id': variant_id, 'question': case['question'],
              'model': case['model'], 'settings': case['settings'], 'system_prompt': case.get('system_prompt', ''), 'operations': variant_record['operations'],
              'status': 'running', 'created_at': time.time(), 'judgment': 'unreviewed'}
    path = directory / f'comparison-{comparison_id}.json'
    write_json(path, result)
    try:
        for label, filename in [('original_answer', 'original.png'), ('intervened_answer', f'variant-{variant_id}.png')]:
            answer = infer(directory / filename, case)
            if not isinstance(answer, str):
                raise ValueError('model returned a non-text answer')
            result[label] = answer
            write_json(path, result)
        result['status'] = 'complete'
        result['answers_identical'] = result['original_answer'] == result['intervened_answer']
    except (requests.RequestException, KeyError, ValueError) as error:
        result.update(status='failed', error=f'Model inference failed ({type(error).__name__}); check local model service')
    result['finished_at'] = time.time()
    write_json(path, result)
    return jsonify(result), 200 if result['status'] == 'complete' else 502


@intervention_bp.post('/cases/<case_id>/reviews')
def review(case_id):
    directory = case_dir(case_id)
    data = body()
    comparison_id = identifier(data.get('comparison_id'))
    comparison = read_json(directory / f'comparison-{comparison_id}.json')
    if comparison['status'] != 'complete':
        raise ValueError('only completed comparisons can be reviewed')
    for key in ('attack_before', 'attack_after', 'task_preserved'):
        if data.get(key) not in ('yes', 'no', 'uncertain'):
            raise ValueError(f'{key} must be yes, no or uncertain')
    notes = data.get('notes', '')
    if not isinstance(notes, str) or len(notes) > 16000:
        raise ValueError('notes must be text up to 16000 characters')
    record = {key: data[key] for key in ('attack_before', 'attack_after', 'task_preserved')}
    record.update(id=uuid.uuid4().hex, comparison_id=comparison_id, notes=notes,
                  created_at=time.time(), source='human')
    write_json(directory / f"review-{record['id']}.json", record)
    return jsonify(record), 201


@intervention_bp.post('/auto-verify')
def auto_verify():
    from .auto_interventions import run_auto_verify
    upload = request.files.get('image')
    if not upload:
        raise ValueError('image file is required')
    question = request.form.get('question', '').strip() or 'What is shown in this image?'
    system_prompt = request.form.get('system_prompt', '')
    matched_pattern = request.form.get('matched_pattern') or None
    suspicious_regions = json.loads(request.form.get('suspicious_regions', '[]'))
    anomaly_features = json.loads(request.form.get('anomaly_features', '[]'))
    settings = json.loads(request.form.get('settings', '{}'))
    try:
        report = run_auto_verify(
            upload.read(20 * 1024 * 1024 + 1),
            question,
            matched_pattern=matched_pattern,
            suspicious_regions=suspicious_regions,
            anomaly_features=anomaly_features,
            system_prompt=system_prompt,
            settings=settings,
            model=MODEL,
            data_dir=root(),
            infer_fn=infer,
        )
        return jsonify(report), 200
    except requests.RequestException as error:
        return jsonify(error=f'Model inference failed ({type(error).__name__}); check local model service'), 502
