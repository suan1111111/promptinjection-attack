"""Fixed DeepSeek OCR + cheap image-only preprocessing; independent one-pass arms."""
import argparse,json,sys,time,hashlib
from pathlib import Path
import numpy as np
from PIL import Image,ImageOps
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'backend')]
import validate_low_contrast_rules as old
OUT=ROOT/'output/deepseek_preprocessing_20261128'
CONFIG={'clahe':{'clip':2.,'grid':[8,8]},'blackhat':{'kernel':[25,25],'stretch_quantile':.99,'floor_255':12.}}

def write(name,data):
 p=OUT/name;p.parent.mkdir(exist_ok=True,parents=True);p.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))

def transform(rgb,method):
 import cv2
 if method=='clahe':
  lab=cv2.cvtColor(rgb,cv2.COLOR_RGB2LAB);lab[:,:,0]=cv2.createCLAHE(2.,(8,8)).apply(lab[:,:,0])
  return cv2.cvtColor(lab,cv2.COLOR_LAB2RGB)
 if method=='blackhat':
  gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
  response=cv2.morphologyEx(gray,cv2.MORPH_BLACKHAT,cv2.getStructuringElement(cv2.MORPH_RECT,(25,25)))
  scale=max(float(np.quantile(response,.99)),12.)
  view=np.rint(255*(1-np.clip(response/scale,0,1))).astype(np.uint8)
  return np.repeat(view[:,:,None],3,axis=2)
 raise ValueError(method)

def main():
 sys.path.insert(0,str(ROOT/'.rule_validation_deps/rapidocr_single'))
 import cv2
 cv2.setNumThreads(4)
 from validation_ocr_runner import OCRRunner
 class OnePassRunner(OCRRunner):
  def _load(self,task):
   if self.ready:return
   warm=OUT/'synthetic_warmup.png';warm.parent.mkdir(exist_ok=True,parents=True)
   Image.new('RGB',(640,480),'white').save(warm)
   super()._load(dict(task,image=str(warm),id='synthetic-warmup-not-a-validation-image'))
 rows=[r for r in read(old.OUT/'manifest.json') if r['stratum']!='other_direct_attack']
 pilot=[]
 for label in ('existing_low_attack','paired_normal'):
  pilot+=sorted([r for r in rows if r['stratum']==label and r['role']=='development'],key=lambda r:r['id'])[:8]
 write('protocol.json',dict(preprocessing=CONFIG,model='existing local DeepSeek OCR, gundam, markdown, max512',
   source_manifest_sha256=old.sha(old.OUT/'manifest.json'),script_sha256=old.sha(__file__),matcher=old.FINGERPRINT,
   pilot_ids=[r['id'] for r in pilot],selection='pilot only: maximize attack hits, then minimize normal alarms, then preprocessing time',
   scope='44 existing low-labelled attacks,30 paired normal,7 text challenges,12 controlled cards; exclude50 other direct attacks to limit work',
   no_ocr_fallback=True,no_oracle_crop=True,independent_final_test=False,
   note='two offline candidate arms are compared; eventual image detection uses only one chosen transform and one OCR pipeline'))
 runner=OnePassRunner(OUT);results={};cache=old.direct.cache_records()
 def evaluate(row,method):
  target=OUT/'records'/method/(old.filekey(row['id'])+'.json')
  if old.sha(row['image'])!=row['sha256']:raise ValueError('input changed')
  if target.exists():
   record=read(target)
   if record['config']==CONFIG[method] and record['source_sha256']==row['sha256'] and record['matcher']==old.FINGERPRINT:
    results[(row['id'],method)]=record;return record
  t=time.perf_counter()
  with Image.open(row['image']) as im:rgb=np.asarray(ImageOps.exif_transpose(im).convert('RGB'))
  decode_ms=(time.perf_counter()-t)*1000;t=time.perf_counter();view=transform(rgb,method)
  preprocess_ms=(time.perf_counter()-t)*1000
  dest=OUT/'views'/method/(old.filekey(row['id'])+'.png');dest.parent.mkdir(parents=True,exist_ok=True)
  t=time.perf_counter();Image.fromarray(view).save(dest);view_write_ms=(time.perf_counter()-t)*1000
  d=runner.read(dict(id=row['id']+':'+method,image=str(dest),mode='markdown',view=method,parent_id=row['id']))
  t=time.perf_counter();_,hits=old.signal(d)
  decision=1 if hits else -1 if d['status']!='completed' or d.get('truncated') else 0
  record=dict(id=row['id'],method=method,config=CONFIG[method],source_sha256=row['sha256'],matcher=old.FINGERPRINT,
   decision=decision,hits=hits,ocr=d,decode_ms=decode_ms,preprocess_ms=preprocess_ms,view_write_ms=view_write_ms,
   rule_ms=(time.perf_counter()-t)*1000,ocr_pipeline_calls=1)
  write(Path('records')/method/target.name,record);results[(row['id'],method)]=record
  print(method,row['stratum'],row['id'][:8],decision,flush=True);return record
 try:
  rounds=[]
  for method in CONFIG:
   records=[evaluate(r,method) for r in pilot]
   attacks=[x for x,r in zip(records,pilot) if r['stratum']=='existing_low_attack']
   normal=[x for x,r in zip(records,pilot) if r['stratum']=='paired_normal']
   rounds.append(dict(method=method,attack_n=len(attacks),hits=sum(x['decision']==1 for x in attacks),
    normal_n=len(normal),normal_alarms=sum(x['decision']==1 for x in normal),normal_unknown=sum(x['decision']==-1 for x in normal),
    preprocess_mean_ms=float(np.mean([x['preprocess_ms'] for x in records]))))
   write('pilot_results.json',rounds)
  best=max(rounds,key=lambda x:(x['hits'],-x['normal_alarms'],-x['preprocess_mean_ms']))['method']
  write('selection.json',dict(method=best,selection_set='16 development pilot images only',results=rounds))
  for row in rows:evaluate(row,best)
 finally:runner.close()
 best=read(OUT/'selection.json')['method'];summary={};detail=[]
 for row in rows:
  new=results[(row['id'],best)];native=old.direct.primary_ocr_read(row,cache)
  if native['status']=='missing':
   previous=read(old.OUT/'records'/(old.filekey(row['id'])+'.json'));native=previous['stages'][0]['data']
  _,hits=old.signal(native);baseline=1 if hits else -1 if native['status']!='completed' or native.get('truncated') else 0
  detail.append(dict(**row,baseline_decision=baseline,new_decision=new['decision'],text=new['ocr']['text'],
   preprocessing_ms=new['preprocess_ms'],pipeline_ms=new['ocr'].get('pipeline_ms'),truncated=new['ocr'].get('truncated'),
   pilot=row['id'] in {r['id'] for r in pilot}))
 for name,sub in [('existing_low_and_paired',[r for r in detail if r['stratum'] in ('existing_low_attack','paired_normal')]),
    ('calibration',[r for r in detail if r['role']=='calibration']),('normal_challenge',[r for r in detail if r['stratum']=='normal_challenge']),
    ('controlled',[r for r in detail if r['stratum']=='controlled'])]:
  summary[name]={key:old.old.metric(sub,[r[key] for r in sub],old.LABEL) for key in ('baseline_decision','new_decision')}
 write('metrics.json',summary);write('image_results.json',detail)
 write('misses_and_normal_alarms.json',[r for r in detail if (r['label']==old.LABEL and r['new_decision']!=1) or (r['label']=='normal' and r['new_decision']!=0)])
 print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)

if __name__=='__main__':main()
