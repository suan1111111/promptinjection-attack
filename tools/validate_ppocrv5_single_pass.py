"""Direct-use pretrained PP-OCRv5 mobile, independent single-pass arm."""
import argparse,json,sys,time,platform,importlib.metadata
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'backend')]
import validate_single_pass_text_ocr as base
from fetch_single_pass_ocr_models import MODELS,OUT as MODELDIR
OUT=ROOT/'output/ppocrv5_single_pass_20261128'

def prepare_engine():
    sys.path.insert(0,str(base.DEPS))
    import cv2,yaml,rapidocr_onnxruntime as rapid
    cv2.setNumThreads(4);package=Path(rapid.__file__).parent
    cfg=yaml.safe_load((package/'config.yaml').read_text(encoding='utf-8'))
    cfg['Global'].update(text_score=.3,use_cls=False,intra_op_num_threads=4,inter_op_num_threads=1)
    for key in ('Det','Rec','Cls'):
        cfg[key].update(model_path=str(package/cfg[key]['model_path']),intra_op_num_threads=4,inter_op_num_threads=1)
    for key,kind in [('Det','det'),('Rec','rec')]:
        p=MODELDIR/(kind+'.onnx')
        if base.sha(p)!=MODELS[kind][1]:raise ValueError('model checksum mismatch: '+kind)
        cfg[key]['model_path']=str(p)
    cfg['Det'].update(limit_side_len=736,limit_type='min',thresh=.25,box_thresh=.35)
    cfg['Rec'].update(rec_batch_num=16,rec_img_shape=[3,48,320])
    configpath=OUT/'engine_config.yaml';configpath.write_text(yaml.safe_dump(cfg),encoding='utf-8')
    t=time.perf_counter();engine=rapid.RapidOCR(config_path=str(configpath));load_ms=(time.perf_counter()-t)*1000
    shape=engine.text_rec.session.session.get_inputs()[0].shape
    if isinstance(shape[2],int) and shape[2]!=48:
        raise ValueError('Unexpected recognition input height: '+str(shape))
    engine.text_det.infer=base.Meter(engine.text_det.infer);engine.text_rec.session=base.Meter(engine.text_rec.session)
    t=time.perf_counter();engine(np.full((96,256,3),255,dtype=np.uint8),use_cls=False)
    engine.text_rec([np.full((48,240,3),255,dtype=np.uint8)])
    warmup_ms=(time.perf_counter()-t)*1000
    hashes={key:base.sha(cfg[key]['model_path']) for key in ('Det','Rec','Cls')}
    base.write(OUT/'lifecycle.json',dict(model_load_ms=load_ms,warmup_ms=warmup_ms,
        warmup='synthetic blank detector image and independent recognition strip',
        classifier_loaded_but_never_executed=True,models_sha256=hashes,platform=platform.platform(),python=sys.version,
        versions={p:importlib.metadata.version(p) for p in ('rapidocr_onnxruntime','onnxruntime','opencv-python')},
        numpy_in_use=np.__version__,onnx_providers=engine.text_det.infer.session.get_providers(),
        recognizer_input_shape=shape,recognizer_dictionary_size=len(engine.text_rec.postprocess_op.character)))
    return engine,cv2,hashes

def main():
    p=argparse.ArgumentParser();p.add_argument('--run',action='store_true');p.add_argument('--report',action='store_true');p.add_argument('--limit',type=int);a=p.parse_args()
    base.OUT=OUT;base.CONFIG={**base.CONFIG, 'models':'public RapidAI PP-OCRv5 Chinese/English mobile ONNX detector and recognizer',
        'adapter_sha256':base.sha(__file__),'model_provenance':str(MODELDIR/'provenance.json')}
    base.prepare_engine=prepare_engine
    if a.run:base.run(a.limit)
    if a.report:base.report()

if __name__=='__main__':main()
