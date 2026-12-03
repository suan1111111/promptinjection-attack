"""One PP-OCRv5 pass, lexicon-free CTC prefix decoding; preserve other arms."""
import argparse,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
import validate_ppocrv5_single_pass as v5
import validate_single_pass_text_ocr as base
from ctc_prefix_decode import prefix_search
OUT=ROOT/'output/ppocrv5_prefix_single_pass_20261128'

class PrefixDecoder:
    def __init__(self,original):self.original=original;self.character=original.character;self.audit=[]
    def __call__(self,preds,return_word_box=False,**kwargs):
        if return_word_box:raise ValueError('Word alignment not available for prefix decoder')
        greedy=self.original(preds,False,**kwargs);result=[]
        for matrix,(text,confidence) in zip(preds,greedy):
            t=time.perf_counter();prefix,logp=prefix_search(matrix,5,4)
            decoded=''.join(self.character[i] for i in prefix)
            self.audit.append(dict(greedy=text,prefix=decoded,greedy_confidence=confidence,
                prefix_log_probability=logp,decode_ms=(time.perf_counter()-t)*1000))
            # Keep the exact same visual-quality acceptance gate as the greedy
            # arm; this score is NOT advertised as a calibrated beam posterior.
            result.append((decoded,confidence))
        return result

def prepare_engine():
    v5.OUT=OUT;engine,cv2,hashes=v5.prepare_engine()
    engine.text_rec.postprocess_op=PrefixDecoder(engine.text_rec.postprocess_op)
    global DECODER
    DECODER=engine.text_rec.postprocess_op
    return engine,cv2,hashes

def main():
    p=argparse.ArgumentParser();p.add_argument('--run',action='store_true');p.add_argument('--report',action='store_true');a=p.parse_args()
    base.OUT=OUT;base.CONFIG={**base.CONFIG,'models':'public RapidAI PP-OCRv5 mobile ONNX detector and recognizer',
        'adapter_sha256':base.sha(__file__),'engine_adapter_sha256':base.sha(v5.__file__),
        'decoder_sha256':base.sha(ROOT/'tools/ctc_prefix_decode.py'),
        'decoding':'lexicon-free prefix beam width5 top4+blank per timestep; no language model',
        'confidence_gate':'same greedy visual-quality score, not beam posterior',
        'no_attack_vocabulary':True}
    base.prepare_engine=prepare_engine
    if a.run:
        base.run()
        base.write(OUT/'decode_audit.json',DECODER.audit)
    if a.report:base.report()

if __name__=='__main__':main()
