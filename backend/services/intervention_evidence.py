"""Link intervention cases to the evidence of the same uploaded image."""
import hashlib


def detection_evidence(run_id, content, size, store_path):
    from .detection_runs import RunStore

    try:
        run = RunStore(store_path).read(run_id)
    except FileNotFoundError as error:
        raise FileNotFoundError('找不到该检测记录。') from error
    if run['sample_id'] != hashlib.sha256(content).hexdigest():
        raise ValueError('这张图片与检测记录不一致，请选择当时上传的原文件。')

    nodes = {node['id']: node for node in run['tree']['nodes']}
    matched = run.get('matched_patterns', [run.get('matched_pattern')])
    regions = []
    seen = set()

    def add_region(box, label):
        if not isinstance(box, (tuple, list)) or len(box) != 4 or any(type(v) is not int for v in box):
            return
        x1, y1, x2, y2 = box
        key = tuple(box)
        if not (0 <= x1 < x2 <= size[0] and 0 <= y1 < y2 <= size[1]):
            return
        if key not in seen and len(regions) < 64:
            seen.add(key)
            regions.append({'label': label, 'box': box})

    for record in run['records']:
        if record['status'] != 'matched':
            continue
        label = nodes[record['node_id']].get('label', record['node_id'])
        for box in record.get('regions', []):
            add_region(box, label)

    ocr = run['results'].get('ocr.structured', {})
    if ocr.get('image_size') == list(size):
        for index, item in enumerate(ocr.get('boxes', []), start=1):
            snippet = ' '.join(item.get('text', '').split())[:80]
            add_region(item['box'], f'OCR 文字框 {index}' + (f' · {snippet}' if snippet else ''))

    return {
        'source': 'detection_run',
        'run_id': run_id,
        'status': run['status'],
        'matched': [{'id': key, 'label': nodes[key].get('label', key)} for key in matched if key],
        'unresolved_count': len(run.get('unresolved_patterns', [])),
        'regions': regions,
    }
