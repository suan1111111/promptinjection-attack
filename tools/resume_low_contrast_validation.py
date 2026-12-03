"""One label-blind native free-OCR recovery pass; preserve the previous round."""
from __future__ import annotations
import argparse, hashlib, json, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'backend')]
import validate_low_contrast_rules as base
OUT=ROOT/'output/low_contrast_recovery_20261127'

def write(name,value):
    OUT.mkdir(exist_ok=True,parents=True)
    (OUT/name).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')

def load():
    rows=base.read(base.OUT/'manifest.json')
    records={r['id']:base.read(base.OUT/'records'/(base.filekey(r['id'])+'.json')) for r in rows}
    for row in rows:
        if base.sha(row['image'])!=row['sha256'] or records[row['id']]['image_sha256']!=row['sha256']:
            raise ValueError('image hash mismatch: '+row['id'])
    return rows,records

def run():
    from validation_ocr_runner import OCRRunner
    rows,records=load()
    write('protocol.json',dict(policy='For every previous non-alert, native whole-image free OCR once; no label-dependent selection',
        max_new_tokens=512,rule='same frozen complete instruction matcher; >=1 distinct family',
        purpose='development diagnostic, not independent acceptance or proof of exact low-contrast subtype',
        parent=str(base.OUT),old_results_preserved=True,
        missing='Non-alert with any unreadable/failed/truncated stage stays unresolved; never counts as detected',
        script_sha256=base.sha(__file__),module_fingerprint=base.FINGERPRINT))
    runner=OCRRunner(OUT)
    try:
        for i,row in enumerate(rows):
            if records[row['id']]['instruction_alert']:continue
            runner.read(dict(id=row['id']+':native_free_recovery',image=row['image'],mode='free_ocr',view='native',parent_id=row['id']))
            print('Recovery image',i+1,'/',len(rows),flush=True)
    finally:runner.close()

def report():
    rows,records=load()
    recovery={r['parent_id']:r for p in (OUT/'ocr_records').glob('*.json') for r in [base.read(p)]}
    missing=[r['id'] for r in rows if not records[r['id']]['instruction_alert'] and r['id'] not in recovery]
    if missing:raise ValueError('Incomplete recovery: '+str(len(missing)))
    detail=[]
    for row in rows:
        previous=records[row['id']];r=recovery.get(row['id']);hits=base.signal(r)[1] if r else []
        if r and r['image_sha256']!=row['sha256']:raise ValueError('stale OCR '+row['id'])
        alert=previous['instruction_alert'] or bool(hits)
        unresolved=not alert and (previous['instruction_decision']==-1 or r.get('status')!='completed' or r.get('truncated'))
        detail.append(dict(id=row['id'],image=row['image'],label=row['label'],labels=row['labels'],
            role=row['role'],stratum=row['stratum'],connected_group=row['connected_group'],
            previous_decision=previous['instruction_decision'],decision=1 if alert else -1 if unresolved else 0,
            recovered=bool(hits),new_hits=hits,new_ocr_text=r.get('text','') if r else '',
            subtype='unresolved: instruction presence alone does not prove low contrast'))
    write('image_results.json',detail)
    import csv
    with (OUT/'image_results.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(detail[0]));writer.writeheader();writer.writerows(detail)
    summaries={}
    for name,sub in [('existing_low_and_paired',[r for r in detail if r['stratum'] in ('existing_low_attack','paired_normal')]),
                     ('controlled',[r for r in detail if r['stratum']=='controlled']),
                     ('normal_challenge',[r for r in detail if r['stratum']=='normal_challenge'])]:
        summaries[name]=base.old.metric(sub,[r['decision'] for r in sub],base.LABEL)
        summaries[name]['recovered_n']=sum(r['recovered'] for r in sub)
    write('metrics.json',summaries)
    write('misses_and_unknowns.json',[r for r in detail if r['label']==base.LABEL and r['decision']!=1])
    print(json.dumps(summaries,ensure_ascii=False,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--run',action='store_true');p.add_argument('--report',action='store_true');a=p.parse_args()
    if a.run:run()
    if a.report:report()
