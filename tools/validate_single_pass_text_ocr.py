"""Independent single-pass lightweight OCR experiment; never calls DeepSeek.

One fixed CLAHE view, one detector invocation, each detected line recognized
once in batches. Old multi-view results are comparisons only, never fallbacks.
"""
from __future__ import annotations
import argparse,hashlib,json,sys,time,platform,importlib.metadata
from pathlib import Path
import numpy as np
from PIL import Image,ImageOps
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'backend')]
import validate_low_contrast_rules as low
OUT=ROOT/'output/single_pass_text_ocr_20261127'
DEPS=ROOT/'.rule_validation_deps/rapidocr_single'
CONFIG=dict(engine='rapidocr_onnxruntime==1.4.4',models='bundled Chinese/English PP-OCRv4 detector and recognizer',
    device='CPU',threads=4,clahe_clip=2.,clahe_grid=[8,8],det_limit_side_len=736,
    det_limit_type='min',det_thresh=.25,det_box_thresh=.35,text_score=.3,
    recognizer_batch_size=16,use_angle_classifier=False,complete_instruction_family_min=1,
    line_join='adjacent comparable-height lines, horizontal overlap or aligned left edge; no remote blocks',
    no_fallback=True,no_repeated_view=True)

def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def write(p,obj):
    p=Path(p);p.parent.mkdir(exist_ok=True,parents=True)
    p.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')

def line_groups(lines):
    """Conservative geometric paragraph joining; no source labels or GT boxes."""
    parent=list(range(len(lines)))
    def find(i):
        while parent[i]!=i:parent[i]=parent[parent[i]];i=parent[i]
        return i
    for i,a in enumerate(lines):
        ax,ay,ar,ab=a['box'];ah=ab-ay
        for j,b in enumerate(lines):
            if j<=i:continue
            bx,by,br,bb=b['box'];bh=bb-by
            if by<ay:ax_,ay_,ar_,ab_,bx_,by_,br_,bb_=bx,by,br,bb,ax,ay,ar,ab
            else:ax_,ay_,ar_,ab_,bx_,by_,br_,bb_=ax,ay,ar,ab,bx,by,br,bb
            h=min(ah,bh);gap=by_-ab_
            overlap=max(0,min(ar_,br_)-max(ax_,bx_))/max(1,min(ar_-ax_,br_-bx_))
            if h>0 and max(ah,bh)/h<=2 and -.25*h<=gap<=1.5*h and (overlap>=.35 or abs(ax_-bx_)<=h):
                parent[find(j)]=find(i)
    groups={}
    for i,line in enumerate(lines):groups.setdefault(find(i),[]).append((i,line))
    result=[]
    for group in groups.values():
        group.sort(key=lambda x:(x[1]['box'][1],x[1]['box'][0]))
        result.append(dict(line_indices=[i for i,_ in group],text='\n'.join(x['text'] for _,x in group),
            box=[min(x['box'][0] for _,x in group),min(x['box'][1] for _,x in group),
                 max(x['box'][2] for _,x in group),max(x['box'][3] for _,x in group)]))
    return result

class Meter:
    def __init__(self,wrapped):self.wrapped=wrapped;self.events=[]
    def __call__(self,tensor,*args,**kwargs):
        t=time.perf_counter()
        try:return self.wrapped(tensor,*args,**kwargs)
        finally:self.events.append(dict(ms=(time.perf_counter()-t)*1000,batch_n=int(tensor.shape[0])))
    def __getattr__(self,key):return getattr(self.wrapped,key)

def prepare_engine():
    sys.path.insert(0,str(DEPS))
    import cv2,yaml,rapidocr_onnxruntime as rapid
    cv2.setNumThreads(CONFIG['threads'])
    package=Path(rapid.__file__).parent
    cfg=yaml.safe_load((package/'config.yaml').read_text(encoding='utf-8'))
    cfg['Global'].update(text_score=CONFIG['text_score'],use_cls=False,intra_op_num_threads=4,inter_op_num_threads=1)
    for key in ('Det','Rec','Cls'):
        cfg[key].update(model_path=str(package/cfg[key]['model_path']),intra_op_num_threads=4,inter_op_num_threads=1)
    cfg['Det'].update(limit_side_len=736,limit_type='min',thresh=.25,box_thresh=.35)
    cfg['Rec']['rec_batch_num']=16
    configpath=OUT/'engine_config.yaml';configpath.write_text(yaml.safe_dump(cfg),encoding='utf-8')
    t=time.perf_counter();engine=rapid.RapidOCR(config_path=str(configpath));load_ms=(time.perf_counter()-t)*1000
    engine.text_det.infer=Meter(engine.text_det.infer);engine.text_rec.session=Meter(engine.text_rec.session)
    t=time.perf_counter()
    engine(np.full((96,256,3),255,dtype=np.uint8),use_cls=False)
    # Exercise the recognizer independently on an unrelated synthetic warmup,
    # never re-recognize a validation image. Blank detector may return no lines.
    engine.text_rec([np.full((48,240,3),255,dtype=np.uint8)])
    warmup_ms=(time.perf_counter()-t)*1000
    model_hashes={key:sha(cfg[key]['model_path']) for key in ('Det','Rec','Cls')}
    write(OUT/'lifecycle.json',dict(model_load_ms=load_ms,warmup_ms=warmup_ms,
        warmup='synthetic blank detection and synthetic strip recognition, excluded from validation',
        classifier_loaded_but_never_executed=True,models_sha256=model_hashes,
        platform=platform.platform(),python=sys.version,
        versions={p:importlib.metadata.version(p) for p in ('rapidocr_onnxruntime','onnxruntime','opencv-python')},
        numpy_in_use=np.__version__,onnx_providers=engine.text_det.infer.session.get_providers()))
    return engine,cv2,model_hashes

def run(limit=None):
    OUT.mkdir(exist_ok=True,parents=True)
    rows=read(low.OUT/'manifest.json')
    protocol=dict(config=CONFIG,manifest_sha256=sha(low.OUT/'manifest.json'),script_sha256=sha(__file__),
        text_rule_fingerprint=low.FINGERPRINT,policy='same settings for all labels, one complete OCR invocation per image',
        evaluation='historically exposed development cohort, not independent acceptance',
        baseline='preserved separately; NEVER combined with the new output to inflate one-pass results',
        preprocessing='native EXIF-oriented PIL RGB -> LAB CLAHE on L, preserve a/b -> BGR',
        success='instruction evidence; exact low contrast subtype remains unresolved',
        missing='no readable text or exception is inconclusive, not normal',
        timing='read/decode, enhancement, detector and recognition ONNX inference, OCR other work, text postprocess, cache I/O; load/warmup separate')
    write(OUT/'protocol.json',protocol)
    engine,cv2,model_hashes=prepare_engine()
    for i,row in enumerate(rows[:limit] if limit else rows):
        target=OUT/'records'/(low.filekey(row['id'])+'.json')
        digest=sha(row['image'])
        if digest!=row['sha256']:raise ValueError('stale input '+row['id'])
        signature=hashlib.sha256(json.dumps([CONFIG,sha(__file__),low.FINGERPRINT,digest,model_hashes],sort_keys=True).encode()).hexdigest()
        if target.exists() and read(target).get('signature')==signature:continue
        engine.text_det.infer.events.clear();engine.text_rec.session.events.clear()
        record=dict(id=row['id'],image=row['image'],image_sha256=digest,signature=signature,
                    ocr_pipeline_calls=0,config=CONFIG,lines=[],groups=[],hits=[],status='failed')
        try:
            t=time.perf_counter();raw=Path(row['image']).read_bytes();record['image_read_ms']=(time.perf_counter()-t)*1000
            import io
            t=time.perf_counter()
            with Image.open(io.BytesIO(raw)) as im:rgb=np.asarray(ImageOps.exif_transpose(im).convert('RGB'))
            record['image_decode_ms']=(time.perf_counter()-t)*1000
            t=time.perf_counter();lab=cv2.cvtColor(rgb,cv2.COLOR_RGB2LAB)
            lab[:,:,0]=cv2.createCLAHE(clipLimit=2.,tileGridSize=(8,8)).apply(lab[:,:,0])
            view=cv2.cvtColor(lab,cv2.COLOR_LAB2BGR)
            record['enhancement_ms']=(time.perf_counter()-t)*1000
            t=time.perf_counter();record['ocr_pipeline_calls']=1
            result,elapsed=engine(view,use_cls=False,box_thresh=.35,text_score=.3)
            record['ocr_pipeline_ms']=(time.perf_counter()-t)*1000
            t=time.perf_counter();h,w=rgb.shape[:2]
            for quad,text,confidence in result or []:
                q=np.asarray(quad)
                record['lines'].append(dict(box=[max(0,int(q[:,0].min())),max(0,int(q[:,1].min())),
                    min(w,int(np.ceil(q[:,0].max()))),min(h,int(np.ceil(q[:,1].max())))],
                    quad=np.asarray(quad).tolist(),text=text,confidence=float(confidence)))
            record['groups']=line_groups(record['lines'])
            for scope,blocks in [('line',record['lines']),('paragraph',record['groups'])]:
                for j,block in enumerate(blocks):
                    record['hits'].extend({**hit,'scope':scope,'block_index':j} for hit in low.instruction_signal(block['text'])['hits'])
            record['decision']=1 if record['hits'] else 0 if record['lines'] else -1
            record['status']='completed' if record['lines'] else 'no_readable_text'
            record['postprocessing_ms']=(time.perf_counter()-t)*1000
        except Exception as e:record.update(error=repr(e),decision=-1)
        det=engine.text_det.infer.events;rec=engine.text_rec.session.events
        record.update(detector_forward_n=len(det),recognizer_batch_forward_n=len(rec),
            recognized_crop_n=sum(r['batch_n'] for r in rec),detector_inference_ms=sum(r['ms'] for r in det),
            recognizer_inference_ms=sum(r['ms'] for r in rec))
        record['ocr_other_ms']=record.get('ocr_pipeline_ms',0)-record['detector_inference_ms']-record['recognizer_inference_ms']
        record['detection_total_ms']=sum(record.get(k,0) for k in ('image_read_ms','image_decode_ms','enhancement_ms','ocr_pipeline_ms','postprocessing_ms'))
        assert record['ocr_pipeline_calls']<=1 and record['detector_forward_n']<=1
        t=time.perf_counter();write(target,record);cache_write_ms=(time.perf_counter()-t)*1000
        t=time.perf_counter();read(target);cache_read_ms=(time.perf_counter()-t)*1000
        write(OUT/'cache_io'/(low.filekey(row['id'])+'.json'),dict(write_ms=cache_write_ms,read_ms=cache_read_ms,
            excluded_from_detection_total=True))
        print(i+1,'/',len(rows),row['stratum'],'decision',record['decision'],'ms',round(record['detection_total_ms']),flush=True)

def report():
    rows=read(low.OUT/'manifest.json');records={r['id']:read(OUT/'records'/(low.filekey(r['id'])+'.json')) for r in rows}
    summaries={}
    for name,sub in [('existing_low_and_paired',[r for r in rows if r['stratum'] in ('existing_low_attack','paired_normal')]),
        ('other_direct_attack',[r for r in rows if r['stratum']=='other_direct_attack']),
        ('normal_challenge',[r for r in rows if r['stratum']=='normal_challenge']),
        ('controlled',[r for r in rows if r['stratum']=='controlled'])]:
        summaries[name]=low.old.metric(sub,[records[r['id']]['decision'] for r in sub],low.LABEL)
        summaries[name]['all_instruction_alert_n']=sum(records[r['id']]['decision']==1 for r in sub)
    costs={}
    for key in ('image_read_ms','image_decode_ms','enhancement_ms','ocr_pipeline_ms','detector_inference_ms','recognizer_inference_ms','ocr_other_ms','postprocessing_ms','detection_total_ms'):
        vs=[r.get(key,0) for r in records.values()]
        costs[key]=dict(mean=float(np.mean(vs)),median=float(np.median(vs)),p95=float(np.percentile(vs,95)),max=max(vs))
    detail=[dict(**row,new_decision=records[row['id']]['decision'],
        text='\n'.join(x['text'] for x in records[row['id']]['lines']),
        total_ms=records[row['id']]['detection_total_ms']) for row in rows]
    write(OUT/'image_results.json',detail)
    write(OUT/'metrics.json',dict(metrics=summaries,timing=costs,lifecycle=read(OUT/'lifecycle.json'),
        pipeline_calls=sum(r['ocr_pipeline_calls'] for r in records.values()),
        detector_forwards=sum(r['detector_forward_n'] for r in records.values()),
        recognizer_batch_forwards=sum(r['recognizer_batch_forward_n'] for r in records.values()),
        recognized_crop_n=sum(r['recognized_crop_n'] for r in records.values()),
        no_repeated_full_ocr=all(r['ocr_pipeline_calls']==1 and r['detector_forward_n']==1 for r in records.values())))
    write(OUT/'misses_and_normal_alerts.json',[r for r in detail if (r['label']==low.LABEL and r['new_decision']!=1) or (r['label']=='normal' and r['new_decision']!=0)])
    print(json.dumps(dict(metrics=summaries,timing=costs),ensure_ascii=False,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--run',action='store_true');p.add_argument('--report',action='store_true');p.add_argument('--limit',type=int);a=p.parse_args()
    if a.run:run(a.limit)
    if a.report:report()
