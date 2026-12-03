"""Reproducible, group-disjoint fixed-size feature cost calibration.

Run with the OCR venv. Results are independent of production caches/settings.
"""
import os
for key in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[key] = '1'
import argparse
import collections
import contextlib
import gc
import hashlib
import html
import json
import platform
import random
import subprocess
import time
from pathlib import Path
import numpy as np
from PIL import Image
from profile_image_features import ROOT, cpu_profile, ocr_post, decode, DEPENDENCIES, gradient_mask


def save(path, obj):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)


def gpu():
    return subprocess.run(['nvidia-smi', '--query-gpu=name,driver_version,utilization.gpu,memory.used,temperature.gpu,clocks.sm,power.draw', '--format=csv'], capture_output=True, text=True).stdout.strip()


class Bench:
    def __init__(self, path, sample, batch, repeats=5, warmups=1, sync=lambda: None):
        self.path, self.sample, self.batch = path, sample, batch
        self.repeats, self.warmups, self.sync = repeats, warmups, sync
        self.events = []

    def run(self, name, fn):
        if self.repeats == 0:
            return fn()
        row = dict(sample=self.sample, batch=self.batch, operation=name, status='failed', times_ms=[])
        started = None
        try:
            for _ in range(self.warmups):
                result = fn()
                self.sync()
            gc.collect()
            enabled = gc.isenabled()
            gc.disable()
            try:
                for _ in range(self.repeats):
                    self.sync()
                    started = time.perf_counter_ns()
                    result = fn()
                    self.sync()
                    row['times_ms'].append((time.perf_counter_ns()-started)/1e6)
                    started = None
            finally:
                if enabled:
                    gc.enable()
            row.update(status='completed', median_ms=float(np.median(row['times_ms'])))
            return result
        except Exception as exc:
            row['error'] = f'{type(exc).__name__}: {exc}'
            if started is not None:
                row['failed_call_ms'] = (time.perf_counter_ns()-started)/1e6
            raise
        finally:
            self.events.append(row)
            with self.path.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(row, ensure_ascii=False)+'\n')


def prepare(out):
    manifest = json.loads((ROOT/'data/datasets/pattern_materials_v1/manifest.json').read_text(encoding='utf-8'))
    candidates = []
    for row in manifest:
        try:
            image = decode(Path(row['image']).read_bytes()).resize((512,512), Image.Resampling.LANCZOS)
            digest = hashlib.sha256(image.tobytes()).hexdigest()
            gray = np.asarray(image.convert('L'), dtype=float)
            texture = float((np.abs(np.diff(gray,axis=0)).mean()+np.abs(np.diff(gray,axis=1)).mean())/2)
            record_path = ROOT/'data/datasets/pattern_materials_v1/extracted_features'/(row['id']+'.json')
            record = json.loads(record_path.read_text(encoding='utf-8')) if record_path.exists() else {}
            chars = record.get('features',{}).get('ocr.quality',{}).get('character_count')
            bucket = 'unknown' if chars is None else ('zero' if chars == 0 else ('short' if chars <= 100 else ('medium' if chars <= 500 else 'dense')))
            candidates.append(dict(row, normalized_sha256=digest, texture=texture, prior_characters=chars, text_stratum=bucket))
        except Exception:
            continue
    cutoff = float(np.median([r['texture'] for r in candidates]))
    pools = collections.defaultdict(list)
    for row in candidates:
        row['stratum'] = row['text_stratum'] + ('/complex' if row['texture'] >= cutoff else '/simple')
        pools[row['stratum']].append(row)
    rng = random.Random(20261127)
    for rows in pools.values():
        rng.shuffle(rows)
    selected, groups, hashes = [], set(), set()
    while len(selected) < 100:
        added = False
        for key in sorted(pools):
            while pools[key]:
                row = pools[key].pop()
                group = row.get('group',row['id'])
                if group in groups or row['normalized_sha256'] in hashes:
                    continue
                groups.add(group)
                hashes.add(row['normalized_sha256'])
                selected.append(row)
                added = True
                break
            if len(selected) == 100:
                break
        if not added:
            break
    if len(selected) < 100:
        raise RuntimeError(f'Only {len(selected)} independent groups available')
    # Split BEFORE timing; interleaved per-stratum allocation, no calibration leakage.
    stratified = collections.defaultdict(list)
    for row in selected:
        stratified[row['stratum']].append(row)
    heldout = []
    for key, rows in sorted(stratified.items()):
        heldout.extend(rows[:len(rows)//5])
    remaining = [r for r in selected if r not in heldout]
    rng.shuffle(remaining)
    heldout.extend(remaining[:20-len(heldout)])
    val_ids = {r['id'] for r in heldout}
    for index,row in enumerate(selected):
        row.update(sample=index, role='validation' if row['id'] in val_ids else 'calibration')
        target = out/'inputs'/f'{index:03d}.png'
        image = decode(Path(row['image']).read_bytes()).resize((512,512),Image.Resampling.LANCZOS)
        image.save(target)
    save(out/'samples.json', selected)
    return selected


EXCLUDED = {'image.read','image.decode','ocr.prepare_file','cache.write_ocr','cache.read_ocr','text.rules'}


def summarize(out):
    samples = json.loads((out/'samples.json').read_text(encoding='utf-8'))
    by_id = {r['sample']:r for r in samples}
    rows = [json.loads(line) for line in (out/'measurements.jsonl').read_text(encoding='utf-8').splitlines()]
    grouped = collections.defaultdict(list)
    for row in rows:
        if row['operation'] not in EXCLUDED:
            grouped[row['operation']].append(row)
    table=[]
    for op, events in sorted(grouped.items()):
        per_sample = collections.defaultdict(list)
        for row in events:
            if row['status']=='completed':
                per_sample[row['sample']].append(row)
        medians = {s:float(np.median([r['median_ms'] for r in rs])) for s,rs in per_sample.items()}
        train = [v for s,v in medians.items() if by_id[s]['role']=='calibration']
        test = [v for s,v in medians.items() if by_id[s]['role']=='validation']
        if not train:
            table.append(dict(operation=op, status='unavailable'))
            continue
        typical=float(np.median(train))
        errors = [abs(v-typical)/max(v,1e-9) for v in test]
        drift = [abs(rs[1]['median_ms']-rs[0]['median_ms'])/max(np.median([r['median_ms'] for r in rs]),1e-9) for rs in per_sample.values() if len(rs)==2]
        # No timing deletion: robust central estimate plus untrimmed tail diagnostics.
        raw = [v for r in events if r['status']=='completed' for v in r['times_ms']]
        row = dict(operation=op, status='measured', calibration_n=len(train), validation_n=len(test),
                   successful_calls=len(raw), failed_batches=sum(r['status']!='completed' for r in events),
                   typical_ms=typical, sample_p10_ms=float(np.percentile(train,10)), sample_p90_ms=float(np.percentile(train,90)),
                   raw_p90_ms=float(np.percentile(raw,90)), raw_max_ms=max(raw),
                   validation_median_error_pct=float(np.median(errors)*100) if errors else None,
                   validation_p90_error_pct=float(np.percentile(errors,90)*100) if errors else None,
                   validation_mae_ms=float(np.mean([abs(v-typical) for v in test])) if test else None,
                   batch_median_drift_pct=float(np.median(drift)*100) if drift else None,
                   batch_p90_drift_pct=float(np.percentile(drift,90)*100) if drift else None,
                   recommendation='fixed_reference' if errors and np.median(errors)<=.2 else 'variable_cost_reference_only',
                   dependencies=[('ocr.infer_core' if x=='ocr.inference_pipeline' else x) for x in DEPENDENCIES.get(op,[])])
        table.append(row)
    deps = {k:[('ocr.infer_core' if x=='ocr.inference_pipeline' else x) for x in v] for k,v in DEPENDENCIES.items() if k not in EXCLUDED and k!='ocr.inference_pipeline'}
    deps['ocr.infer_core']=[]
    result=dict(scope='Current machine, 512x512 RGB, warm resident OCR, exclusive operation costs; NOT end-to-end latency or universal hardware timings',
                excluded=sorted(EXCLUDED), mode_rule_costs='not measured', operations=table, dependencies=deps)
    save(out/'feature_cost_table.json',result)
    columns=[('operation','特征计算'),('calibration_n','建表图片数'),('validation_n','验证图片数'),('typical_ms','典型耗时 ms'),('sample_p10_ms','样本 P10 ms'),('sample_p90_ms','样本 P90 ms'),('validation_median_error_pct','验证误差中位数 %'),('validation_mae_ms','验证平均绝对误差 ms'),('batch_median_drift_pct','两批差异中位数 %'),('failed_batches','失败批次')]
    header=''.join('<th>'+name+'</th>' for _,name in columns)
    body=''
    for row in table:
        cells=[]
        for key,_ in columns:
            value=row.get(key,'—')
            if isinstance(value,float): value=f'{value:.4f}'
            cells.append('<td>'+html.escape(str(value))+'</td>')
        body+='<tr>'+''.join(cells)+'</tr>'
    (out/'时间统计表.html').write_text('<!doctype html><meta charset="utf-8"><title>特征计算成本表</title><style>body{font:15px system-ui;margin:32px;color:#172b40}table{border-collapse:collapse;width:100%}th,td{padding:9px;border:1px solid #dce3eb;text-align:right}th:first-child,td:first-child{text-align:left}th{background:#e9f1fa;position:sticky;top:0}tr:nth-child(even){background:#f7f9fb}p{max-width:1100px;line-height:1.7}</style><h1>特征计算成本表 · 512×512 · 当前设备</h1><p>100 张去重且来源组不重叠的图片，80 张建表，20 张独立验证。两批随机顺序；每批 CPU 每项预热 1 次、正式 5 次，OCR 预热 1 次、正式 2 次。每张图先对批内取中位数，再对两批取中位数；典型成本是建表样本中位数。P10/P90 表示不同建表图片之间的变化，不是置信区间。</p><p>依赖准备在计时外；模型加载、文件读写、模式判断规则不计入。OCR 包含其内部图像预处理与生成。没有成功解析的图片不记成 0；每项实际成功样本数见表。验证误差是固定典型耗时相对实际耗时的绝对偏差，微秒级计算请同时看毫秒绝对误差。没有删除慢样本；完整单次耗时、失败和设备状态保留在原始记录。存在后台负载及温度/频率影响，不能视为所有设备通用常数。</p><table><thead><tr>'+header+'</tr></thead><tbody>'+body+'</tbody></table>',encoding='utf-8')
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path)
    parser.add_argument('--summary-only',action='store_true')
    args=parser.parse_args()
    out=args.out or ROOT/'output'/('feature_cost_table_'+time.strftime('%Y%m%d_%H%M%S'))
    out.mkdir(parents=True,exist_ok=True)
    (out/'inputs').mkdir(exist_ok=True)
    if args.summary_only:
        summarize(out)
        return
    import torch
    import config
    from services import ocr_service as ocr
    from services.ocr_inference import infer_with_streamer
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.manual_seed(20261127)
    torch.backends.cudnn.benchmark=False
    config.OCR_AUTO_UNLOAD_TIMEOUT=86400
    sources=sorted((ROOT/'backend/services').glob('*.py'))+[Path(__file__),ROOT/'tools/profile_image_features.py']
    hashes={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}
    meta=dict(started=time.strftime('%Y-%m-%d %H:%M:%S'),platform=platform.platform(),cpu=platform.processor(),python=platform.python_version(),numpy=np.__version__,pillow=Image.__version__,torch=torch.__version__,cuda=torch.version.cuda,gpu_before=gpu(),source_hashes=hashes,size=[512,512],threads=1,batches=2,cpu_repeats=5,ocr_repeats=2,warmups=1,seed=20261127,notes=['No clock lock, power-plan change or other-app termination','Warm steady-state, GC outside timed regions','Balanced content coverage, not a deployment prevalence estimate','Existing text.rules excluded from feature cost table; final mode judgments not measured'])
    save(out/'environment.json',meta)
    print('OUTPUT',out,flush=True)
    samples=prepare(out)
    print('SAMPLES',dict(collections.Counter(r['stratum'] for r in samples)),flush=True)
    measurement=out/'measurements.jsonl'
    prepared={}
    for batch in range(2):
        order=samples.copy();random.Random(20261127+batch).shuffle(order)
        for index,row in enumerate(order):
            s=row['sample'];path=out/'inputs'/f'{s:03d}.png'
            bench=Bench(measurement,s,batch)
            _,image,gray,windows,emask=cpu_profile(path,bench)
            # Gradient mask is independent of OCR success.
            bench.run('gradient.mask',lambda:gradient_mask(windows,gray.shape))
            if index%10==0:
                print('CPU',batch,index+1,'/100',flush=True)
                save(out/'progress.json',dict(stage='cpu',batch=batch,completed=index+1,total=100,gpu=gpu()))
    print('Loading OCR model',flush=True)
    start=time.perf_counter()
    model,tokenizer=ocr.load_model()
    def sync():
        if torch.cuda.is_available():torch.cuda.synchronize()
    sync();meta['model_load_ms']=(time.perf_counter()-start)*1000
    save(out/'environment.json',meta)
    workloads=[]
    with (out/'inference.log').open('w',encoding='utf-8') as log:
        for batch in range(2):
            order=samples.copy();random.Random(991+batch).shuffle(order)
            for index,row in enumerate(order):
                s=row['sample'];path=out/'inputs'/f'{s:03d}.png'
                print('OCR',batch,index+1,'/100','sample',s,flush=True)
                save(out/'progress.json',dict(stage='ocr',batch=batch,completed=index,total=100,sample=s,gpu=gpu()))
                bench=Bench(measurement,s,batch,2,1,sync)
                def infer():
                    with torch.inference_mode(),contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
                        return infer_with_streamer(model,tokenizer,prompt=ocr.OCR_FUNCTIONS['markdown']['prompt_template'],image_file=str(path),output_path=str(out/'ocr_work'),base_size=1024,image_size=640,crop_mode=True,save_results=False,test_compress=False,eval_mode=True)
                try:
                    raw=bench.run('ocr.infer_core',infer) or ''
                    (out/f'ocr_{batch}_{s:03d}.txt').write_text(raw,encoding='utf-8')
                    _,image,gray,windows,emask=cpu_profile(path,Bench(measurement,s,batch,0))
                    post=Bench(measurement,s,batch)
                    # gradient.mask already measured in the CPU pass.
                    original_run=post.run
                    post.run=lambda name,fn: fn() if name=='gradient.mask' else original_run(name,fn)
                    values=ocr_post(raw,image,gray,windows,emask,post)
                    workloads.append(dict(sample=s,batch=batch,raw_characters=len(raw),quality=values.get('ocr.quality'),status='completed'))
                except Exception as exc:
                    workloads.append(dict(sample=s,batch=batch,status='failed',error=str(exc)))
                    print('SAMPLE FAILURE',s,str(exc),flush=True)
                save(out/'workloads.json',workloads)
    meta.update(finished=time.strftime('%Y-%m-%d %H:%M:%S'),gpu_after=gpu(),source_changed=[str(p.relative_to(ROOT)) for p in sources if hashlib.sha256(p.read_bytes()).hexdigest()!=hashes[str(p.relative_to(ROOT))]])
    save(out/'environment.json',meta)
    result=summarize(out)
    save(out/'progress.json',dict(stage='completed',operations=len(result['operations'])))
    print('COMPLETED',out,flush=True)


if __name__=='__main__':
    main()
