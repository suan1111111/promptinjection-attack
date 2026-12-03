"""Finish cost/material summaries after the selected extraction job completes.

This is the final stage of the current preparation run, not classifier training.
"""
import collections
import contextlib
import json
from pathlib import Path
import time
import numpy as np
from profile_image_features import ROOT, Measure, cpu_profile

OUT=ROOT/'data/datasets/pattern_materials_v1'
def load(p):return json.loads(p.read_text(encoding='utf-8'))
def save(p,x):
    tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8');tmp.replace(p)
def stats(v):return {'n':len(v),'median_ms':float(np.median(v)),'p95_ms':float(np.percentile(v,95)),'mean_ms':float(np.mean(v))}

def main():
    started=time.monotonic()
    while True:
        p=OUT/'extraction_progress.json'
        if p.exists() and load(p).get('finished'):break
        if time.monotonic()-started>14400:
            save(OUT/'finalization_status.json',{'status':'extraction_not_finished','note':'Finalization stopped after four hours; inspect extraction progress.'});return
        time.sleep(10)
    manifest=load(OUT/'manifest.json'); train=[r for r in manifest if r['split']=='train']
    old={r['id']:r for r in load(OUT/'cached_feature_rows.json')}
    costs=collections.defaultdict(list);buckets=collections.defaultdict(lambda:collections.defaultdict(list))
    for r in train:
        data=load(OUT/'extracted_features'/(r['id']+'.json'))
        events=data.get('events',[]) or old.get(r['id'],{}).get('events',[])
        n=r['size'][0]*r['size'][1];bucket='under_0.25MP' if n<250000 else ('0.25_to_1MP' if n<1000000 else 'over_1MP')
        for e in events:
            if e['status']=='completed':costs[e['operation']].append(e['ms']);buckets[bucket][e['operation']].append(e['ms'])
    # Repeat a small spread of training images to separate device noise from
    # the much larger image-to-image distribution. No need to rerun all images.
    ranked=sorted(train,key=lambda r:r['size'][0]*r['size'][1])
    representatives=[ranked[round(i*(len(ranked)-1)/11)] for i in range(12)]
    repeats=[]
    for r in representatives:
        for repeat in range(3):
            m=Measure()
            try:cpu_profile(Path(r['image']),m)
            except Exception:pass
            repeats.append({'id':r['id'],'repeat':repeat,'events':m.events})
    save(OUT/'cpu_repeatability.json',repeats)
    # OCR repetition uses three short-output training images, after the main
    # extraction process is finished to avoid GPU contention.
    candidates=[]
    for r in train:
        data=load(OUT/'extracted_features'/(r['id']+'.json'))
        chars=data['features'].get('ocr.quality',{}).get('character_count',0)
        if data['status']=='completed' and 1<=chars<=150:candidates.append(r)
    ocr_repeats=[]
    if candidates:
        import config
        config.OCR_AUTO_UNLOAD_TIMEOUT=86400
        from services import ocr_service as ocr
        import torch
        def sync():
            if torch.cuda.is_available():torch.cuda.synchronize()
        lm=Measure();lm.run('ocr.model_load',ocr.load_model)
        selected=sorted(candidates,key=lambda r:r['id'])[:3]
        # Warm-up is reported separately and excluded from repeated inference.
        warm=time.perf_counter();ocr.process_image(selected[0]['image'],'markdown',save_results=False,output_dir=str(OUT/'repeat_ocr'));sync()
        lm.events.append({'operation':'ocr.warmup','status':'completed','ms':(time.perf_counter()-warm)*1000})
        save(OUT/'repeat_model_lifecycle.json',lm.events)
        for r in selected:
            for repeat in range(3):
                m=Measure();sync()
                try:
                    m.run('ocr.inference_pipeline',lambda:(ocr.process_image(r['image'],'markdown',save_results=False,output_dir=str(OUT/'repeat_ocr')),sync()))
                except Exception:pass
                ocr_repeats.append({'id':r['id'],'repeat':repeat,'events':m.events})
        save(OUT/'ocr_repeatability.json',ocr_repeats)
    save(OUT/'cost_table_train.json',{'status':'measured_training_only','source':'selected train rows; operation-exclusive costs; no test/validation aggregation','operations':{k:stats(v) for k,v in sorted(costs.items())},'resolution_buckets':{b:{k:stats(v) for k,v in ops.items()} for b,ops in buckets.items()},'dependencies':'dependencies.json','repeatability_files':['cpu_repeatability.json','ocr_repeatability.json'],'model_lifecycle':'repeat_model_lifecycle.json','notes':['Use dependency closure minus completed path operations.','Model load/warmup paid once per lifecycle, never once per node.','GPU timing includes synchronization in project generation wrapper; pipeline includes service overhead.','Repeated OCR samples are short text only; do not treat this subset as the whole OCR cost distribution.']})
    report=load(OUT/'preparation_report.json');report['finalization']='finished_without_classifier_training'
    report['feature_extraction']=load(OUT/'extraction_progress.json')
    save(OUT/'preparation_report.json',report)
    partial=[{'id':r['id'],'image':r['image'],'reason':load(OUT/'extracted_features'/(r['id']+'.json')).get('error','some operation failed')} for r in manifest if load(OUT/'extracted_features'/(r['id']+'.json'))['status']!='completed']
    save(OUT/'feature_review_queue.json',partial)
    save(OUT/'finalization_status.json',{'status':'completed','classifier_trained':False,'feature_rows':len(manifest),'partial_rows':len(partial),'label_review_rows':147,'note':'Material extraction complete; label and missing-value review gates remain explicit.'})

if __name__=='__main__':
    with (OUT/'finalization.log').open('a',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):main()
