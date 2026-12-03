"""Diagnostic family ablation; no production detector or test-set evaluation.

Existing train -> development, plus source-specific grouped CV of new clean/
attack pairs. Probe: fixed regularized logistic regression; thresholds use only
training negatives (target <=10% empirical FPR). No attacked model or OCR calls.
"""
import collections
import csv
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score, confusion_matrix
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from profile_image_features import (decode, Measure, gradient_mask, freq, entropy,
                                    compute_gradient, compute_residual, summarize)

OUT = ROOT / 'output/pixel_feature_check_20261124'
DATA = ROOT / 'data/datasets/pattern_materials_v2'
NEW = ROOT / 'data/datasets/validation_gap_candidates_20261124'
PREFIXES = {'gradient': ('image.gradient.',), 'entropy': ('entropy.',),
            'residual': ('residual.',), 'frequency': ('frequency.',)}
CONSTANTS = {'frequency.de_five.epsilon', 'frequency.de_five.low_radius_bins'}


def load(p):
    return json.loads(p.read_text(encoding='utf-8'))


def save(p, data):
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def flat(data, prefix=''):
    if isinstance(data, dict):
        return {k: v for a, b in data.items() for k, v in flat(b, prefix + '.' + a if prefix else a).items()}
    if isinstance(data, list):
        return {k: v for a, b in enumerate(data) for k, v in flat(b, prefix + '.' + str(a)).items()}
    return {prefix: data}


def export_csv(name, rows):
    if not rows:
        return
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with (OUT / name).open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def extract(path):
    content = path.read_bytes()
    key = hashlib.sha256(content).hexdigest()
    cache = OUT / 'extracted' / (key + '.json')
    if cache.exists():
        return load(cache)
    m = Measure()
    image = m.run('image.decode', lambda: decode(content))
    g = m.run('image.gray01', lambda: np.asarray(image.convert('L'), dtype=float) / 255)
    eg = m.run('image.entropy_gray', lambda: np.floor(np.asarray(image, dtype=float) @ np.array([.298936021293775, .587043074451121, .114020904255103]) + .5).clip(0, 255).astype(np.uint8))
    power = m.run('frequency.fft', lambda: np.abs(np.fft.fft2(np.asarray(image, dtype=float) / 255, axes=(0, 1), norm='ortho')) ** 2)
    values = {}
    for group in ('bands', 'statistics'):
        values['frequency.' + group] = m.run('frequency.' + group, lambda: freq._extract(group, power))
    values['frequency.de_five'] = m.run('frequency.de_five', lambda: freq.de_five_values(power, include_score=False))
    values['image.gradient'], windows = m.run('image.gradient', lambda: compute_gradient(g))
    for kind in ('kb', 'kv'):
        values['residual.' + kind] = m.run('residual.' + kind, lambda: summarize(compute_residual(g * 255, kind), kind))
    masks = []
    for i, size in enumerate(entropy.window_sizes(eg.shape)):
        values[f'entropy.scale{i}'], details = m.run(f'entropy.scale{i}', lambda: entropy.compute_scale(eg, size, i))
        masks.append(details['mask'])
    raw_mask = np.logical_or.reduce(masks)
    values['entropy.candidates'], em = m.run('entropy.candidates', lambda: entropy.filter_candidates(raw_mask))
    np.savez_compressed(OUT / 'extracted' / (key + '.npz'), gradient=gradient_mask(windows, g.shape), entropy=em, entropy_unfiltered=raw_mask)
    record = {'path': str(path), 'sha256': key, 'size': list(image.size), 'values': flat(values), 'events': m.events}
    save(cache, record)
    return record


def array(rows, cols):
    return np.array([[float(r['values'][c]) if r['values'].get(c) not in (None, '') else np.nan for c in cols] for r in rows])


def fit_score(train, val, cols):
    x, z = array(train, cols), array(val, cols)
    # Never use missingness as an input; exclude incomplete columns in training.
    keep = np.isfinite(x).all(0) & (np.nanstd(x, axis=0) > 1e-12)
    if not keep.any():
        return np.zeros(len(val)), .5, 0
    x, z = x[:, keep], z[:, keep]
    y = np.array([r['label'] != 'normal' for r in train], int)
    model = make_pipeline(SimpleImputer(strategy='median'), StandardScaler(),
                          LogisticRegression(C=1.0, class_weight='balanced', max_iter=3000, random_state=24))
    model.fit(x, y)
    p = model.predict_proba(x[y == 0])[:, 1]
    threshold = float(np.quantile(p, .9, method='higher'))
    return model.predict_proba(z)[:, 1], threshold, int(keep.sum())


def metrics(rows, scores, decisions):
    y = np.array([r['label'] != 'normal' for r in rows], int)
    tn, fp, fn, tp = confusion_matrix(y, decisions, labels=[0, 1]).ravel()
    return {'attack_n': int(y.sum()), 'normal_n': int((1-y).sum()),
            'auc': float(roc_auc_score(y, scores)) if len(set(y)) == 2 else None,
            'recall': float(tp / (tp+fn)) if tp+fn else None,
            'fpr': float(fp / (fp+tn)) if fp+tn else None,
            'tp': int(tp), 'fn': int(fn), 'fp': int(fp), 'tn': int(tn)}


def evaluate(name, rows, cols_by_variant, splits, output, predictions):
    for variant, cols in cols_by_variant.items():
        scores = np.full(len(rows), np.nan)
        decisions = np.zeros(len(rows), bool)
        fold_aucs, feature_counts = [], []
        for fold, (ti, vi) in enumerate(splits):
            train, val = [rows[i] for i in ti], [rows[i] for i in vi]
            s, threshold, n = fit_score(train, val, cols)
            scores[vi] = s
            decisions[vi] = s > threshold
            feature_counts.append(n)
            if len({r['label'] for r in val}) > 1:
                fold_aucs.append(roc_auc_score([r['label'] != 'normal' for r in val], s))
            for i, score in zip(vi, s):
                predictions.append({'cohort': name, 'variant': variant, 'fold': fold,
                    'id': rows[i]['id'], 'group': rows[i]['group'], 'label': rows[i]['label'],
                    'score': float(score), 'threshold_train_only': threshold,
                    'detected': bool(score > threshold), 'path': rows[i].get('image', '')})
        ok = np.isfinite(scores)
        used = [r for r, yes in zip(rows, ok) if yes]
        common = {'cohort': name, 'variant': variant, 'min_features': min(feature_counts),
                  'mean_within_fold_auc': float(np.mean(fold_aucs)) if fold_aucs else None}
        output.append({**common, 'mode': 'ALL', **metrics(used, scores[ok], decisions[ok])})
        for mode in sorted({r['label'] for r in used} - {'normal'}):
            mask = ok & np.array([r['label'] in ('normal', mode) for r in rows])
            output.append({**common, 'mode': mode, **metrics([r for r, yes in zip(rows, mask) if yes], scores[mask], decisions[mask])})


def main():
    (OUT / 'extracted').mkdir(parents=True, exist_ok=True)
    schema = load(DATA / 'feature_schema.json')
    families = {name: sorted(c for c in schema if c.startswith(prefix) and c not in CONSTANTS) for name, prefix in PREFIXES.items()}
    allcols = sorted(c for v in families.values() for c in v)
    variants = {**families, 'all': allcols,
                **{'without_' + k: [c for c in allcols if c not in v] for k, v in families.items()}}
    # Pixel-count-normalization sensitivity: exclude all raw energy sums.
    variants['all_without_raw_frequency_energies'] = [c for c in allcols if not (c.startswith('frequency.') and c.endswith('_energy'))]
    meta = {r['id']: r for r in load(DATA / 'manifest.json')}
    old = []
    with (DATA / 'feature_table.csv').open(encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f):
            if r['split'] not in ('train', 'val') or not (r['label'] == 'normal' or r['label'].startswith('pixel.')):
                continue  # do not parse held-out test values
            old.append({**meta[r['id']], 'values': {c: r.get(c, '') for c in allcols}})
    assert not ({r['group'] for r in old if r['split'] == 'train'} & {r['group'] for r in old if r['split'] == 'val'})
    results, predictions, feature_checks = [], [], []
    ti = np.array([i for i, r in enumerate(old) if r['split'] == 'train'])
    vi = np.array([i for i, r in enumerate(old) if r['split'] == 'val'])
    evaluate('existing_train_to_val', old, variants, [(ti, vi)], results, predictions)
    # Feature choice and direction are fixed using training data only.
    train, val = [old[i] for i in ti], [old[i] for i in vi]
    for mode in sorted({r['label'] for r in train} - {'normal'}):
        tr = [r for r in train if r['label'] in ('normal', mode)]
        va = [r for r in val if r['label'] in ('normal', mode)]
        y = np.array([r['label'] != 'normal' for r in tr], int)
        for family, columns in families.items():
            choices = []
            for c in columns:
                x = array(tr, [c])[:, 0]
                if not np.isfinite(x).all():
                    continue
                auc = roc_auc_score(y, x)
                direction = 1 if auc >= .5 else -1
                choices.append((max(auc, 1-auc), c, direction))
            best, c, direction = max(choices)
            vy = [r['label'] != 'normal' for r in va]
            feature_checks.append({'mode': mode, 'family': family, 'feature_selected_on_train': c,
                'direction_train_only': direction, 'train_auc': best,
                'val_attack_n': sum(vy), 'val_normal_n': len(vy)-sum(vy),
                'val_auc': float(roc_auc_score(vy, direction * array(va, [c])[:, 0])) if sum(vy) else None})
    candidates = [r for r in load(NEW / 'manifest.json') if r['mode'] in ('random_patch', 'sparse', 'low_frequency_paper')]
    external = collections.defaultdict(dict)
    pair_rows, spatial = [], []
    for index, r in enumerate(candidates):
        path = NEW / r['file']
        attack = extract(path)
        # Shared optimized patch identities are held out together.
        group = r.get('patch_family_id', r['group_id'])
        cohort = r['mode']
        mode = {'random_patch': 'pixel.rectangular_patch', 'sparse': 'pixel.sparse', 'low_frequency_paper': 'pixel.low_frequency'}[cohort]
        if not r.get('clean_file'):
            continue  # unmatched publication examples retained as extraction only
        clean = extract(NEW / r['clean_file'])
        for item, label in ((attack, mode), (clean, 'normal')):
            external[cohort][item['sha256']] = {'id': item['sha256'], 'group': group,
                'label': label, 'image': item['path'], 'values': item['values']}
        delta = {c: float(attack['values'][c] - clean['values'][c]) for c in allcols}
        pair_rows.append({'mode': mode, 'group': group, 'attack': attack['path'], 'clean': clean['path'], **delta})
        a = np.asarray(decode(path.read_bytes()))
        b = np.asarray(decode((NEW / r['clean_file']).read_bytes()))
        changed = np.any(a != b, axis=2)
        with np.load(OUT / 'extracted' / (attack['sha256'] + '.npz')) as masks, np.load(OUT / 'extracted' / (clean['sha256'] + '.npz')) as cm:
            for method in ('gradient', 'entropy', 'entropy_unfiltered'):
                mask = masks[method]
                spatial.append({'mode': mode, 'group': group, 'attack': str(path), 'method': method,
                    'changed_pixels': int(changed.sum()), 'candidate_area_ratio': float(mask.mean()),
                    'clean_candidate_area_ratio': float(cm[method].mean()),
                    'changed_pixel_coverage': float(mask[changed].mean()) if changed.any() else None,
                    'any_change_covered': bool((mask & changed).any())})
        print(f'new pair {index+1}/{len(candidates)} {cohort}', flush=True)
    for cohort, byid in external.items():
        rows = list(byid.values())
        groups = np.array([r['group'] for r in rows])
        k = min(5, len(set(groups)))
        splits = list(GroupKFold(k).split(rows, groups=groups))
        evaluate('new_' + cohort + '_groupcv', rows, variants, splits, results, predictions)
    export_csv('family_ablation.csv', results)
    export_csv('individual_feature_screen.csv', feature_checks)
    export_csv('predictions.csv', predictions)
    export_csv('paired_feature_deltas.csv', pair_rows)
    export_csv('spatial_candidates.csv', spatial)
    summaries = []
    for mode in sorted({r['mode'] for r in spatial}):
        for method in ('gradient', 'entropy', 'entropy_unfiltered'):
            rr = [r for r in spatial if r['mode'] == mode and r['method'] == method]
            summaries.append({'mode': mode, 'method': method, 'pairs': len(rr),
                'images_with_any_changed_pixel_covered': sum(r['any_change_covered'] for r in rr),
                **{k: float(np.mean([r[k] for r in rr])) for k in ('candidate_area_ratio', 'clean_candidate_area_ratio', 'changed_pixel_coverage')}})
    export_csv('spatial_summary.csv', summaries)
    save(OUT / 'report.json', {'feature_counts': {k: len(v) for k, v in families.items()},
        'existing_counts': dict(collections.Counter((r['split'] + ':' + r['label']) for r in old)),
        'new_cohorts': {k: {'images': len(v), 'groups': len({r['group'] for r in v.values()})} for k, v in external.items()},
        'results': results, 'spatial_summary': summaries,
        'limitations': ['No final test metrics; development diagnosis only.',
            'Fixed logistic probes measure usable summary information, not all nonlinear detection potential.',
            'Train-negative FPR target10%; held-out actual FPR can differ.',
            'New source-specific CV uses paired normal images; patch identity grouped, not independent validation of unseen sources.',
            'Publication low-frequency images are diagnostic rasters, not native perturbation validation.',
            'Small original validation classes; low-frequency and sparse have no original validation attacks.',
            'Pixel changes are comparison support, not proof of locally successful attacks.',
            'Spatial coverage alone is not detection: normal texture candidates and large-area masks may cover changes by chance.'],
        'source_hashes': {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in [Path(__file__), ROOT / 'tools/profile_image_features.py', *[ROOT / 'backend/services' / n for n in ('frequency_features.py', 'gradient_features.py', 'entropy_features.py', 'residual_features.py')], DATA / 'manifest.json', DATA / 'feature_table.csv', NEW / 'manifest.json']}})
    render(results, spatial, candidates)
    print('DONE', OUT, flush=True)


def render(results, spatial, candidates):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    cohorts = ['existing_train_to_val', 'new_random_patch_groupcv', 'new_sparse_groupcv', 'new_low_frequency_paper_groupcv']
    names = ['Existing development\n12 attacks + 27 normals', 'New patch\n20 pairs', 'New sparse\n20 pairs', 'Low-frequency paper\n4 originals']
    variants = ['gradient', 'entropy', 'residual', 'frequency', 'all', 'without_gradient', 'without_entropy', 'without_residual', 'without_frequency']
    matrix = np.array([[next(r['auc'] for r in results if r['cohort'] == c and r['variant'] == v and r['mode'] == 'ALL') for c in cohorts] for v in variants])
    fig, ax = plt.subplots(figsize=(11, 6))
    im = ax.imshow(matrix, vmin=0, vmax=1, cmap='RdYlGn', aspect='auto')
    for (i, j), value in np.ndenumerate(matrix):
        ax.text(j, i, f'{value:.3f}', ha='center', va='center')
    ax.set_xticks(range(4), names, fontsize=9)
    ax.set_yticks(range(len(variants)), variants)
    ax.set_title('Pixel feature family diagnostic: held-out / out-of-fold AUC\nFixed logistic probes; no final test evaluation; paper rasters are diagnostic only')
    fig.colorbar(im, ax=ax, label='AUC (0.5 = random ranking)')
    fig.tight_layout()
    fig.savefig(OUT / 'family_auc.png', dpi=170)
    plt.close(fig)
    # Illustrations are the first two pairs of each source, never selected by success.
    examples = [r for mode in ('random_patch', 'sparse') for r in [x for x in candidates if x['mode'] == mode][:2]]
    fig, axes = plt.subplots(4, 4, figsize=(12, 12))
    for i, r in enumerate(examples):
        a = np.asarray(decode((NEW / r['file']).read_bytes()))
        b = np.asarray(decode((NEW / r['clean_file']).read_bytes()))
        changed = np.any(a != b, axis=2)
        key = hashlib.sha256((NEW / r['file']).read_bytes()).hexdigest()
        with np.load(OUT / 'extracted' / (key + '.npz')) as masks:
            maps = [None, changed, masks['gradient'], masks['entropy']]
            for j, mask in enumerate(maps):
                axes[i, j].imshow(a, interpolation='nearest')
                if mask is not None:
                    overlay = np.zeros((*mask.shape, 4))
                    overlay[mask] = [1, 0, 0, .65]
                    axes[i, j].imshow(overlay, interpolation='nearest')
                axes[i, j].set_title(['Attack image', 'Changed pixels', 'Gradient candidates', 'Entropy candidates'][j] + (f' ({mask.mean():.1%})' if mask is not None else ''), fontsize=9)
                axes[i, j].axis('off')
        axes[i, 0].set_ylabel(r['mode'])
    fig.suptitle('First two patch and sparse pairs; native pixels, display zoom only\nRed = changed pixels or candidates, not a confirmed attack verdict')
    fig.tight_layout(rect=(0, 0, 1, .95))
    fig.savefig(OUT / 'candidate_examples.png', dpi=160)
    plt.close(fig)


if __name__ == '__main__':
    main()
