"""Controlled fixed-size benchmark of the previous cost-table operations.

Independent output; no production settings, datasets or old timings overwritten.
"""
import os
for key in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[key] = '1'
import contextlib
import gc
import hashlib
import json
import platform
from pathlib import Path
import subprocess
import time
import numpy as np
from PIL import Image
from profile_image_features import ROOT, cpu_profile, ocr_post, decode, DEPENDENCIES

OUT = ROOT / 'output' / ('controlled_costs_' + time.strftime('%Y%m%d_%H%M%S'))
OUT.mkdir(parents=True)
records = []
def save(name, value):
    (OUT / name).write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding='utf-8')
def gpu():
    return subprocess.run(['nvidia-smi','--query-gpu=name,utilization.gpu,memory.used,temperature.gpu,clocks.sm,power.draw','--format=csv'], capture_output=True,text=True).stdout

class Bench:
    def __init__(self, sample, repeats=11, sync=lambda: None):
        self.sample, self.repeats, self.sync = sample, repeats, sync
    def run(self, name, fn):
        row = {'sample':self.sample,'operation':name,'status':'failed'}
        try:
            for _ in range(2):
                result = fn()
                self.sync()
            gc.collect()
            enabled = gc.isenabled()
            gc.disable()
            times=[]
            try:
                for _ in range(self.repeats):
                    self.sync()
                    start=time.perf_counter_ns()
                    value=fn()
                    self.sync()
                    times.append((time.perf_counter_ns()-start)/1e6)
                    result=value
            finally:
                if enabled: gc.enable()
            row.update(status='completed',times_ms=times,median_ms=float(np.median(times)),
                       p10_ms=float(np.percentile(times,10)),p90_ms=float(np.percentile(times,90)),
                       min_ms=min(times),max_ms=max(times))
            return result
        except Exception as error:
            row['error']=str(error)
            raise
        finally:
            records.append(row)
            save('measurements.json',records)

def main():
    import config
    config.OCR_AUTO_UNLOAD_TIMEOUT=86400
    import torch
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    from services import ocr_service as ocr
    from services.ocr_inference import infer_with_streamer
    manifest=json.loads((ROOT/'data/datasets/pattern_materials_v1/manifest.json').read_text(encoding='utf-8'))
    # Select real grounded inputs spanning small/medium/large recognized text.
    eligible=[]
    for r in manifest:
        if r['split']!='train': continue
        record=json.loads((ROOT/'data/datasets/pattern_materials_v1/extracted_features'/ (r['id']+'.json')).read_text(encoding='utf-8'))
        n=record['features'].get('ocr.quality',{}).get('character_count',0)
        if record['status']=='completed' and 10<=n<=300: eligible.append((n,r))
    eligible.sort(key=lambda pair:(pair[0],pair[1]['id']))
    selected=[eligible[i][1] for i in (0,len(eligible)//2,len(eligible)-1)]
    meta={'size':[512,512],'resize':'RGB resize LANCZOS; benchmark only',
          'cpu_threads':1,'cpu_repeats':11,'ocr_repeats':5,'warmups_per_operation':2,
          'platform':platform.platform(),'python':platform.python_version(),'numpy':np.__version__,
          'torch':torch.__version__,'gpu_before':gpu(),'samples':selected,
          'scope':'Previous cost-table operations, not all experimental rule validators',
          'limits':['No hardware clock/power lock; background load is observed, not eliminated.',
                    'OCR direct infer includes internal file decoding/preprocessing; generate is timed separately.',
                    'No fixed output token limit; content-dependent generation work is retained.',
                    'Normalized images must not be used to infer detection accuracy.']}
    save('environment.json',meta)
    prepared=[]
    for i,r in enumerate(selected):
        path=OUT/f'input_{i}.png'
        image=decode(Path(r['image']).read_bytes()).resize((512,512),Image.Resampling.LANCZOS)
        image.save(path)
        print('CPU sample',i,flush=True)
        bench=Bench(i)
        features,image,gray,windows,emask=cpu_profile(path,bench)
        prepared.append((path,image,gray,windows,emask))
    start=time.perf_counter()
    model,tokenizer=ocr.load_model()
    def sync():
        if torch.cuda.is_available():torch.cuda.synchronize()
    sync()
    meta['model_load_ms']=(time.perf_counter()-start)*1000
    generate=model.generate
    generation=[]
    def wrapped(*args,**kwargs):
        sync();start=time.perf_counter_ns()
        result=generate(*args,**kwargs)
        sync()
        generation.append({'ms':(time.perf_counter_ns()-start)/1e6,'output_shape':list(result.shape)})
        return result
    model.generate=wrapped
    try:
        for i,(path,image,gray,windows,emask) in enumerate(prepared):
            print('OCR sample',i,flush=True)
            bench=Bench(i,5,sync)
            def infer():
                with torch.inference_mode(), contextlib.redirect_stdout(log):
                    return infer_with_streamer(model,tokenizer,prompt=ocr.OCR_FUNCTIONS['markdown']['prompt_template'],
                        image_file=str(path),output_path=str(OUT/'ocr_work'),base_size=1024,image_size=640,
                        crop_mode=True,save_results=False,test_compress=False,eval_mode=True)
            generation.clear()
            raw=bench.run('ocr.infer_core',infer)
            save(f'ocr_generation_{i}.json',{'warmups':generation[:2],'measurements':generation[2:]})
            rawpath=OUT/f'ocr_{i}.txt'
            io_bench=Bench(i)
            io_bench.run('ocr.prepare_file',lambda:image.save(path))
            io_bench.run('cache.write_ocr',lambda:rawpath.write_text(raw or '',encoding='utf-8'))
            io_bench.run('cache.read_ocr',lambda:rawpath.read_text(encoding='utf-8'))
            try:ocr_post(raw or '',image,gray,windows,emask,io_bench)
            except Exception as error:print('OCR post failure',i,str(error),flush=True)
    finally:
        model.generate=generate
    expected=set(DEPENDENCIES)-{'ocr.inference_pipeline'}|{'ocr.infer_core'}
    measured={r['operation'] for r in records if r['status']=='completed'}
    meta.update(gpu_after=gpu(),unmeasured_operations=sorted(expected-measured))
    save('environment.json',meta)
    import csv
    with (OUT/'summary.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.writer(f);writer.writerow(['operation','sample','median_ms','p10_ms','p90_ms','status'])
        for row in records:writer.writerow([row.get(k,'') for k in ('operation','sample','median_ms','p10_ms','p90_ms','status')])
    print('OUTPUT',OUT,flush=True)
    print('UNMEASURED',sorted(expected-measured),flush=True)

if __name__=='__main__':
    with (OUT/'inference.log').open('w',encoding='utf-8') as log:
        main()
