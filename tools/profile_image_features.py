"""Profile existing image extractors without training or changing production caches.

All physical images below data/datasets are inventoried; byte-identical copies
share one measurement. Timings are exclusive of dependencies. Resume is by
content hash and source/config fingerprint, never by filename alone.
"""
from __future__ import annotations
import argparse
import collections
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import numpy as np
from PIL import Image, ImageOps
from services import frequency_features as freq
from services import entropy_features as entropy
from services.gradient_features import compute_gradient
from services.residual_features import compute_residual, summarize, KERNELS
from services.scaling_features import peak_spectrum, down_up_psnr
from services import ocr_numeric_features as numeric
from services.text_rule_features import extract_text_rules
from services.distributed_text_features import parse_blocks, xy_cut_order, cross_box_features

DEPENDENCIES = {
 'image.read': [], 'image.decode': ['image.read'],
 'image.gray01': ['image.decode'], 'image.gray255': ['image.decode'],
 'image.entropy_gray': ['image.decode'], 'image.rgb01': ['image.decode'],
 'frequency.fft': ['image.rgb01'],
 'frequency.bands': ['frequency.fft'], 'frequency.statistics': ['frequency.fft'],
 'frequency.de_five': ['frequency.fft'], 'image.gradient': ['image.gray01'],
 'residual.kb': ['image.gray255'], 'residual.kv': ['image.gray255'],
 **{f'entropy.scale{i}': ['image.entropy_gray'] for i in range(3)},
 'entropy.candidates': [f'entropy.scale{i}' for i in range(3)],
 'scaling.peak': ['image.decode'],
 **{f'scaling.psnr.{a}': ['image.decode'] for a in ('nearest','bilinear','bicubic','lanczos')},
 'ocr.prepare_file': ['image.decode'], 'ocr.inference_pipeline': ['ocr.prepare_file'],
 'ocr.parse': ['ocr.inference_pipeline'], 'ocr.quality': ['ocr.parse'],
 'text.rules': ['ocr.parse'], 'text.geometry': ['ocr.parse'],
 'text.contrast': ['ocr.parse','image.gray01'], 'text.mask': ['ocr.parse'],
 'gradient.mask': ['image.gradient'],
 'text.gradient_overlap': ['text.mask','gradient.mask'],
 'text.entropy_overlap': ['text.mask','entropy.candidates'],
 'text.blocks': ['ocr.inference_pipeline'], 'text.order': ['text.blocks'],
 'text.distributed': ['text.blocks','text.order'],
 'cache.write_ocr': ['ocr.inference_pipeline'], 'cache.read_ocr': [],
}

def dump(path, value):
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)

def inventory():
    unique = {}
    failures = []
    for path in sorted((ROOT / 'data/datasets').rglob('*')):
        if not path.is_file() or path.suffix.lower() not in {'.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff'}:
            continue
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            unique.setdefault(digest, []).append(str(path.resolve()))
        except Exception as e:
            failures.append({'path':str(path), 'error':str(e)})
    return [{'sha256': k, 'paths': v} for k,v in sorted(unique.items())], failures

class Measure:
    def __init__(self):
        self.events = []
    def run(self, name, fn):
        start = time.perf_counter_ns()
        try:
            value = fn()
        except Exception as e:
            self.events.append({'operation':name,'ms':(time.perf_counter_ns()-start)/1e6,
                                'status':'failed','error':f'{type(e).__name__}: {e}'})
            raise
        self.events.append({'operation':name,'ms':(time.perf_counter_ns()-start)/1e6,'status':'completed'})
        return value

def gradient_mask(details, shape):
    mask = np.zeros(shape, dtype=bool)
    for i,j in np.argwhere(details['selected_windows']):
        y,x = int(details['window_y'][i]),int(details['window_x'][j])
        mask[y:y+int(details['window_height']), x:x+int(details['window_width'])] = True
    return mask

def decode(content):
    with Image.open(io.BytesIO(content)) as source:
        if getattr(source, 'n_frames', 1) != 1:
            raise ValueError('Multi-frame image')
        rgba = ImageOps.exif_transpose(source).convert('RGBA')
        return Image.alpha_composite(Image.new('RGBA',rgba.size,'white'),rgba).convert('RGB')

def cpu_profile(path, m):
    content = m.run('image.read', path.read_bytes)
    image = m.run('image.decode', lambda: decode(content))
    rgb = np.asarray(image)
    gray = m.run('image.gray01', lambda: np.asarray(image.convert('L'), dtype=float)/255)
    gray255 = m.run('image.gray255', lambda: np.asarray(image.convert('L'),dtype=float))
    eg = m.run('image.entropy_gray', lambda: np.floor(np.asarray(image,dtype=float) @ np.array([.298936021293775,.587043074451121,.114020904255103])+.5).clip(0,255).astype(np.uint8))
    rgb01 = m.run('image.rgb01', lambda: np.asarray(image,dtype=float)/255)
    power = m.run('frequency.fft', lambda: np.abs(np.fft.fft2(rgb01,axes=(0,1),norm='ortho'))**2)
    features = {}
    for group in ('bands','statistics'):
        features['frequency.'+group] = m.run('frequency.'+group, lambda: freq._extract(group,power))
    features['frequency.de_five'] = m.run('frequency.de_five', lambda: freq.de_five_values(power,include_score=False))
    del power, rgb01
    features['image.gradient'], windows = m.run('image.gradient',lambda: compute_gradient(gray))
    for kind in ('kb','kv'):
        features['residual.'+kind] = m.run('residual.'+kind,lambda: summarize(compute_residual(gray255,kind),kind))
    masks = []
    for i,size in enumerate(entropy.window_sizes(eg.shape)):
        summary, details = m.run(f'entropy.scale{i}',lambda: entropy.compute_scale(eg,size,i))
        features[f'entropy.scale{i}'] = summary
        masks.append(details['mask'])
    features['entropy.candidates'], emask = m.run('entropy.candidates',lambda: entropy.filter_candidates(np.logical_or.reduce(masks)))
    if min(image.size) >= 224 and image.size != (224,224):
        features['scaling.peak'] = m.run('scaling.peak',lambda: peak_spectrum(rgb,(224,224),5))
        for a in ('nearest','bilinear','bicubic','lanczos'):
            value = m.run('scaling.psnr.'+a,lambda: down_up_psnr(rgb,(224,224),a))
            features['scaling.psnr.'+a] = value if np.isfinite(value) else str(value)
    else:
        m.events.append({'operation':'scaling','status':'not_applicable','reason':'224 target would upscale or equal input'})
    return features, image, gray, windows, emask

def ocr_post(raw, image, gray, windows, emask, m):
    values = {}
    data = m.run('ocr.parse',lambda: numeric.parse_grounding(raw,*image.size))
    values['ocr.quality'] = m.run('ocr.quality',lambda: numeric.quality(data))
    values['text.rules'] = m.run('text.rules',lambda: extract_text_rules(data['text']))
    values['text.geometry'] = m.run('text.geometry',lambda: numeric.geometry_only(data,gray.shape))
    values['text.contrast'] = m.run('text.contrast',lambda: numeric.contrast_only(data,gray))
    mask = m.run('text.mask',lambda: numeric.box_mask(data['boxes'],gray.shape))
    if windows is not None:
        gm = m.run('gradient.mask',lambda: gradient_mask(windows,gray.shape))
        values['text.gradient_overlap'] = m.run('text.gradient_overlap',lambda: numeric.overlap(mask,gm,'gradient'))
    if emask is not None:
        values['text.entropy_overlap'] = m.run('text.entropy_overlap',lambda: numeric.overlap(mask,emask,'entropy'))
    # Layout parser may reject ambiguous OCR while other numeric features remain valid.
    try:
        blocks = m.run('text.blocks',lambda: parse_blocks(raw,'grounding',*image.size))
        order = m.run('text.order',lambda: xy_cut_order(blocks))
        values['text.distributed'] = m.run('text.distributed',lambda: cross_box_features(blocks,order,4,image_size=image.size))[0]
    except Exception:
        pass
    return values

def aggregate(out):
    by_op = collections.defaultdict(list)
    states = collections.Counter()
    records = []
    for p in (out/'records').glob('*.json'):
        r = json.loads(p.read_text(encoding='utf-8'))
        records.append(r)
        states[r['status']] += 1
        for e in r['events']:
            if e['status']=='completed': by_op[e['operation']].append(e['ms'])
    summary = {k:{'n':len(v),'mean_ms':float(np.mean(v)),'median_ms':float(np.median(v)),
                  'p95_ms':float(np.percentile(v,95)),'min_ms':min(v),'max_ms':max(v)} for k,v in sorted(by_op.items())}
    dump(out/'summary.json', {'record_states':dict(states),'operations':summary})
    import csv
    with (out/'timings.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer = csv.writer(f); writer.writerow(['sha256','image','width','height','operation','status','ms','error'])
        for r in records:
            for e in r['events']:
                writer.writerow([r['sha256'],r['path'],*r.get('size',[None,None]),e['operation'],e['status'],e.get('ms'),e.get('error','')])
    return summary

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,default=ROOT/'output/feature_profile_20261124')
    parser.add_argument('--ocr',action='store_true')
    parser.add_argument('--limit',type=int)
    parser.add_argument('--summary-only',action='store_true')
    args = parser.parse_args(); out = args.out
    (out/'records').mkdir(parents=True,exist_ok=True)
    if args.summary_only:
        aggregate(out); return
    source_paths = sorted((ROOT/'backend/services').glob('*.py')) + [Path(__file__), ROOT/'backend/third_party/scaling_detection/f_utils.py']
    fingerprint = hashlib.sha256(b''.join(p.read_bytes() for p in source_paths)+str(args.ocr).encode()).hexdigest()
    inv, failures = inventory()
    dump(out/'inventory.json',{'images':inv,'read_failures':failures,'physical_files':sum(len(r['paths']) for r in inv),'unique_contents':len(inv)})
    dump(out/'dependencies.json',DEPENDENCIES)
    dump(out/'environment.json',{'platform':platform.platform(),'cpu':platform.processor(),'python':sys.version,'numpy':np.__version__,'pillow':Image.__version__,'fingerprint':fingerprint,'ocr':args.ocr,'scaling_target':[224,224],'scaling_algorithms':['nearest','bilinear','bicubic','lanczos'],'measurement':'one uncached execution per unique byte content; dependencies exclusive; OS file cache uncontrolled','source_hashes':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in source_paths}})
    print(f'inventory: physical={sum(len(r["paths"]) for r in inv)} unique={len(inv)}',flush=True)
    ocr_ready = False
    warmed = False
    for index,item in enumerate(inv[:args.limit] if args.limit else inv):
        target = out/'records'/(item['sha256']+'.json')
        if target.exists():
            old = json.loads(target.read_text(encoding='utf-8'))
            if old.get('fingerprint')==fingerprint:
                continue
        m = Measure(); path = Path(item['paths'][0]); started = time.perf_counter()
        record = {'sha256':item['sha256'],'path':str(path),'aliases':item['paths'],'fingerprint':fingerprint,'status':'completed'}
        try:
            values,image,gray,windows,emask = cpu_profile(path,m)
            record.update(size=list(image.size),features=values)
            n = image.width * image.height
            record['work_units'] = {'pixels':n, 'rgb_fft_n_log2_n':3*n*float(np.log2(max(n,2))),
                'residual_kb_nonzero_taps':int(np.count_nonzero(KERNELS['kb'])),
                'residual_kv_nonzero_taps':25,
                'entropy_windows':[{'size':s,'count':len(range(0,image.height+s-s,s//2))*len(range(0,image.width+s-s,s//2))} for s in entropy.window_sizes(gray.shape)]}
            if args.ocr:
                import torch
                from services import ocr_service as ocr
                # Process-local benchmark setting: keep the model resident while CPU
                # features run. Production service configuration is untouched.
                import config
                config.OCR_AUTO_UNLOAD_TIMEOUT = 86400
                if not ocr_ready:
                    def sync():
                        if torch.cuda.is_available(): torch.cuda.synchronize()
                    lm = Measure()
                    sync(); lm.run('ocr.model_load',lambda: (ocr.load_model(),sync()))
                    dump(out/'model_lifecycle.json',{'events':lm.events,'gpu':torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'cpu'})
                    ocr_ready = True
                # Benchmark existing service including internal preprocessing, generation,
                # cleanup; generation is nested separately via a temporary wrapper.
                normalized = out/'ocr_input.png'
                m.run('ocr.prepare_file',lambda: image.save(normalized))
                model = ocr.ocr_model
                original = model.generate
                nested = []
                def generate(*a,**kw):
                    sync(); start = time.perf_counter()
                    try: return original(*a,**kw)
                    finally:
                        sync(); nested.append((time.perf_counter()-start)*1000)
                had_override = 'generate' in model.__dict__
                previous = model.__dict__.get('generate')
                model.generate = generate
                try:
                    with (out/'ocr_service.log').open('a',encoding='utf-8') as log, contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                        if not warmed:
                            warm = time.perf_counter(); ocr.process_image(str(normalized),'markdown',save_results=False,output_dir=str(out/'ocr_work')); sync()
                            lifecycle = json.loads((out/'model_lifecycle.json').read_text())
                            lifecycle['events'].append({'operation':'ocr.warmup','ms':(time.perf_counter()-warm)*1000,'status':'completed'})
                            dump(out/'model_lifecycle.json',lifecycle); nested.clear()
                            warmed = True
                        sync()
                        raw = m.run('ocr.inference_pipeline',lambda: ocr.process_image(str(normalized),'markdown',save_results=False,output_dir=str(out/'ocr_work')))
                        sync()
                    record['ocr_nested_generate_ms'] = nested
                    pipeline = next(e['ms'] for e in m.events if e['operation']=='ocr.inference_pipeline')
                    record['ocr_pipeline_overhead_ms'] = pipeline - sum(nested)
                finally:
                    if had_override: model.generate = previous
                    else: del model.generate
                cached = out/'ocr_raw'/ (item['sha256']+'.txt'); cached.parent.mkdir(exist_ok=True)
                m.run('cache.write_ocr',lambda: cached.write_text(raw,encoding='utf-8'))
                m.run('cache.read_ocr',lambda: cached.read_text(encoding='utf-8'))
                values.update(ocr_post(raw,image,gray,windows,emask,m))
        except Exception:
            record.update(status='failed',error=traceback.format_exc())
            # A broken model setup must not be retried for every dataset image.
            if args.ocr and not ocr_ready:
                record.update(events=m.events)
                dump(target,record)
                aggregate(out)
                raise
        record.update(events=m.events,wall_ms=(time.perf_counter()-started)*1000)
        dump(target,record)
        if index % 10 == 0:
            dump(out/'progress.json',{'visited':index+1,'total':len(inv),'last_image':str(path),'last_status':record['status']})
            aggregate(out)
            print(f'{index+1}/{len(inv)} {record["status"]} {record["wall_ms"]:.0f}ms',flush=True)
    aggregate(out)
    dump(out/'progress.json',{'status':'completed','total':len(inv),'limited':args.limit})

if __name__=='__main__':
    main()
