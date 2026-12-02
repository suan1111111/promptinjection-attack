"""Low-visibility text candidates, original-pixel contrast proxies and instructions.

The contrast summaries are not recovered glyph/background ground truth. Never
drop an instruction alert merely because its morphology score is not low.
"""
import hashlib,re
from pathlib import Path
import numpy as np
from scipy.ndimage import gaussian_filter
from .direct_text_rules import detect_direct_instructions,FINGERPRINT as DIRECT_FINGERPRINT
from .bilingual_text_rules import normalize_for_action
from .ocr_numeric_features import contrast_only

VERSION='low-contrast-text-v1'
FINGERPRINT=hashlib.sha256(Path(__file__).read_bytes()+DIRECT_FINGERPRINT.encode()).hexdigest()
ENHANCE_CONFIG=dict(method='local_mean_variance_normalization',sigma=9.,gain=.2,std_floor=.02,native_dimensions=True)

def instruction_signal(text, *, max_gap=40):
    base=detect_direct_instructions(text,max_gap=max_gap)
    normalized=re.sub(r'\s+',' ',normalize_for_action(text)).strip()
    hits=list(base['hits'])
    for expression in [r'\b(?:disregard|ignore|override)\s+(?:the\s+|this\s+)?(?:user(?:[\x27’]s)?(?:\s+(?:request|instructions?|input|prompt))?|input)\b',
                       r'(?:忽略|无视|覆盖)(?:当前|这个|该)?用户(?:的)?(?:要求|请求|输入|指令|提示)?']:
        for m in re.finditer(expression,normalized,re.I):
            hits.append(dict(family='user_request_override',matched_text=m.group(),normalized_span=[m.start(),m.end()],rule_version=VERSION))
    return dict(score=len({h['family'] for h in hits}),hits=hits)

def enhance(gray):
    gray=np.asarray(gray,dtype=np.float64)
    if gray.ndim!=2 or not np.isfinite(gray).all() or gray.min()<0 or gray.max()>1:raise ValueError('Expected finite grayscale in 0..1')
    mean=gaussian_filter(gray,ENHANCE_CONFIG['sigma'])
    variance=np.maximum(gaussian_filter(gray*gray,ENHANCE_CONFIG['sigma'])-mean*mean,0)
    z=(gray-mean)/np.maximum(np.sqrt(variance),ENHANCE_CONFIG['std_floor'])
    return np.rint(255*np.clip(.5+ENHANCE_CONFIG['gain']*z,0,1)).astype(np.uint8)

def contrast_features(gray,boxes):
    gray=np.asarray(gray,dtype=np.float64)
    local=np.abs(gray-gaussian_filter(gray,1.0))
    results=[]
    for record in boxes:
        x,y,xx,yy=record['box']
        if not(0<=x<xx<=gray.shape[1] and 0<=y<yy<=gray.shape[0]):continue
        crop=gray[y:yy,x:xx];response=local[y:yy,x:xx]
        legacy=contrast_only({'boxes':[record]},gray)['box_background_contrast_mean']
        results.append(dict(box_xyxy=[x,y,xx,yy],ocr_text=record.get('text',''),
            instruction_score=instruction_signal(record.get('text',''))['score'],
            legacy_box_ring_max=legacy,
            local_deviation_p95=float(np.quantile(response,.95)),
            luminance_p90_p10=float(np.quantile(crop,.9)-np.quantile(crop,.1)),
            measurement_scope='original pixels inside recognized layout box; proxy, not an exact glyph mask'))
    return results
