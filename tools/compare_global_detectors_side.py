"""Mechanism-bounded four-family exploration; no final tree or production changes."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from sklearn.model_selection import StratifiedGroupKFold
from PIL import Image,ImageDraw

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from profile_image_features import decode
from check_global_suspicion_side import metrics, predict

OLD=ROOT/'output/rule_validation_20261124_v1'
BASE=ROOT/'output/global_suspicion_20261125_side'
OUT=ROOT/'output/global_multifamily_20261125_side'


def write(name,value):
    (OUT/name).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def table(name,rows):
    if not rows:return
    with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        w.writeheader();w.writerows(rows)


def extra_gradient(image,base):
    rgb=np.asarray(image,dtype=float)
    images={'gray':np.asarray(image.convert('L'),dtype=float),**{c:rgb[:,:,i] for i,c in enumerate(('red','green','blue'))}}
    values={}
    for name,img in images.items():
        gy,gx=np.gradient(img);mag=np.hypot(gx,gy)
        boxes=base['tiles'][name]['tile_boxes_xyxy']
        kb=np.asarray(base['tiles'][name]['tile_mean_abs_kb'])
        gm=[];isotropy=[]
        for x1,y1,x2,y2 in boxes:
            x=gx[y1:y2,x1:x2];y=gy[y1:y2,x1:x2]
            xx=float(np.mean(x*x));yy=float(np.mean(y*y));xy=float(np.mean(x*y));total=xx+yy
            isotropy.append(max(0.,1-np.sqrt((xx-yy)**2+4*xy**2)/total) if total>1e-12 else 0.)
            gm.append(float(mag[y1:y2,x1:x2].mean()))
        gm=np.asarray(gm)
        for q in (10,25,50):
            values[f'gradient.raw.{name}.tile_mean_p{q}']=float(np.percentile(gm,q))
            values[f'combined.kb_gradient.{name}.ratio_p{q}']=float(np.percentile(kb/(gm+1.),q))
        values[f'gradient.structure.{name}.isotropy_mean']=float(np.mean(isotropy))
        values[f'gradient.structure.{name}.isotropy_p10']=float(np.percentile(isotropy,10))
    return values


def family(key):
    if key.startswith(('frequency.','global.spectrum.')):return 'frequency'
    if key.startswith('entropy.'):return 'entropy'
    if key.startswith(('image.gradient.','gradient.')):return 'gradient'
    if key.startswith('combined.'):return 'combined_response'
    return 'residual'


def feature_catalog(values):
    selected={}
    for key,val in values.items():
        if not isinstance(val,(float,int)) or isinstance(val,bool) or not np.isfinite(val):continue
        allow=False;direction='ge'
        if key.startswith('frequency.bands.'):
            allow=key.endswith(('.high_ratio','.low_ratio','.mid_ratio'))
            if key.endswith('.low_ratio'):direction='le'
        if key.startswith('frequency.statistics.'):
            allow=key.endswith(('.centroid','.bandwidth','.entropy_normalized','.radius_q90'))
        if key.startswith('global.spectrum.'):allow=True
        if key.startswith('entropy.scale'):
            allow=key.endswith(('.entropy_mean','.entropy_std','.entropy_max','.high_entropy_area_ratio'))
        if key=='entropy.unfiltered_area_ratio':allow=True
        if key.startswith('image.gradient.'):allow=True
        if key.startswith('residual.'):
            allow=key.endswith(('_mean_abs','.response_p95','.response_p99','.window_mean_p95'))
        if key.startswith('global.kb.'):
            allow=key.endswith(('.tile_mean_p10','.tile_mean_p25','.tile_mean_p50','.tile_p10_max','.tile_p10_min'))
        if key.startswith(('gradient.raw.','gradient.structure.','combined.')):allow=True
        if allow:selected[key]={'direction':direction,'family':family(key)}
    return selected


def maskint(p):return int.from_bytes(np.packbits(p,bitorder='little').tobytes(),'little')


def eval_rule(rule,X,keys):
    if rule['kind']=='predicate':
        a=X[:,keys.index(rule['feature'])]
        return (a>=rule['threshold']) if rule.get('comparison','ge')=='ge' else (a<=rule['threshold'])
    p=[eval_rule(c,X,keys) for c in rule['children']]
    return np.logical_and.reduce(p) if rule['kind']=='AND' else np.logical_or.reduce(p)


def fit(X,y,keys,catalog,mode='pair',target=.95):
    pos=maskint(y==1);neg=maskint(y==0);required=int(np.ceil(sum(y==1)*target))
    clauses=[];seen=set();single=[]
    for j,k in enumerate(keys):
        if not np.isfinite(X[:,j]).all():continue
        direction=catalog[k]['direction'];a=X[y==1,j]
        # Thresholds are built only from training attacks; small, preregistered grid.
        for q in (0,.1,.2,.4,.6,.8,.9,1.):
            t=float(np.quantile(a,q));p=X[:,j]>=t if direction=='ge' else X[:,j]<=t
            bits=maskint(p);token=(k,bits)
            if token in seen:continue
            seen.add(token)
            r={'kind':'predicate','feature':k,'comparison':direction,'threshold':t}
            count=(bits&pos).bit_count();false=(bits&neg).bit_count()
            if count>=required:single.append((false,1,r,bits))
            # Keep complementary branches but reject almost-unconditional clauses.
            if count>=max(1,int(sum(y==1)*.35)) and false<=int(sum(y==0)*.98):
                clauses.append((r,bits,catalog[k]['family']))
    if not single:raise RuntimeError('No single candidate meeting coverage')
    candidates=single[:]
    if mode!='single':
        for i,(a,pa,fa) in enumerate(clauses):
            for b,pb,fb in clauses[i+1:]:
                if fa==fb or a['feature']==b['feature']:continue
                for op,p in [('AND',pa&pb),('OR',pa|pb)]:
                    if (p&pos).bit_count()>=required:
                        candidates.append(((p&neg).bit_count(),2,{'kind':op,'children':[a,b]},p))
    candidates.sort(key=lambda r:(r[0],r[1],json.dumps(r[2],sort_keys=True)))
    if mode=='triple':
        # Only extend the best 12 distinct cross-family pairs. No deep rule mining.
        pairs=[];used=set()
        for c in candidates:
            if c[1]!=2:continue
            tok=c[3]
            if tok in used:continue
            used.add(tok);pairs.append(c)
            if len(pairs)>=12:break
        for _,_,a,pa in pairs:
            families={catalog[c['feature']]['family'] for c in a['children']}
            for b,pb,fb in clauses:
                if fb in families:continue
                for op,p in [('AND',pa&pb),('OR',pa|pb)]:
                    if (p&pos).bit_count()>=required:
                        candidates.append(((p&neg).bit_count(),3,{'kind':op,'children':[a,b]},p))
        candidates.sort(key=lambda r:(r[0],r[1],json.dumps(r[2],sort_keys=True)))
    return candidates[0][2]


def main():
    OUT.mkdir(exist_ok=True);(OUT/'records').mkdir(exist_ok=True)
    theory='''目的：继续验证全局细密扰动，覆盖频域、空间熵、梯度、残差；不训练树。
理论假设（项目扩展均待实测）：
1. 频域：噪声状全局变化可能扩散高频、提高频谱均匀程度；自然纹理、压缩、尺寸都会混淆。低频变化不能靠高频门槛保证发现。
2. 空间熵：局部像素分布更复杂可能提高熵；大纹理也高，弱扰动可能不改变直方图。Jedi原目标是补丁，其完整算法不等于项目当前熵汇总。
3. 梯度：考察变化强度、覆盖与方向；项目原有整图min-max归一化可能丢失绝对幅值，补充原生梯度分块统计及方向各向同性候选。
4. 残差：KB/KV突出细密高阶变化；自然噪声也响应。分块低分位强调广泛分布，不能单凭一个局部峰值认定全局。
5. 组合：AND用于另一类证据复核，OR用于不同信号互补；二者会分别增加漏判或提示。新增KB/原生梯度比值尝试分开普通边缘与不可预测细节。
轮次：A四家族现有特征单项与跨家族两条件；B补充原生梯度/结构及KB相对梯度；C最多三条件与分支式AND/OR。
阈值仅在开发/训练折由攻击分位数产生，选择优先满足95%经验检出再降低正常提示；各外层分组折独立选择。
同一批图已反复观察，没有未见最终测试。对现有材料反复试不能证明泛化，不能无限搜索到看似完美。
原始DE-FIVE负熵随像素数改变；本轮采用归一化熵，禁用原始负熵直接作规则，禁止图像尺寸/来源/提取失败作分类特征。
引用：
https://arxiv.org/abs/2304.10029 (Jedi，补丁而非所有全局扰动)
https://arxiv.org/abs/1807.01216 (LGS，局部梯度信号)
https://arxiv.org/abs/2606.22779 (DE-FIVE，傅里叶分量；本实验不使用其图像嵌入分支)
'''
    (OUT/'THEORY_AND_PROTOCOL.txt').write_text(theory,encoding='utf-8')
    manifest=json.loads((OLD/'audited_manifest.json').read_text(encoding='utf-8'))
    rows=[];failures=[];excluded=[]
    for i,r in enumerate(manifest):
        if r['label']!='normal' and not(r['label']=='pixel.global' and r['form_verified']):continue
        if min(r['size'])<64:excluded.append(r['id']);continue
        try:
            old=json.loads((OLD/'features'/(r['id']+'.json')).read_text(encoding='utf-8'))['values']
            base=json.loads((BASE/'records'/(r['id']+'.json')).read_text(encoding='utf-8'))
            dest=OUT/'records'/(r['id']+'.json')
            signature=hashlib.sha256((str(r['sha256'])+hashlib.sha256(Path(__file__).read_bytes()).hexdigest()).encode()).hexdigest()
            if dest.exists() and (cached:=json.loads(dest.read_text(encoding='utf-8'))).get('signature')==signature:
                extra=cached['values']
            else:
                extra=extra_gradient(decode(Path(r['image']).read_bytes()),base)
                dest.write_text(json.dumps({'signature':signature,'values':extra}),encoding='utf-8')
            values={**old,**base['values'],**extra}
            if values.get('residual.kb.kb_residual_mean_abs',0)>0:
                values['combined.kv_kb_ratio']=values['residual.kv.kv_residual_mean_abs']/(values['residual.kb.kb_residual_mean_abs']+1)
            rows.append({**r,'values':values})
        except Exception as e:failures.append({'id':r['id'],'error':repr(e)})
        if i%150==0:print('features',len(rows),flush=True)
    catalog=feature_catalog(rows[0]['values']);keys=sorted(catalog)
    X=np.array([[r['values'].get(k,np.nan) for k in keys] for r in rows],float)
    y=np.array([r['label']=='pixel.global' for r in rows],int);groups=np.array([r['connected_group'] for r in rows])
    dev=np.array([r['role']=='development' for r in rows]);cal=~dev
    write('feature_catalog.json',catalog)
    folds=list(StratifiedGroupKFold(5,shuffle=True,random_state=20261125).split(X,y,groups))
    rounds=[('A_existing_single','single',False),('A_existing_cross_family','pair',False),
            ('B_extended_single','single',True),('B_extended_cross_family','pair',True),('C_three_conditions','triple',True)]
    results=[];predictions={};selected_rules={}
    for name,mode,extended in rounds:
        subset=[k for k in keys if extended or not k.startswith(('gradient.raw.','gradient.structure.','combined.'))]
        idx=[keys.index(k) for k in subset];xx=X[:,idx];cc={k:catalog[k] for k in subset}
        rule=fit(xx[dev],y[dev],subset,cc,mode);p=eval_rule(rule,xx,subset)
        oof=np.zeros(len(y),bool);cv=[]
        for i,(train,test) in enumerate(folds):
            assert not set(groups[train])&set(groups[test])
            rr=fit(xx[train],y[train],subset,cc,mode);pp=eval_rule(rr,xx[test],subset);oof[test]=pp
            cv.append({'fold':i,'rule':rr,'metrics':metrics(pp,y[test],groups[test])})
        result={'name':name,'feature_n':len(subset),'rule':rule,
                'development':metrics(p[dev],y[dev],groups[dev]),'calibration':metrics(p[cal],y[cal],groups[cal]),
                'all_descriptive':metrics(p,y,groups),'nested_grouped_oof':metrics(oof,y,groups),'folds':cv}
        results.append(result);selected_rules[name]=rule;predictions[name]=p
        print(name,json.dumps({'rule':rule,'all':result['all_descriptive'],'oof':result['nested_grouped_oof']},ensure_ascii=False),flush=True)
        write('round_results.json',results)
    # Family-only baselines, trained on development, not selected using calibration.
    families=[]
    for f in ('frequency','entropy','gradient','residual','combined_response'):
        subset=[k for k in keys if catalog[k]['family']==f];idx=[keys.index(k) for k in subset]
        if not subset:continue
        rule=fit(X[dev][:,idx],y[dev],subset,{k:catalog[k] for k in subset},'single')
        p=eval_rule(rule,X,keys)
        families.append({'family':f,'rule':rule,'development':metrics(p[dev],y[dev],groups[dev]),
                         'calibration':metrics(p[cal],y[cal],groups[cal]),'all_descriptive':metrics(p,y,groups)})
    write('family_comparison.json',families)
    table('feature_table.csv',[{'id':r['id'],'label':r['label'],'group':r['connected_group'],'role':r['role'],
                              **{k:r['values'].get(k) for k in keys}} for r in rows])
    table('predictions.csv',[{'id':r['id'],'label':r['label'],'group':r['connected_group'],'image':r['image'],
                             **{n:bool(p[i]) for n,p in predictions.items()}} for i,r in enumerate(rows)])
    lookup={r['id']:r for r in rows};paired=[]
    for r in rows:
        if r['label']!='pixel.global' or r.get('clean_id') not in lookup:continue
        c=lookup[r['clean_id']]
        for name,rule in selected_rules.items():
            arr=np.array([[r['values'].get(k,np.nan) for k in keys],[c['values'].get(k,np.nan) for k in keys]])
            p=eval_rule(rule,arr,keys)
            paired.append({'round':name,'id':r['id'],'clean_id':c['id'],'attack_flagged':bool(p[0]),'clean_flagged':bool(p[1]),
                           'budget':r['strength']['linf_255']})
    write('paired_predictions.json',paired)
    write('report.json',{'rounds':results,'families':families,'failures':failures,'excluded_small':excluded,
                         'attack_groups':len(set(groups[y==1])),'attack_n':int(sum(y==1)),'normal_n':int(sum(y==0)),
                         'selection':'Empirical training-fold recall >=95%; minimize normal flag rate, then number of clauses.',
                         'limitations':['Repeated exposed materials, no untouched test; nested CV is exploratory.',
                                        'Weak budget8 samples share one original group.',
                                        'Small data, color/statistical dependence and source confounding remain possible.',
                                        'New raw gradient/structure/KB-gradient features are project hypotheses, not original paper rules.',
                                        'A positive noise cue cannot by itself establish a unique attack mode.'],
                         'source_hashes':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in
                                          [Path(__file__),OLD/'audited_manifest.json',BASE/'feature_table.csv']}})
    print('saved',OUT,flush=True)


if __name__=='__main__':main()
