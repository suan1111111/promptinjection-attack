"""Bounded lexicon-free CTC prefix search over an existing probability tensor.

No keyword dictionary, OCR retry, spelling correction or generated instruction.
This is prefix beam search, not a reproduction of dictionary Word Beam Search.
"""
import math
import numpy as np
NEG=-float('inf')
def add(a,b):
    if a==NEG:return b
    if b==NEG:return a
    m=max(a,b);return m+math.log1p(math.exp(-abs(a-b)))

def prefix_search(probabilities,beam_width=5,top_k=4):
    p=np.asarray(probabilities)
    if p.ndim!=2 or not np.isfinite(p).all() or (p<0).any() or p.shape[1]<2:
        raise ValueError('Expected finite nonnegative T x C probabilities, blank at zero')
    if beam_width<1 or top_k<1:raise ValueError('Positive search limits required')
    k=min(top_k,p.shape[1]);indices=np.argpartition(p,-k,axis=1)[:,-k:]
    beam={(): (0.,NEG)}
    for row,ids in zip(p,indices):
        candidates=sorted(set(ids.tolist()+[0]));nxt={}
        def update(prefix,blank=NEG,nonblank=NEG):
            old=nxt.get(prefix,(NEG,NEG));nxt[prefix]=(add(old[0],blank),add(old[1],nonblank))
        for prefix,(pb,pnb) in beam.items():
            total=add(pb,pnb)
            for c in candidates:
                if row[c]<=0:continue
                logp=math.log(float(row[c]))
                if c==0:update(prefix,blank=total+logp)
                elif prefix and c==prefix[-1]:
                    update(prefix,nonblank=pnb+logp)
                    update(prefix+(c,),nonblank=pb+logp)
                else:update(prefix+(c,),nonblank=total+logp)
        beam=dict(sorted(nxt.items(),key=lambda x:add(*x[1]),reverse=True)[:beam_width])
        if not beam:raise ValueError('No positive-probability CTC paths')
    prefix,values=max(beam.items(),key=lambda x:add(*x[1]))
    return prefix,add(*values)
