"""Verify new spatial outputs on existing paired patch/sparse material; no fitting."""
import csv
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from services.residual_features import ResidualFeatureStore
from services.entropy_features import EntropyFeatureStore

OUT = ROOT / 'output/spatial_feature_extension_20261124'
DATA = ROOT / 'data/datasets/validation_gap_candidates_20261124'


def pixels(path):
    with Image.open(path) as im:
        rgba = ImageOps.exif_transpose(im).convert('RGBA')
        return np.array(Image.alpha_composite(Image.new('RGBA', rgba.size, 'white'), rgba).convert('RGB'))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    residual = ResidualFeatureStore(OUT / 'cache')
    entropy = EntropyFeatureStore(OUT / 'cache')
    records = [r for r in json.loads((DATA / 'manifest.json').read_text(encoding='utf-8')) if r['mode'] in ('sparse', 'random_patch')]
    details, rows, feature_rows = [], [], []
    for i, r in enumerate(records):
        path = DATA / r['file']
        changed = np.any(pixels(path) != pixels(DATA / r['clean_file']), axis=2)
        started = time.perf_counter()
        rr, er = residual.extract_spatial(path), entropy.extract_spatial(path)
        elapsed = (time.perf_counter() - started) * 1000
        # A repeated request must reuse both expensive computations.
        with patch('services.residual_features.compute_residual', side_effect=AssertionError('cache miss')), patch('services.entropy_features.compute_scale', side_effect=AssertionError('cache miss')):
            assert residual.extract_spatial(path) == rr
            assert entropy.extract_spatial(path) == er
        details.append({'source': r, 'residual': rr, 'entropy': er, 'request_ms': elapsed})
        features = {'image_id': rr['image_id'], 'mode': r['mode'], 'image': str(path)}
        for kind in ('kb', 'kv'):
            features.update({f'residual.{kind}.spatial.{k}': v for k, v in rr['spatial'][kind]['statistics'].items()})
        for scale, statistics in er['local_statistics'].items():
            features.update({f'entropy.{scale}.spatial.{k}': v for k, v in statistics.items()})
        feature_rows.append(features)
        for method, regions in [('kb', rr['spatial']['kb']['candidates']), ('kv', rr['spatial']['kv']['candidates']), ('entropy_unfiltered', er['candidates'])]:
            hit_rank = None
            coverage = np.zeros(changed.shape, bool)
            for region in regions:
                x, y, xx, yy = region['box_xyxy']
                assert 0 <= x < xx <= changed.shape[1] and 0 <= y < yy <= changed.shape[0]
                coverage[y:yy, x:xx] = True
                if hit_rank is None and changed[y:yy, x:xx].any():
                    hit_rank = region['rank']
            rows.append({'mode': r['mode'], 'method': method, 'path': str(path),
                         'candidate_count': len(regions), 'first_overlap_rank': hit_rank,
                         'any_overlap': hit_rank is not None, 'top5_overlap': hit_rank is not None and hit_rank <= 5,
                         'top10_overlap': hit_rank is not None and hit_rank <= 10,
                         'box_union_area_ratio': float(coverage.mean()),
                         'changed_pixel_coverage_by_boxes': float(coverage[changed].mean())})
        if (i+1) % 10 == 0:
            print(f'{i+1}/{len(records)} complete; cache reuse verified', flush=True)
    with (OUT / 'candidate_coverage.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    with (OUT / 'local_feature_table.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(feature_rows[0]))
        w.writeheader()
        w.writerows(feature_rows)
    summaries = []
    for mode in ('random_patch', 'sparse'):
        for method in ('kb', 'kv', 'entropy_unfiltered'):
            used = [r for r in rows if r['mode'] == mode and r['method'] == method]
            summaries.append({'mode': mode, 'method': method, 'n': len(used),
                'any_overlap_n': sum(r['any_overlap'] for r in used),
                'top5_overlap_n': sum(r['top5_overlap'] for r in used),
                'top10_overlap_n': sum(r['top10_overlap'] for r in used),
                'mean_candidate_count': float(np.mean([r['candidate_count'] for r in used])),
                'mean_box_union_area_ratio': float(np.mean([r['box_union_area_ratio'] for r in used]))})
    (OUT / 'records.json').write_text(json.dumps(details, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    summary = {'images': len(records), 'repeated_requests_reused_computation': True, 'coverage': summaries,
               'limits': 'Overlap of candidate boxes with changed pixels is not an attack verdict or evidence of masking benefit; large boxes can overlap by chance. No normal-image specificity or threshold calibration in this output check.'}
    (OUT / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    render(details)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


def render(details):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    selected = [r for mode in ('random_patch', 'sparse') for r in [d for d in details if d['source']['mode'] == mode][:2]]
    fig, axes = plt.subplots(4, 4, figsize=(12, 12))
    for i, record in enumerate(selected):
        rgb = pixels(DATA / record['source']['file'])
        axes[i, 0].imshow(rgb, interpolation='nearest')
        axes[i, 0].set_title(record['source']['mode'] + ' image', fontsize=9)
        for j, kind in enumerate(('kb', 'kv'), 1):
            report = record['residual']['spatial'][kind]
            response = np.abs(np.load(report['artifacts']['signed_valid_response']))
            ox, oy = report['response_origin_xy']
            aligned = np.full(rgb.shape[:2], np.nan)
            aligned[oy:oy+response.shape[0], ox:ox+response.shape[1]] = np.log1p(response)
            axes[i, j].imshow(aligned, cmap='magma', interpolation='nearest')
            for region in report['candidates'][:10]:
                x, y, xx, yy = region['box_xyxy']
                axes[i, j].add_patch(Rectangle((x-.5, y-.5), xx-x, yy-y, fill=False, edgecolor='cyan', linewidth=.8))
            axes[i, j].set_title(kind.upper() + ' log response + first 10 boxes', fontsize=9)
        axes[i, 3].imshow(rgb, interpolation='nearest')
        for region in record['entropy']['candidates'][:10]:
            x, y, xx, yy = region['box_xyxy']
            axes[i, 3].add_patch(Rectangle((x-.5, y-.5), xx-x, yy-y, fill=False, edgecolor='red', linewidth=1))
        axes[i, 3].set_title('Unfiltered entropy: first 10 boxes', fontsize=9)
        for ax in axes[i]:
            ax.axis('off')
    fig.suptitle('Spatial outputs: first two examples per source; no sample selection by success\nOnly first 10 boxes displayed; JSON retains every candidate. Residual image border is unmeasured.')
    fig.tight_layout(rect=(0, 0, 1, .95))
    fig.savefig(OUT / 'spatial_examples.png', dpi=160)
    plt.close(fig)


if __name__ == '__main__':
    main()
