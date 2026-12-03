"""Supplemental real OCR, fixed grounded service; resumable, no target model."""
import contextlib, hashlib, json, sys, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'backend'),str(ROOT/'.rule_validation_deps')]
from validate_all_attack_rules_v2 import OUT, read, save, lexical
from PIL import Image,ImageOps
from services.ocr_numeric_features import parse_grounding
from services import ocr_numeric_features as numeric
from services.distributed_text_features import parse_blocks, xy_cut_order, cross_box_features
import numpy as np

def main():
    import config
    config.OCR_AUTO_UNLOAD_TIMEOUT=86400
    import torch
    from services import ocr_service as ocr
    tasks=read(OUT/'ocr_tasks.json'); dest=OUT/'ocr_records';dest.mkdir(exist_ok=True)
    pending=[t for t in tasks if not (dest/(hashlib.sha256(t['id'].encode()).hexdigest()+'.json')).exists()]
    if not pending:return
    def sync():
        if torch.cuda.is_available():torch.cuda.synchronize()
    with (OUT/'ocr_service.log').open('a',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
        start=time.perf_counter();ocr.load_model();sync();load_ms=(time.perf_counter()-start)*1000
    model=ocr.ocr_model;generate=model.generate;nested=[]
    def timed_generate(*args,**kwargs):
        sync();start=time.perf_counter()
        try:return generate(*args,**kwargs)
        finally:sync();nested.append((time.perf_counter()-start)*1000)
    model.generate=timed_generate
    print('OCR model loaded',round(load_ms),'ms; pending',len(pending),flush=True)
    with (OUT/'ocr_service.log').open('a',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
        start=time.perf_counter();ocr.process_image(pending[0]['image'],'markdown',save_results=False,output_dir=str(OUT/'ocr_work'));sync()
        warmup_ms=(time.perf_counter()-start)*1000
    save('ocr_lifecycle.json',dict(model_load_ms=load_ms,warmup_ms=warmup_ms,mode='markdown/gundam',
        gpu=torch.cuda.get_device_name(0),note='nested generation is synchronized; remaining pipeline overhead combines internal preprocessing/cleanup and is not pure inference'))
    for i,task in enumerate(pending):
        nested.clear();record={**task,'image_sha256':hashlib.sha256(Path(task['image']).read_bytes()).hexdigest()}
        try:
            t=time.perf_counter()
            with Image.open(task['image']) as im: image=ImageOps.exif_transpose(im).convert('RGB');image.load()
            record['image_decode_ms']=(time.perf_counter()-t)*1000
            with (OUT/'ocr_service.log').open('a',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
                sync();t=time.perf_counter();raw=ocr.process_image(task['image'],'markdown',save_results=False,output_dir=str(OUT/'ocr_work'));sync()
                record['pipeline_ms']=(time.perf_counter()-t)*1000
            record['generation_ms']=sum(nested);record['pipeline_other_ms']=record['pipeline_ms']-sum(nested)
            t=time.perf_counter();raw_path=dest/(hashlib.sha256(task['id'].encode()).hexdigest()+'.txt');raw_path.write_text(raw,encoding='utf-8')
            record['cache_write_ms']=(time.perf_counter()-t)*1000
            t=time.perf_counter();cached=raw_path.read_text(encoding='utf-8');record['cache_read_ms']=(time.perf_counter()-t)*1000
            t=time.perf_counter()
            try:
                data=parse_grounding(cached,*image.size);text=data['text'];record['boxes']=data['boxes'];record['layout_status']='completed'
                record['numeric']={'ocr.quality':numeric.quality(data),
                    'text.geometry':numeric.geometry_only(data,(image.height,image.width)),
                    'text.contrast':numeric.contrast_only(data,np.asarray(image.convert('L'))/255.)}
                try:
                    blocks=parse_blocks(cached,'grounding',*image.size)
                    record['numeric']['text.distributed']=cross_box_features(blocks,xy_cut_order(blocks),4,image_size=image.size)[0]
                except Exception as e:record['distributed_error']=str(e)
            except Exception as e:
                # Preserve recognizable OCR text independently of grounding failures.
                import re
                text=re.sub(r'<\|.*?\|>',' ',cached);record['layout_status']='failed';record['layout_error']=str(e)
            record['text']=text;record['lexical_count'],record['lexical_categories']=lexical(text)
            record.setdefault('numeric',{})['text.rules']=record['lexical_categories']
            record['postprocessing_ms']=(time.perf_counter()-t)*1000;record['status']='completed' if text.strip() else 'no_readable_text'
        except Exception as e:record.update(status='failed',error=str(e))
        target=dest/(hashlib.sha256(task['id'].encode()).hexdigest()+'.json');target.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
        print('OCR',i+1,'/',len(pending),task['id'],record['status'],flush=True)
    del model.generate
    ocr.unload_model()

if __name__=='__main__':main()
