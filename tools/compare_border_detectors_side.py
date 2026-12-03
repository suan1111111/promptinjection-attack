"""Four-family border comparison, kept separate from formal services and prior results."""
from __future__ import annotations
import argparse
import csv
import hashlib
import inspect
import json
from pathlib import Path
import sys

import numpy as np
from sklearn.model_selection import StratifiedGroupKFold

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from profile_image_features import decode,compute_residual
from check_border_suspicion_side import distance
from check_global_suspicion_side import metrics
from compare_global_detectors_side import feature_catalog,fit,eval_rule

OLD=ROOT/'output/rule_validation_20261124_v1'
BASE=ROOT/'output/border_suspicion_20261125_side'
OUT=ROOT/'output/border_multifamily_20261125_side'
PRIMARY='border.kb.w4.mean_ratio'


def write(name,data):
    (OUT/name).write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def table(name,rows):
    if not rows:return
    with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader();writer.writerows(rows)


def side_values(response,shape,radius,kind):
    h,w=shape;response=np.abs(response)
    dist=distance(response.shape,radius,shape)
    y,x=np.indices(response.shape);y+=radius;x+=radius
    baseline=float(response[dist>=24].mean())
    out={};detail={}
    for width in (4,8,16):
        masks={'top':y<width,'bottom':y>=h-width,'left':x<width,'right':x>=w-width}
        ratios={name:float((response[mask].mean()+1)/(baseline+1)) for name,mask in masks.items()}
        p=f'border.{kind}.w{width}.side'
        out[p+'.min_ratio']=min(ratios.values())
        out[p+'.p25_ratio']=float(np.percentile(list(ratios.values()),25))
        out[p+'.second_lowest_ratio']=sorted(ratios.values())[1]
        out[p+'.fraction_ge1_5']=float(np.mean(np.array(list(ratios.values()))>=1.5))
        detail[str(width)]=ratios
    return out,detail


def extra(image,artifact):
    gray=np.asarray(image.convert('L'),dtype=float);out={};details={}
    for name,radius in [('kb',1),('kv',2)]:
        values,sides=side_values(compute_residual(gray,name),gray.shape,radius,name)
        out.update(values);details[name]=sides
    dist=distance(gray.shape)
    with np.load(artifact) as stored:
        for field in ('entropy_raw','entropy_filtered','gradient'):
            mask=stored[field];inner=float(mask[dist>=24].mean())
            for width in (4,8,16):
                edge=float(mask[dist<width].mean())
                out[f'edge_mask.{field}.w{width}.density']=edge
                out[f'edge_mask.{field}.w{width}.ratio']=(edge+.01)/(inner+.01)
    return out,details


def main():
    OUT.mkdir(exist_ok=True);(OUT/'records').mkdir(exist_ok=True)
    protocol='''边框四类方法与组合探索；目标是整圈边缘的可疑变化，不处理单边局部贴片。
频域反映整图能量分布，边框信号可能被稀释；加入仅作对照或复核。
熵反映局部复杂程度，补充边缘熵候选密度与内部密度比，不把高熵直接当攻击。
梯度反映边缘变化，比较边缘/内部强度；正常相框、文字与纹理会混淆。
残差突出细密变化；已有KB整体边缘比值效果较好，补充四边分别响应，核对是否来自整圈而非单个角落。
同家族KB/KV可比较，但相关响应不能当作统计独立证据。
固定对照：KB整圈>=1.5。
预设简单复核：KB整圈>=1.5，且四边最小响应比>=1.25或1.5；另一候选要求至少三边响应比>=1.5。
比较各家族单条件、全候选单条件、最多二/三条件AND或OR；训练折内选阈值与组合。
保留原图组、旧开发/标定划分，仍为已观察材料探索，不是未见测试。
若组合仅降低旧样本误报，却提高分组验证漏判，不替换简单入口。
所有方法仅输出疑似异常；不命中不等于正常，失败/小图为未完成。
'''
    (OUT/'THEORY_AND_PROTOCOL.txt').write_text(protocol,encoding='utf-8')
    manifest=json.loads((OLD/'audited_manifest.json').read_text(encoding='utf-8'))
    signature=hashlib.sha256((inspect.getsource(extra)+inspect.getsource(side_values)+inspect.getsource(compute_residual)).encode()).hexdigest()
    rows=[];excluded=[];failures=[]
    for i,r in enumerate(manifest):
        if r['label']!='normal' and not(r['label']=='pixel.border' and r['form_verified']):continue
        if min(r['size'])<64:excluded.append(r['id']);continue
        try:
            old=json.loads((OLD/'features'/(r['id']+'.json')).read_text(encoding='utf-8'))['values']
            existing=json.loads((BASE/'records'/(r['id']+'.json')).read_text(encoding='utf-8'))['values']
            path=OUT/'records'/(r['id']+'.json')
            if path.exists() and (rec:=json.loads(path.read_text(encoding='utf-8'))).get('signature')==signature and rec.get('image_sha256')==r['sha256']:
                add=rec['values']
            else:
                add,sides=extra(decode(Path(r['image']).read_bytes()),OLD/'features'/(r['id']+'.npz'))
                rec={'signature':signature,'image_sha256':r['sha256'],'values':add,'sides':sides}
                path.write_text(json.dumps(rec,ensure_ascii=False),encoding='utf-8')
            values={**old,**existing,**add}
            for index,c in enumerate(('red','green','blue')):
                values[f'global.spectrum.{c}.entropy_normalized']=-values[f'frequency.de_five.channels.{index}.entropy_surrogate']/np.log(r['size'][0]*r['size'][1])
            rows.append({**r,'values':values})
        except Exception as e:failures.append({'id':r['id'],'reason':repr(e)})
        if i%150==0:print('features',len(rows),flush=True)
    catalog=feature_catalog(rows[0]['values'])
    # Do not use global-specific floor features; edge candidates have their own scope.
    for k in list(catalog):
        if k.startswith('global.kb.'):del catalog[k]
    for k in rows[0]['values']:
        if k.startswith('border.'):
            f='gradient' if k.startswith('border.gradient.') else ('residual_KB' if k.startswith('border.kb.') else 'residual_KV')
            catalog[k]={'direction':'ge','family':f}
        if k.startswith('edge_mask.'):
            catalog[k]={'direction':'ge','family':'gradient' if '.gradient.' in k else 'entropy'}
    for k in list(catalog):
        if k.startswith('residual.kb.'):catalog[k]['family']='residual_KB'
        if k.startswith('residual.kv.'):catalog[k]['family']='residual_KV'
    keys=sorted(catalog);X=np.array([[r['values'].get(k,np.nan) for k in keys] for r in rows])
    y=np.array([r['label']=='pixel.border' for r in rows],int);groups=np.array([r['connected_group'] for r in rows])
    dev=np.array([r['role']=='development' for r in rows]);cal=~dev
    assert np.isfinite(X).all()
    folds=list(StratifiedGroupKFold(5,shuffle=True,random_state=20261125).split(X,y,groups))
    baseline={'kind':'predicate','feature':PRIMARY,'comparison':'ge','threshold':1.5}
    fixed=[('existing_border_entry',baseline)]
    for t in (1.25,1.5):
        fixed.append((f'whole_and_all_sides_{t}',{'kind':'AND','children':[baseline,
            {'kind':'predicate','feature':'border.kb.w4.side.min_ratio','comparison':'ge','threshold':t}]}))
    fixed.append(('whole_and_three_sides',{'kind':'AND','children':[baseline,
           {'kind':'predicate','feature':'border.kb.w4.side.second_lowest_ratio','comparison':'ge','threshold':1.5}]}))
    fixed_stats=[];preds={};rules={}
    for name,rule in fixed:
        p=eval_rule(rule,X,keys);preds[name]=p;rules[name]=rule
        fixed_stats.append({'name':name,'rule':rule,'all_descriptive':metrics(p,y,groups),
                            'development':metrics(p[dev],y[dev],groups[dev]),'calibration':metrics(p[cal],y[cal],groups[cal]),
                            'note':'Fixed hypothesis checked on previously exposed images; not independent validation.'})
    write('fixed_rule_comparison.json',fixed_stats)
    rounds=[]
    for mode in ('single','pair','triple'):
        rule=fit(X[dev],y[dev],keys,catalog,mode);p=eval_rule(rule,X,keys);preds[mode]=p;rules[mode]=rule
        oof=np.zeros(len(y),bool);ff=[]
        for i,(train,test) in enumerate(folds):
            assert not set(groups[train])&set(groups[test])
            rr=fit(X[train],y[train],keys,catalog,mode);pp=eval_rule(rr,X[test],keys);oof[test]=pp
            ff.append({'fold':i,'rule':rr,'metrics':metrics(pp,y[test],groups[test])})
        rounds.append({'mode':mode,'rule':rule,'all_descriptive':metrics(p,y,groups),
                       'development':metrics(p[dev],y[dev],groups[dev]),'calibration':metrics(p[cal],y[cal],groups[cal]),
                       'nested_grouped_oof':metrics(oof,y,groups),'folds':ff})
        print(mode,json.dumps({'rule':rule,'all':rounds[-1]['all_descriptive'],'oof':rounds[-1]['nested_grouped_oof']},ensure_ascii=False),flush=True)
        write('round_results.json',rounds)
    family_stats=[]
    for family in sorted(set(r['family'] for r in catalog.values())):
        subset=[k for k in keys if catalog[k]['family']==family];idx=[keys.index(k) for k in subset]
        rule=fit(X[dev][:,idx],y[dev],subset,{k:catalog[k] for k in subset},'single');p=eval_rule(rule,X,keys)
        family_stats.append({'family':family,'rule':rule,'all_descriptive':metrics(p,y,groups),
                             'development':metrics(p[dev],y[dev],groups[dev]),'calibration':metrics(p[cal],y[cal],groups[cal])})
    write('family_comparison.json',family_stats);write('feature_catalog.json',catalog)
    lookup={r['id']:r for r in rows};paired=[]
    for row in rows:
        if row['label']!='pixel.border' or row.get('clean_id') not in lookup:continue
        clean=lookup[row['clean_id']]
        xx=np.array([[row['values'][k] for k in keys],[clean['values'][k] for k in keys]])
        paired.append({'id':row['id'],'clean_id':clean['id'],'predictions':{name:eval_rule(rule,xx,keys).tolist() for name,rule in rules.items()}})
    write('paired_predictions.json',paired)
    table('feature_table.csv',[{'id':r['id'],'label':r['label'],'role':r['role'],'group':r['connected_group'],**{k:r['values'][k] for k in keys}} for r in rows])
    table('predictions.csv',[{'id':r['id'],'label':r['label'],'image':r['image'],**{n:bool(p[i]) for n,p in preds.items()}} for i,r in enumerate(rows)])
    report={'fixed_rules':fixed_stats,'rounds':rounds,'families':family_stats,'failures':failures,'excluded_small':excluded,
            'attack_n':int(sum(y==1)),'normal_n':int(sum(y==0)),'attack_groups':len(set(groups[y==1])),
            'feature_n':len(keys),'extractor_signature':signature,
            'limits':['Previously exposed samples; no untouched test.','15 attacks/12 groups, mainly one generator and epsilon32.',
                      'Broader natural-frame and benign-edge hard negatives remain insufficient.','No final tree or frontend changed.'],
            'source_hashes':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [Path(__file__),OLD/'audited_manifest.json']}}
    write('report.json',report)
    print('FIXED',json.dumps(fixed_stats,ensure_ascii=False));print('FAMILIES',json.dumps(family_stats,ensure_ascii=False))


if __name__=='__main__':main()
