"""Refresh only lexical/layout features from cached OCR, preserving old materials."""
import csv
import hashlib
import json
from pathlib import Path
import sys
import time
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from services.bilingual_text_rules import VERSION,RULE_FINGERPRINT
from services.text_rule_features import extract_text_rules
from services.ocr_numeric_features import parse_grounding
from services.distributed_text_features import parse_blocks,xy_cut_order,cross_box_features

def main():
    data=ROOT/'data/datasets/pattern_materials_v1';out=ROOT/'output/text_rules_v2_refresh'
    (out/'records').mkdir(parents=True,exist_ok=True)
    manifest=json.loads((data/'manifest.json').read_text(encoding='utf-8'));records={};durations={};states={}
    for r in manifest:
        raw=data/'ocr_raw'/(r['id']+'.txt')
        if not raw.exists():
            hashes={r['sha256']}
            old=data/'extracted_features'/(r['id']+'.json')
            if old.exists():
                source=json.loads(old.read_text(encoding='utf-8')).get('source_record')
                if source:hashes.add(Path(source).stem)
            for h in hashes:
                p=ROOT/'output/feature_profile_20261124/ocr_raw'/(h+'.txt')
                if p.exists():raw=p;break
        rec={'id':r['id'],'split':r['split'],'version':VERSION,'fingerprint':RULE_FINGERPRINT,'features':{},'status':'missing_raw_ocr'}
        if raw.exists():
            rec['raw_source']=str(raw)
            try:
                text=raw.read_text(encoding='utf-8');parsed=parse_grounding(text,*r['size'])
                start=time.perf_counter();rec['features']['text.rules']=extract_text_rules(parsed['text'])
                rec['text_rule_ms']=(time.perf_counter()-start)*1000
                if r['split']=='train':durations.setdefault('text.rules',[]).append(rec['text_rule_ms'])
                rec['status']='rules_completed_layout_unavailable'
                blocks=parse_blocks(text,'grounding',*r['size']);order=xy_cut_order(blocks)
                start=time.perf_counter();values,evidence=cross_box_features(blocks,order,4,image_size=tuple(r['size']))
                rec['distributed_ms']=(time.perf_counter()-start)*1000
                if r['split']=='train':durations.setdefault('text.distributed',[]).append(rec['distributed_ms'])
                rec['features']['text.distributed']=values;rec['status']='completed'
            except Exception as e:
                rec['error']=f'{type(e).__name__}: {e}'
                if not rec['features']:rec['status']='invalid_grounding'
        records[r['id']]=rec;states[rec['status']]=states.get(rec['status'],0)+1
        (out/'records'/(r['id']+'.json')).write_text(json.dumps(rec,ensure_ascii=False,indent=2),encoding='utf-8')
    with (data/'feature_table.csv').open(encoding='utf-8-sig',newline='') as f:
        oldrows=list(csv.DictReader(f));oldfields=list(oldrows[0])
    affected={k for k in oldfields if k.startswith(('text.rules.','text.distributed.'))}
    newfields=sorted({op+'.'+k for rec in records.values() for op,values in rec['features'].items() for k in values})
    fields=[k for k in oldfields if k not in affected]+newfields+['text_rules_version','text_refresh_status']
    with (out/'feature_table.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
        for row in oldrows:
            rec=records[row['id']];updated={k:v for k,v in row.items() if k not in affected}
            for op,values in rec['features'].items():updated.update({op+'.'+k:v for k,v in values.items()})
            updated.update(text_rules_version=VERSION,text_refresh_status=rec['status']);writer.writerow(updated)
    summary={'version':VERSION,'fingerprint':RULE_FINGERPRINT,'rows':len(records),'states':states,'ocr_model_calls':0,'classifier_training_executed':False,'old_materials_overwritten':False,'cost_scope':'train-only local lexical/layout computation; single pass, no OCR acquisition cost included','costs':{op:{'n':len(v),'median_ms':float(np.median(v)),'p95_ms':float(np.percentile(v,95))} for op,v in durations.items()}}
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(summary,ensure_ascii=False))

if __name__=='__main__':main()
