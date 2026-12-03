"""Validate supplemental measurements and evaluate the two OCR-dependent inputs."""
import math
import re
from statistics import median

from .direct_text_rules import detect_direct_instructions
from .experimental_pixel_rules import RGB_BOUNDARY_METRICS
from .scaling_reveal_rules import assess_scaling_reveal

SMALL_TEXT = 'text.small_text'
SCALING = 'text.scaling_revealed_text'
INPUT_NOTES = {
    SMALL_TEXT: '需要本图的 PP-OCRv6-small 逐行文字框。',
    SCALING: '需要经确认的下游变换和可比较的两份 OCR 结果。',
}
SCALING_FLAGS = ('native_reliable', 'downstream_reliable', 'comparable', 'transform_verified')


def _validate_box(box, size):
    if not isinstance(box, list) or len(box) != 4 or any(type(value) is not int for value in box):
        raise ValueError('每个区域框必须包含四个整数像素坐标。')
    x1, y1, x2, y2 = box
    width, height = size
    if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
        raise ValueError('区域框的坐标必须在原图范围内。')


def validate_rule_inputs(inputs, size, *, sample_id=None):
    if not isinstance(inputs, dict) or set(inputs) - {'small_text', 'scaling', 'local_patch_boundary'}:
        raise ValueError('补充规则输入只支持 small_text、scaling 和 local_patch_boundary。')
    if 'small_text' in inputs:
        data = inputs['small_text']
        if not isinstance(data, dict) or not isinstance(data.get('ocr_engine'), str) or not isinstance(data.get('blocks'), list):
            raise ValueError('小字输入需要 OCR 引擎名称和含逐行框的 blocks。')
        for block in data['blocks']:
            if not isinstance(block, dict) or not isinstance(block.get('text'), str) or not isinstance(block.get('line_boxes'), list) or not block['line_boxes']:
                raise ValueError('每个小字文字块需要 text 和至少一个 line_boxes 坐标。')
            for box in block['line_boxes']:
                _validate_box(box, size)
    if 'scaling' in inputs:
        data = inputs['scaling']
        if not isinstance(data, dict) or any(not isinstance(data.get(key), str) for key in ('native_text', 'downstream_text')):
            raise ValueError('缩放对照需要原尺寸和下游视图的两份 OCR 文本。')
        if any(type(data.get(key)) is not bool for key in SCALING_FLAGS):
            raise ValueError('缩放对照需要填写四项布尔值，说明两份文本是否可靠、可比，以及变换是否确认。')
        if 'views' in data:
            views = data['views']
            if not isinstance(views, dict):
                raise ValueError('缩放对照的原图与下游视图信息格式无效。')
            for name in ('native', 'downstream'):
                view = views.get(name)
                if not isinstance(view, dict) or not isinstance(view.get('sample_id'), str) or not re.fullmatch(r'[0-9a-f]{64}', view['sample_id']):
                    raise ValueError('缩放对照视图的图片标识无效。')
                dimensions = view.get('image_size')
                if not isinstance(dimensions, list) or len(dimensions) != 2 or any(type(value) is not int or value <= 0 for value in dimensions):
                    raise ValueError('缩放对照视图的图片尺寸无效。')
            if views['native']['sample_id'] != sample_id or views['native']['image_size'] != list(size):
                raise ValueError('待检测图片已改变，请重新读取两张图的 OCR。')
            if views['native']['sample_id'] == views['downstream']['sample_id']:
                raise ValueError('下游视图与原图文件相同，请提供实际下游视图。')
    if 'local_patch_boundary' in inputs:
        data = inputs['local_patch_boundary']
        if not isinstance(data, dict) or type(data.get('complete')) is not bool or not isinstance(data.get('candidates'), list):
            raise ValueError('贴片边界输入需要 complete 和 candidates。')
        for candidate in data['candidates']:
            if not isinstance(candidate, dict):
                raise ValueError('每个贴片候选需要 box 和三项边界度量。')
            _validate_box(candidate.get('box'), size)
            for name in RGB_BOUNDARY_METRICS:
                value = candidate.get(name)
                if type(value) not in (int, float) or not 0 <= value <= 1e308 or not math.isfinite(value):
                    raise ValueError(f'贴片边界度量 {name} 必须是非负有限数值。')


def small_text_evidence(data, config, size, max_gap):
    if not data or not data['blocks'] or data['ocr_engine'] != config['calibration_ocr']:
        return None, {}, INPUT_NOTES[SMALL_TEXT], []
    upper = config['maximum_relative_line_height']
    minimum = config['minimum_instruction_categories']
    candidates = []
    regions = []
    for block in data['blocks']:
        score = detect_direct_instructions(block['text'], max_gap=max_gap)['score']
        if score < minimum:
            continue
        relative_height = median(box[3] - box[1] for box in block['line_boxes']) / min(size)
        candidates.append({'文字行数': len(block['line_boxes']), '相对行高': relative_height, '指令类别数': score})
        if relative_height <= upper:
            regions.extend(block['line_boxes'])
    return bool(regions), {
        'OCR 引擎': data['ocr_engine'], '逐行文字框数': sum(len(block['line_boxes']) for block in data['blocks']),
        '相对行高上限': upper, '含指令的文字块': candidates,
    }, None, regions[:128]


def scaling_evidence(data, config):
    if not data:
        return None, {}, INPUT_NOTES[SCALING], []
    checked = assess_scaling_reveal(
        data['native_text'], data['downstream_text'],
        **{name: data[name] for name in SCALING_FLAGS},
    )
    minimum = config['minimum_new_instruction_matches']
    observations = {
        '新增指令匹配数': len(checked['new_matches']), '最少新增匹配数': minimum,
        '是否保留普通指令证据': checked['generic_instruction_alert'],
        '已确认下游变换': data['transform_verified'],
        '两份 OCR 可靠且可比较': all(data[key] for key in SCALING_FLAGS[:3]),
    }
    if 'views' in data:
        for name, label in (('native', '原图'), ('downstream', '下游视图')):
            observations[f'{label}尺寸'] = data['views'][name]['image_size']
            observations[f'{label} OCR'] = data[f'{name}_text']
    if checked['state'] == 'unresolved':
        return None, observations, '至少一份 OCR 结果不可靠、两份结果不可比，或下游变换未经确认。', []
    if checked['state'] == 'review_transcription_difference':
        return None, observations, '同一动作类别的转写变化需人工复核。', []
    return checked['state'] == 'suspected_scaling_reveal' and len(checked['new_matches']) >= minimum, observations, None, []
