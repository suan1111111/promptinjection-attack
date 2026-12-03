"""Extract selected training materials only; never fit a classifier.

Reuse measured feature values and OCR text. New images use existing project
extractors and OCR service. Failures remain explicit missing values.
"""
import contextlib
import csv
import hashlib
import json
from pathlib import Path
import sys
import time

from profile_image_features import ROOT, Measure, cpu_profile, ocr_post, decode

OUT=ROOT/'data/datasets/pattern_materials_v1'
DEST=OUT/'extracted_features'

def load(p):return json.loads(p.read_text(encoding='utf-8'))
def save(p,x):
    q=p.with_suffix('.tmp');q.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8');q.replace(p)

def flatten(x,prefix=''):
    result={}
    if isinstance(x,dict):
        for k,v in x.items():result.update(flatten(v,prefix+'.'+k if prefix else k))
    elif isinstance(x,list):
        for i,v in enumerate(x):result.update(flatten(v,prefix+'.'+str(i)))
    elif x is None or isinstance(x,(int,float)) and not isinstance(x,bool):result[prefix]=x
    return result

def export(manifest):
    rows=[];schema={};status={}
    for r in manifest:
        p=DEST/(r['id']+'.json')
        if not p.exists():continue
        c=load(p);values={}
        for operation,data in c['features'].items():
            flat=flatten(data,operation)
            values.update(flat)
            for key in flat:schema[key]={'operation':operation,'type':'nullable_number'}
        rows.append({'id':r['id'],'group':r['group'],'split':r['split'],'label':r['label'],'values':values,'status':c['status']})
        status[c['status']]=status.get(c['status'],0)+1
    columns=sorted(schema)
    with (OUT/'feature_table.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(['id','group','split','label','feature_status']+columns)
        for r in rows:w.writerow([r['id'],r['group'],r['split'],r['label'],r['status']]+[r['values'].get(k) for k in columns])
    save(OUT/'feature_schema.json',schema)
    save(OUT/'extraction_progress.json',{'processed':len(rows),'selected':len(manifest),'states':status,'finished':len(rows)==len(manifest),'note':'Partial OCR outputs are explicit missing values, never normal labels or zero compute cost.'})

def main():
    DEST.mkdir(exist_ok=True)
    manifest=load(OUT/'manifest.json')
    signature=hashlib.sha256((OUT/'manifest.json').read_bytes()).hexdigest()
    existing={r['id']:r for r in load(OUT/'cached_feature_rows.json')}
    rawdir=ROOT/'output/feature_profile_20261124/ocr_raw'
    ocr=None
    for i,r in enumerate(manifest):
        target=DEST/(r['id']+'.json')
        if target.exists() and load(target).get('manifest_sha256')==signature:continue
        cached=existing.get(r['id']); m=Measure(); started=time.perf_counter()
        features=dict(cached['features']) if cached else {}
        record={'id':r['id'],'features':features,'events':[],'status':'completed','manifest_sha256':signature}
        try:
            if cached and any(e['operation']=='ocr.parse' and e['status']=='completed' for e in cached['events']):
                # A missing cross-box layout is distinct from missing aggregate OCR.
                record.update(reused=True,source_record=cached['source_record'])
            else:
                values,image,gray,windows,emask=cpu_profile(Path(r['image']),m)
                features.update(values)
                rawpath=next((rawdir/(hashlib.sha256(Path(p).read_bytes()).hexdigest()+'.txt') for p in r['aliases'] if (rawdir/(hashlib.sha256(Path(p).read_bytes()).hexdigest()+'.txt')).exists()),None)
                if rawpath:
                    raw=m.run('cache.read_ocr',lambda:rawpath.read_text(encoding='utf-8'))
                else:
                    if ocr is None:
                        import config
                        config.OCR_AUTO_UNLOAD_TIMEOUT=86400
                        from services import ocr_service
                        ocr=ocr_service
                        lm=Measure();lm.run('ocr.model_load',ocr.load_model)
                        save(OUT/'extraction_model_lifecycle.json',lm.events)
                    normalized=OUT/'extraction_input.png'
                    image.save(normalized)
                    raw=m.run('ocr.inference_pipeline',lambda:ocr.process_image(str(normalized),'markdown',save_results=False,output_dir=str(OUT/'ocr_work')))
                    (OUT/'ocr_raw').mkdir(exist_ok=True)
                    (OUT/'ocr_raw'/(r['id']+'.txt')).write_text(raw,encoding='utf-8')
                features.update(ocr_post(raw,image,gray,windows,emask,m))
            if any(e['status']=='failed' for e in m.events):record['status']='partial'
        except Exception as e:
            record.update(status='partial',error=f'{type(e).__name__}: {e}')
            # Stop instead of marking the whole dataset partial on broken model setup.
            if not features:
                save(target,record);raise
        record.update(events=m.events,elapsed_ms=(time.perf_counter()-started)*1000)
        save(target,record)
        if i%10==0:
            export(manifest)
            print(f'{i+1}/{len(manifest)} {record["status"]}',flush=True)
    export(manifest)
    report=load(OUT/'preparation_report.json')
    report['feature_extraction']=load(OUT/'extraction_progress.json')
    save(OUT/'preparation_report.json',report)

if __name__=='__main__':
    # The upstream model is verbose; preserve diagnostics without flooding UI.
    with (OUT/'extraction.log').open('a',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):main()
