"""Fetch pinned public RapidOCR ONNX exports; verify the publisher's hashes."""
import hashlib,json,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'models/ocr_validation_ppocrv5_mobile'
MODELS={
 'det':('https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/det/ch_PP-OCRv5_det_mobile.onnx','4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae'),
 'rec':('https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/ch_PP-OCRv5_rec_mobile.onnx','5825fc7ebf84ae7a412be049820b4d86d77620f204a041697b0494669b1742c5')}
def main():
 OUT.mkdir(parents=True,exist_ok=True)
 for kind,(url,digest) in MODELS.items():
  target=OUT/(kind+'.onnx')
  if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest()==digest:continue
  print('Downloading',kind,flush=True)
  with urllib.request.urlopen(url,timeout=90) as response:data=response.read()
  actual=hashlib.sha256(data).hexdigest()
  if actual!=digest:raise ValueError('Publisher hash mismatch: '+kind+' '+actual)
  target.write_bytes(data);print(kind,len(data),'verified',flush=True)
 (OUT/'provenance.json').write_text(json.dumps(dict(models=MODELS,manifest='https://github.com/RapidAI/RapidOCR/blob/main/python/rapidocr/default_models.yaml'),indent=2),encoding='utf-8')
if __name__=='__main__':main()
