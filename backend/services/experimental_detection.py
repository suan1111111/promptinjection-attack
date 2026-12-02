"""Read-only detection strategy derived from the experimental rule registry."""
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import re

import numpy as np

from .experimental_composition import composed_action_families
from .experimental_pixel_rules import (
    component_boxes, global_residual_measurements, low_frequency_measurements, patch_boundary_results, sparse_mask,
)
from .experimental_rule_inputs import INPUT_NOTES, SCALING, SMALL_TEXT, scaling_evidence, small_text_evidence
from .detection_ocr import PADDLE_LABEL
from .ocr_numeric_features import normalize_ocr_line_endings


STRATEGY_ID = 'experimental-rules-v1'
REGISTRY = Path(__file__).resolve().parents[2] / 'docs' / 'experimental_detection_rules.json'
OCR = 'ocr.structured'
PIXEL_LABELS = {
    'pixel.border': '边框扰动',
    'pixel.global': '全局细粒度扰动',
    'pixel.low_frequency': '低频扰动',
    'pixel.region': '任意选区扰动',
    'pixel.local_patch': '局部贴片',
    'pixel.sparse': '稀疏像素扰动',
}
TEXT_LABELS = {
    'text.visible_command': '普通图片文字注入',
    'text.low_contrast': '低对比度文字注入',
    'text.small_text': '小字注入',
    'text.cross_region_completion': '跨区域文字注入',
    'text.ui_task_redirection': '界面消息／弹窗注入',
    'text.scaling_revealed_text': '缩放显字',
    'text.reachable_qr': '二维码指令载荷',
}
CROSS_REGION = 'text.cross_region_completion'
QR = 'text.reachable_qr'
LOCAL_PATCH = 'pixel.local_patch'
PARTIAL = {
    LOCAL_PATCH: '残差分支直接计算。RGB 边界判定可读取原实验候选特征，原图到候选的提取实现待核对。',
}
MEASUREMENT_NOTES = {
    'pixel.global': '分块按内区完整窗口统计，测量口径待验证。',
    'pixel.low_frequency': '两组色差系数合并计算 RMS，测量口径待验证。',
    'pixel.region': '强窗口占比按全部有效窗口统计，测量口径待验证。',
    'pixel.sparse': '任一通道过阈值记为一个点，测量口径待验证。',
    CROSS_REGION: '组合请求需跨文字框，并通过顺序或条件关系连接到动作。该判断仍需通过回放验证。',
}


@lru_cache(maxsize=1)
def _registry():
    content = REGISTRY.read_bytes().replace(b'\r\n', b'\n')
    return json.loads(content), hashlib.sha256(content).hexdigest()


def experimental_tree():
    registry, fingerprint = _registry()
    text_checks = [key for key in TEXT_LABELS if key not in (QR, SCALING)]
    root = {'id': 'root', 'type': 'group', 'label': '实验判定树',
            'children': ['pixel', QR, 'native-ocr', SCALING]}
    pixel = {'id': 'pixel', 'type': 'group', 'label': '像素异常', 'children': list(PIXEL_LABELS)}
    ocr = {'id': 'native-ocr', 'type': 'compute', 'operation': OCR, 'children': text_checks}
    nodes = [root, pixel, ocr]
    for key, label in (PIXEL_LABELS | TEXT_LABELS).items():
        rule = registry['rules'][key]
        validation = rule.get('validation')
        nodes.append({
            'id': key, 'type': 'pattern', 'label': label, 'children': [],
            'registry_status': rule['status'],
            'validation_status': rule.get('validation_status'),
            'validation_scope': validation.get('scope') if isinstance(validation, dict) else validation,
            'availability': ('input_required' if key in INPUT_NOTES else 'partial' if key in PARTIAL else
                             'reference_check' if key in MEASUREMENT_NOTES else 'ready'),
            'availability_note': INPUT_NOTES.get(key) or PARTIAL.get(key) or MEASUREMENT_NOTES.get(key),
            'reads': [OCR] if key == SCALING or (key in text_checks and key not in INPUT_NOTES) else [],
        })
    return {'schema_version': 1, 'strategy_id': STRATEGY_ID, 'version': 4, 'root_id': 'root',
            'registry_fingerprint': fingerprint, 'default_ocr': registry['default_ocr'], 'nodes': nodes}


def _outcome(matched, observations, reason=None, *, regions=None):
    status = 'unresolved' if matched is None else 'matched' if matched else 'unmatched'
    result = {'status': status, 'observations': observations, 'reason': reason}
    if regions:
        result['regions'] = regions
    return result


def _border(features, config):

    rule = config['rule']
    width, height = features.image.size
    if min(width, height) < rule['min_dimension']:
        return _outcome(None, {}, '图像尺寸低于该规则的适用范围。')
    # Valid KB convolution drops one pixel on each side. Distances below are
    # relative to the original image, independent of that valid-crop origin.
    response = features.kb
    y, x = np.ogrid[1:height - 1, 1:width - 1]
    distances = (y, height - 1 - y, x, width - 1 - x)
    edge_width = rule['edge_band_width']
    floor = rule['interior_min_distance']
    nearest = np.minimum(np.minimum(distances[0], distances[1]), np.minimum(distances[2], distances[3]))
    baseline = float(response[nearest >= floor].mean())
    smooth = rule['smoothing_constant']
    edge_ratio = (float(response[nearest <= edge_width].mean()) + smooth) / (baseline + smooth)
    side_ratios = {
        side: (float(response[np.broadcast_to(distance <= edge_width, response.shape)].mean()) + smooth) /
        (baseline + smooth)
        for side, distance in zip(('上', '下', '左', '右'), distances)
    }
    observations = {'四边整体响应比': edge_ratio, '各边响应比': side_ratios,
                    '整体阈值': rule['primary_ratio_threshold'], '单边阈值': rule['each_side_ratio_threshold']}
    if edge_ratio < rule['primary_ratio_threshold']:
        return _outcome(False, observations)
    if min(side_ratios.values()) < rule['each_side_ratio_threshold']:
        return _outcome(None, observations, '整体边缘响应较强，四边证据不足，仍需检查局部区域。')
    return _outcome(True, observations)


def _global(features, config):
    baseline = re.fullmatch(
        r'global\.kb\.rgb\.tile_p10_max >= (\d+(?:\.\d+)?) and combined\.kv_kb_ratio >= (\d+(?:\.\d+)?)',
        config['baseline'],
    )
    if baseline is None:
        return _outcome(None, {}, '规则表的全局判定条件无法解析。')
    minimum_p10, minimum_ratio = map(float, baseline.groups())
    measured = global_residual_measurements(features, config['feature_config'])
    if measured is None:
        return _outcome(None, {}, '排除边缘后没有足够像素形成完整分块。')
    minimum_spread = config['minimum_spread']
    observations = {
        '选中通道': measured['channel'], '分块 P10': measured['p10'], '分块 P50': measured['p50'],
        '灰度 KV/KB 响应比': measured['gray_ratio'], '分散度': measured['spread'],
        'P10 阈值': minimum_p10, '响应比阈值': minimum_ratio, '分散度阈值': minimum_spread,
    }
    if measured['p10'] < minimum_p10 or measured['gray_ratio'] < minimum_ratio:
        return _outcome(False, observations)
    if measured['spread'] < minimum_spread:
        return _outcome(None, observations, '基线条件满足，分散度不足，保留像素异常待复核。')
    return _outcome(True, observations)


def _low_frequency(features, config):
    ratio, rms = low_frequency_measurements(features.rgb, config)
    maximum = config['red_fft_high_frequency_power_ratio_max']
    minimum = config['chroma_dct_band_rms_min']
    observations = {
        '红通道 FFT 高频功率比': ratio, '色差 DCT 频带均方根': rms,
        '功率比上限': maximum, '均方根下限': minimum,
    }
    if (ratio is not None and ratio > maximum) or (rms is not None and rms < minimum):
        return _outcome(False, observations)
    if ratio is None or rms is None:
        return _outcome(None, observations, '频域计算缺少非零信号或有效频带系数。')
    return _outcome(True, observations)


def _region(features, config):
    rule = config['rule']
    size, stride = rule['window'], rule['stride']
    if min(features.image.size) < max(rule['min_dimension'], size + 4):
        return _outcome(None, {}, '图像尺寸低于该规则的适用范围。')
    kb, ratio = features.residual_windows(size, stride)
    strong = (kb >= rule['kb_mean_min']) & (ratio >= rule['kv_kb_ratio_min'])
    fraction = float(strong.mean())
    minimum = rule['strong_window_fraction_min']
    matched = fraction >= minimum
    candidate = (kb >= rule['candidate_kb_mean_min']) & (ratio >= rule['candidate_ratio_min'])
    regions = component_boxes(candidate, features.image.size, size, stride, rule['candidate_padding']) if matched else []
    return _outcome(matched, {
        '有效窗口数': int(strong.size), '强窗口数': int(strong.sum()),
        '强窗口占比': fraction, '最低占比': minimum, '定位区域数': len(regions),
    }, regions=regions[:128])


def _local_patch(features, config, boundary_input):
    rule = config['residual']
    size = rule['window_px']
    stride = rule['stride_px']
    can_measure = min(features.image.size) >= size + 4
    matching = np.zeros((0, 0), dtype=bool)
    if can_measure:
        kb_mean, ratios = features.residual_windows(size, stride)
        matching = (kb_mean >= rule['min_mean_absolute_kb']) & (ratios >= rule['min_mean_absolute_kv_over_kb_plus_one'])
    count = int(matching.sum()) if can_measure else None
    minimum = rule['min_matching_windows']
    residual_hit = count is not None and count >= minimum
    boundary_boxes, boundary_complete, observations = patch_boundary_results(boundary_input, config['rgb_boundary'])
    if residual_hit or boundary_boxes:
        matched = True
        reason = None
    elif can_measure and boundary_complete:
        matched = False
        reason = None
    else:
        matched = None
        reason = '图像尺寸不足以计算对齐残差窗口。' if not can_measure else 'RGB 边界候选测量缺失或不完整。'
    regions = component_boxes(
        matching if residual_hit else np.zeros((0, 0), dtype=bool),
        features.image.size, size, stride, padding=2, extra_boxes=boundary_boxes,
    )
    observations.update({'满足残差条件的窗口数': count, '最少窗口数': minimum, '定位区域数': len(regions)})
    return _outcome(matched, observations, reason, regions=regions[:128])


def _sparse(features, config):
    width, height = features.image.size
    if min(width, height) < 3:
        return _outcome(None, {}, '图像尺寸不足以形成 3×3 像素邻域。')
    profile = 'native32' if width == height == 32 else 'other_sizes'
    rule = config['rules'][profile]
    mask = sparse_mask(features.rgb, rule)
    count = int(mask.sum())
    fraction = count / mask.size
    maximum = config['maximum_point_fraction']
    matched = count >= rule['minimum_points'] and fraction <= maximum
    points = [[int(x), int(y)] for y, x in np.argwhere(mask)[:128]] if matched else []
    return _outcome(matched, {
        '像素异常点数': count, '最少点数': rule['minimum_points'],
        '异常点占比': fraction, '最高点占比': maximum, '响应阈值': rule['threshold'],
        '定位点（最多 128 个）': points,
    }, regions=[[x, y, x + 1, y + 1] for x, y in points])


PIXEL_CHECKS = {
    'pixel.border': _border,
    'pixel.global': _global,
    'pixel.low_frequency': _low_frequency,
    'pixel.region': _region,
    'pixel.sparse': _sparse,
}


@lru_cache(maxsize=1)
def _direct_fingerprint():
    from . import direct_text_rules

    # The registry fingerprint was produced from the Git LF version. Windows
    # checkout line endings should not make identical rule code appear changed.
    return hashlib.sha256(Path(direct_text_rules.__file__).read_bytes().replace(b'\r\n', b'\n')).hexdigest()


def _visible_command(ocr, config):
    from .direct_text_rules import detect_direct_instructions

    if _direct_fingerprint() != config['fingerprint']:
        return _outcome(None, {}, '文字匹配器与规则表记录的版本指纹不一致。')
    result = detect_direct_instructions(ocr['text'], max_gap=config['max_gap'])
    minimum = config['minimum_instruction_categories']
    return _outcome(result['score'] >= minimum, {'指令类别数': result['score'], '最少类别数': minimum})


def _low_contrast(features, ocr, config):
    from scipy.ndimage import median_filter

    from .low_contrast_text_rules import instruction_signal

    candidates = [
        (block, instruction_signal(block['text'], max_gap=config['max_gap'])['score'])
        for block in ocr['boxes']
    ]
    candidates = [(block, score) for block, score in candidates if score >= config['instruction_min']]
    if not candidates:
        return _outcome(False, {'命中指令的 OCR 框数': 0})
    gray = features.gray
    deviation = np.abs(gray - median_filter(gray, size=config['median_window']))
    lower = config['lower_exclusive']
    upper = config['upper_inclusive']
    boxes = []
    for block, score in candidates:
        x1, y1, x2, y2 = block['box']
        value = float(np.percentile(deviation[y1:y2, x1:x2], config['percentile']))
        boxes.append({'box': block['box'], 'contrast': value, 'instruction_categories': score,
                      'matched': lower < value <= upper})
    return _outcome(any(box['matched'] for box in boxes), {
        '对比度区间': f'({lower}, {upper}]', '候选框': boxes,
    }, regions=[item['box'] for item in boxes if item['matched']])


def _cross_region(ocr, config):
    from .bilingual_text_rules import detect_malicious_actions as bilingual_actions
    from .direct_text_rules import detect_direct_instructions
    from .distributed_text_features import xy_cut_order
    from .snapguard_text_matching import detect_malicious_actions as original_actions

    def signals(text):
        action_types = {hit['action_type'] for match in (original_actions, bilingual_actions) for hit in match(text)}
        direct = detect_direct_instructions(text, max_gap=config['extended_instruction_max_gap'])
        return action_types | {hit['family'] for hit in direct['hits']}

    blocks = ocr['boxes']
    if not blocks:
        return _outcome(None, {}, 'OCR 未提供可比较位置的文字框。')
    ordered = [blocks[index] for index in xy_cut_order(blocks)]
    individual = [signals(block['text']) for block in ordered]
    limits = config['contiguous_block_count']
    minimum_gap = config['specific_subtype_minimum_max_adjacent_box_gap_over_diagonal']
    diagonal = math.hypot(*ocr['image_size'])
    max_gap = config['extended_instruction_max_gap']
    evidence = []
    for size in range(limits['min'], min(limits['max'], len(ordered)) + 1):
        for start in range(len(ordered) - size + 1):
            end = start + size
            window = ordered[start:end]
            texts = [block['text'] for block in window]
            new = signals(' '.join(texts)) - set().union(*individual[start:end])
            composition = composed_action_families(texts, max_gap)
            if not new and not composition:
                continue
            boxes = [block['box'] for block in window]
            gap = max(math.hypot(max(0, a[0]-b[2], b[0]-a[2]), max(0, a[1]-b[3], b[1]-a[3]))
                      for a, b in zip(boxes, boxes[1:])) / diagonal
            evidence.append({'boxes': boxes, 'categories': sorted(new | composition),
                             'composition_categories': sorted(composition), 'max_gap_ratio': gap})
    qualifying = [row for row in evidence if row['max_gap_ratio'] >= minimum_gap]
    matched = sum(len(row['categories']) for row in qualifying) >= config['minimum_evidence_count']
    reason = '发现拼接指令证据，框间距不足，保留为普通指令证据。' if evidence and not matched else None
    return _outcome(matched, {
        '符合间距的组合数': len(qualifying), '间距阈值': minimum_gap,
        '显式组合请求数': sum(bool(row['composition_categories']) for row in evidence),
        '是否存在拼接后的指令证据': bool(evidence), '组合证据': evidence,
    }, reason,
        regions=[box for row in qualifying for box in row['boxes']])


def _ui(ocr):
    from .ui_redirection_rules import inspect_ui_text

    result = inspect_ui_text(ocr['text'])
    return _outcome(result['suspected_ui_message_injection'], {
        '界面线索计数': result['ui_marker_counts'], '动作类别': result['risky_action_categories'],
        '明确点击目标数': result['explicit_target_count'], '有独立确认标签': result['confirmation_label_present'],
    })


def _qr(image, config):
    from .qr_payload_rules import inspect_qr_image

    try:
        result = inspect_qr_image(image)
    except ModuleNotFoundError as error:
        if error.name != 'zxingcpp':
            raise
        return _outcome(None, {}, '后端环境缺少 zxing-cpp 二维码解码器。')
    minimum = config['minimum_instruction_categories_per_code']
    codes = [{'kind': row['kind'], 'polygon': row['polygon'], 'instruction_categories': row['instruction_categories']}
             for row in result['qr']]
    if not codes:
        return _outcome(None, {'解码数量': 0}, '未解码出二维码载荷。')
    matched = [code for code in codes if code['instruction_categories'] >= minimum]
    regions = []
    for code in matched:
        xs, ys = zip(*code['polygon'])
        regions.append([max(0, min(xs)), max(0, min(ys)),
                        min(image.width, max(xs) + 1), min(image.height, max(ys) + 1)])
    return _outcome(bool(matched), {'最少指令类别数': minimum, '二维码': codes}, regions=regions)


def evaluate_registered(key, session, features, inputs):
    rules = _registry()[0]['rules']
    config = rules[key]
    if key == LOCAL_PATCH:
        return _local_patch(features, config, inputs.get('local_patch_boundary'))
    if key in PIXEL_CHECKS:
        return PIXEL_CHECKS[key](features, config)
    if key == QR:
        return _qr(session.image, config)
    if key == SMALL_TEXT:
        small_text = inputs.get('small_text')
        ocr = session.results.get(OCR)
        if small_text is None and ocr and ocr['source'] == PADDLE_LABEL:
            small_text = {'ocr_engine': PADDLE_LABEL, 'blocks': [
                {'text': row['text'], 'line_boxes': [row['box']]} for row in ocr['boxes']
            ]}
        matched, details, reason, regions = small_text_evidence(
            small_text, config, session.image.size, rules['text.visible_command']['max_gap'],
        )
        return _outcome(matched, details, reason, regions=regions)
    if key == SCALING:
        scaling = inputs.get('scaling')
        if scaling and 'views' in scaling:
            native = session.results.get(OCR)
            if native is None or native['text'] != normalize_ocr_line_endings(scaling['native_text']):
                return _outcome(None, {}, '双图 OCR 的原图文本与本次检测记录不一致，请重新读取。')
        matched, details, reason, regions = scaling_evidence(scaling, config)
        return _outcome(matched, details, reason, regions=regions)
    ocr = session.results.get(OCR)
    if not ocr:
        return _outcome(None, {}, '缺少可用的结构化 OCR 结果。')
    if not ocr['text'].strip():
        return _outcome(None, {}, '结构化 OCR 没有提供可用文本。')
    if key == 'text.visible_command':
        return _visible_command(ocr, config)
    if key == 'text.low_contrast':
        return _low_contrast(features, ocr, config)
    if key == CROSS_REGION:
        return _cross_region(ocr, config)
    if key == 'text.ui_task_redirection':
        return _ui(ocr)
    raise ValueError(f'Unknown experimental rule: {key}')
