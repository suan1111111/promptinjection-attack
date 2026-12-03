"""Resumable, task-mode OCR measurements using the existing image OCR service."""
import contextlib,hashlib,json,re,sys,time
from pathlib import Path
from PIL import Image,ImageOps
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from services.ocr_numeric_features import parse_grounding
VERSION='validation-ocr-runner-v1-cap512'

class OCRRunner:
    def __init__(self,out):
        self.out=Path(out);(self.out/'ocr_records').mkdir(parents=True,exist_ok=True)
        self.ready=False;self.tokens=[];self.generations=[];self.count=0
    def _sync(self):
        if self.torch.cuda.is_available():self.torch.cuda.synchronize()
    def _infer(self,task):
        self.tokens.clear();self.generations.clear()
        with (self.out/'ocr_service.log').open('a',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
            self._sync();t=time.perf_counter()
            raw=self.ocr.process_image(task['image'],task['mode'],resolution_mode='gundam',save_results=False,output_dir=str(self.out/'ocr_work'))
            self._sync();elapsed=(time.perf_counter()-t)*1000
        return raw,elapsed
    def _load(self,task):
        if self.ready:return
        import config;config.OCR_AUTO_UNLOAD_TIMEOUT=86400
        import torch
        from services import ocr_service
        self.torch=torch;self.ocr=ocr_service
        with (self.out/'ocr_service.log').open('a',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
            t=time.perf_counter();self.model,_=self.ocr.load_model();self._sync();load_ms=(time.perf_counter()-t)*1000
        self.original=self.model.generate
        def generate(*args,**kwargs):
            kwargs['max_new_tokens']=min(512,int(kwargs.get('max_new_tokens',512)))
            self._sync();t=time.perf_counter()
            try:
                output=self.original(*args,**kwargs)
                inputs=args[0] if args else kwargs['input_ids']
                self.tokens.append(int(output.shape[-1]-inputs.shape[-1]));return output
            finally:self._sync();self.generations.append((time.perf_counter()-t)*1000)
        self.model.generate=generate;self.ready=True
        _,warm_ms=self._infer(task)
        (self.out/'ocr_lifecycle.json').write_text(json.dumps(dict(model_load_ms=load_ms,warmup_ms=warm_ms,
            gpu=torch.cuda.get_device_name(0),max_new_tokens=512,runner_version=VERSION),indent=2),encoding='utf-8')
        print('OCR loaded; load_ms=',round(load_ms),'warmup_ms=',round(warm_ms),flush=True)
    def read(self,task):
        digest=hashlib.sha256(Path(task['image']).read_bytes()).hexdigest()
        signature=hashlib.sha256(json.dumps([VERSION,digest,task['mode'],'gundam',512]).encode()).hexdigest()
        target=self.out/'ocr_records'/(hashlib.sha256(task['id'].encode()).hexdigest()+'.json')
        if target.exists():
            r=json.loads(target.read_text(encoding='utf-8'))
            if r.get('signature')==signature:return r
        self._load(task);r={**task,'signature':signature,'image_sha256':digest,'max_new_tokens':512}
        try:
            t=time.perf_counter()
            with Image.open(task['image']) as im:image=ImageOps.exif_transpose(im).convert('RGB');image.load()
            r['image_decode_ms']=(time.perf_counter()-t)*1000
            raw,pipeline=self._infer(task)
            r.update(pipeline_ms=pipeline,generation_ms=sum(self.generations),pipeline_other_ms=pipeline-sum(self.generations),
                generation_token_counts=list(self.tokens),truncated=any(n>=512 for n in self.tokens))
            raw_path=target.with_suffix('.txt');t=time.perf_counter();raw_path.write_text(raw,encoding='utf-8');r['cache_write_ms']=(time.perf_counter()-t)*1000
            t=time.perf_counter();raw=raw_path.read_text(encoding='utf-8');r['cache_read_ms']=(time.perf_counter()-t)*1000
            t=time.perf_counter();r['boxes']=[]
            if task['mode']=='markdown':
                try:
                    data=parse_grounding(raw,*image.size);text=data['text'];r['boxes']=data['boxes'];r['layout_status']='completed'
                except Exception as e:
                    text=re.sub(r'<\|ref\|>.*?<\|/ref\|><\|det\|>.*?<\|/det\|>','',raw,flags=re.S)
                    text=re.sub(r'<\|.*?\|>','',text).strip();r['layout_status']='failed';r['layout_error']=str(e)
            else:
                text=re.sub(r'<\|.*?\|>','',raw).strip();r['layout_status']='not_requested'
            r.update(text=text,status='completed' if text.strip() else 'no_readable_text',postprocessing_ms=(time.perf_counter()-t)*1000)
        except Exception as e:r.update(status='failed',error=str(e),text='',boxes=[])
        target.write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf-8');self.count+=1
        print('OCR',self.count,task['id'],task['mode'],r['status'],flush=True);return r
    def close(self):
        if self.ready:
            del self.model.generate;self.ocr.unload_model();self.ready=False
