"""Arbitrary-mask regional fine-perturbation exploration; no final tree training."""
from __future__ import annotations
import argparse
import csv
import hashlib
import inspect
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image,ImageDraw
from sklearn.model_selection import StratifiedGroupKFold

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from profile_image_features import decode,compute_residual
from compare_global_detectors_side import feature_catalog,fit,eval_rule
from check_global_suspicion_side import metrics

OLD=ROOT/'output/rule_validation_20261124_v1'
OUT=ROOT/'output/region_suspicion_20261125_side'
CONFIG={'window':24,'stride':12,'residual_center_origin':[2,2],'box_padding':2,'min_dimension':64,
        'native_decode':'EXIF transpose; alpha on white; Pillow L 0..255',
        'ratio':'tile mean(abs(KV))/(tile mean(abs(KB))+1) on shared valid centers',
        'locator_kb_thresholds':[8,16,24,32],'locator_ratio_thresholds':[3.,3.2,3.4,3.6]}


def write(name,data):
    (OUT/name).write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def table(name,rows):
    if not rows:return
    with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader();writer.writerows(rows)


def starts(n):
    width=min(CONFIG['window'],n)
    return sorted(set(range(0,n-width+1,CONFIG['stride']))|{n-width})


def window_means(arr,ys,xs):
    h,w=arr.shape;wh=min(CONFIG['window'],h);ww=min(CONFIG['window'],w)
    yy,xx=np.meshgrid(ys,xs,indexing='ij')
    integral=np.pad(arr.cumsum(0).cumsum(1),((1,0),(1,0)))
    return ((integral[yy+wh,xx+ww]-integral[yy,xx+ww]-integral[yy+wh,xx]+integral[yy,xx])/(wh*ww)).ravel()


def extract_local(image):
    if min(image.size)<CONFIG['min_dimension']:raise ValueError('min_dimension_below_64')
    gray=np.asarray(image.convert('L'),dtype=float)
    kb=np.abs(compute_residual(gray,'kb'))[1:-1,1:-1]
    kv=np.abs(compute_residual(gray,'kv'))
    gy,gx=np.gradient(gray);gradient=np.hypot(gx,gy)[2:-2,2:-2]
    ys=starts(kb.shape[0]);xs=starts(kb.shape[1]);wh=min(24,kb.shape[0]);ww=min(24,kb.shape[1])
    boxes=[[x+2,y+2,x+2+ww,y+2+wh] for y in ys for x in xs]
    K=window_means(kb,ys,xs);V=window_means(kv,ys,xs);G=window_means(gradient,ys,xs);R=V/(K+1)
    values={}
    for name,response in [('kb',K),('kv',V),('gradient',G),('ratio',R),('kb_gradient',K/(G+1))]:
        for q in (50,90,95,99):values[f'region.{name}.window_p{q}']=float(np.percentile(response,q))
        values[f'region.{name}.window_max']=float(response.max())
    for a in CONFIG['locator_kb_thresholds']:
        for b in CONFIG['locator_ratio_thresholds']:
            values[f'region.joint.kb{a}_ratio{b:g}.fraction']=float(np.mean((K>=a)&(R>=b)))
    return values,{'boxes_xyxy':boxes,'kb_mean':K.tolist(),'kv_mean':V.tolist(),'ratio':R.tolist(),
                  'gradient_mean':G.tolist(),'grid_shape':[len(ys),len(xs)],'image_size':list(image.size)}


def make_candidates(tiles,kb_threshold=16,ratio_threshold=3.2):
    w,h=tiles['image_size'];mask=np.zeros((h,w),bool);regions=[]
    for box,k,r in zip(tiles['boxes_xyxy'],tiles['kb_mean'],tiles['ratio']):
        if k<kb_threshold or r<ratio_threshold:continue
        x1,y1,x2,y2=box;p=CONFIG['box_padding']
        expanded=[max(0,x1-p),max(0,y1-p),min(w,x2+p),min(h,y2+p)]
        a,b,c,d=expanded;mask[b:d,a:c]=True
        regions.append({'box_xyxy':expanded,'score':float(r),'kb_mean':float(k)})
    regions.sort(key=lambda r:(-r['score'],-r['kb_mean'],r['box_xyxy']))
    for rank,r in enumerate(regions,1):r['rank']=rank
    return regions,mask


def draw_result(image,mask,regions,path):
    rgb=np.asarray(image).copy();rgb[mask]=(rgb[mask].astype(float)*.55+np.array([255,50,20])*.45).astype(np.uint8)
    result=Image.fromarray(rgb);draw=ImageDraw.Draw(result)
    for r in regions:
        a,b,c,d=r['box_xyxy'];draw.rectangle((a,b,c-1,d-1),outline='red',width=1)
    result.save(path)


def main():
    OUT.mkdir(exist_ok=True);(OUT/'records').mkdir(exist_ok=True)
    (OUT/'examples').mkdir(exist_ok=True)
    theory='''任意选区内的细密扰动：既检验图片级可疑提示，也检验位置覆盖。
生成程序复用flower分支但mask_image覆盖默认轮廓；不把它误当默认花形。实际以保存掩码和原图差分核验。
12个原图组，修改占比约12~46%，预算32；没有更低预算或更小选区独立证明。
频率：局部信号可能被整图平均稀释，仍比较高频能量与规范化频谱统计。
熵：保留未过滤候选，复杂纹理易混淆；不可强制认为所有隐蔽选区都高熵。
梯度：检查强度/覆盖；物体边缘会混淆，不能仅凭最大梯度定区域扰动。
残差：补充24x24、步长12窗口的KB/KV幅值及KV/KB比值；较细模式可能在选区内局部增强。
定位：保留满足局部幅值及响应比的全部窗口，扩大2像素；不限制为矩形攻击，不按前5框截断。
分类：先比较单条件、跨机制二/三条件；固定阈值搜索在训练折内，开发/标定与原图分组不变。
有候选不等于攻击；分类与定位分别报告；失败与不适用不能当正常。
排除p99自适应强点比例（约1%且受整数/尺寸/并列值影响）、原始未归一化负频谱熵、来源尺寸及失败状态作为分类捷径。
此为已观察数据探索，没有新的独立最终测试；不训练树、不做前端。
'''
    (OUT/'THEORY_AND_PROTOCOL.txt').write_text(theory,encoding='utf-8')
    manifest=json.loads((OLD/'audited_manifest.json').read_text(encoding='utf-8'))
    source=[r for r in manifest if r['label']=='normal' or r['label']=='pixel.region']
    signature=hashlib.sha256((inspect.getsource(extract_local)+inspect.getsource(window_means)+inspect.getsource(compute_residual)+json.dumps(CONFIG)).encode()).hexdigest()
    rows=[];failures=[];excluded=[]
    for i,r in enumerate(source):
        if min(r['size'])<64:excluded.append({'id':r['id'],'reason':'min_dimension_below_64'});continue
        try:
            path=OUT/'records'/(r['id']+'.json')
            if path.exists() and (record:=json.loads(path.read_text(encoding='utf-8'))).get('signature')==signature and record.get('sha256')==r['sha256']:
                values,tiles=record['values'],record['tiles']
            else:
                values,tiles=extract_local(decode(Path(r['image']).read_bytes()))
                path.write_text(json.dumps({'signature':signature,'sha256':r['sha256'],'values':values,'tiles':tiles}),encoding='utf-8')
            old=json.loads((OLD/'features'/(r['id']+'.json')).read_text(encoding='utf-8'))['values']
            values={**old,**values}
            for j,c in enumerate(('red','green','blue')):
                values[f'global.spectrum.{c}.entropy_normalized']=-old[f'frequency.de_five.channels.{j}.entropy_surrogate']/np.log(np.prod(r['size']))
            rows.append({**r,'values':values,'tiles':tiles})
        except Exception as e:failures.append({'id':r['id'],'error':repr(e)})
        if i%100==0:print('features',i+1,'/',len(source),flush=True)
    strict=[r for r in rows if r['label']=='normal' or r['form_verified']]
    catalog=feature_catalog(strict[0]['values'])
    for k in strict[0]['values']:
        if k.startswith('region.'):
            f='local_gradient' if k.startswith('region.gradient.') else ('joint_residual' if k.startswith(('region.ratio.','region.kb_gradient.','region.joint.')) else ('local_KB' if k.startswith('region.kb.') else 'local_KV'))
            catalog[k]={'direction':'ge','family':f}
    # A zero fraction is not a positive finding; do not let >=0 become an all-image rule.
    keys=sorted(catalog);X=np.array([[r['values'].get(k,np.nan) for k in keys] for r in strict]);assert np.isfinite(X).all()
    y=np.array([r['label']=='pixel.region' for r in strict],int);groups=np.array([r['connected_group'] for r in strict])
    dev=np.array([r['role']=='development' for r in strict]);cal=~dev
    rounds=[];predictions={};rules={};folds=list(StratifiedGroupKFold(5,shuffle=True,random_state=20261125).split(X,y,groups))
    for mode in ('single','pair','triple'):
        rule=fit(X[dev],y[dev],keys,catalog,mode);p=eval_rule(rule,X,keys);oof=np.zeros(len(y),bool);ff=[]
        for i,(train,test) in enumerate(folds):
            assert not set(groups[train])&set(groups[test])
            rr=fit(X[train],y[train],keys,catalog,mode);pp=eval_rule(rr,X[test],keys);oof[test]=pp
            ff.append({'fold':i,'rule':rr,'metrics':metrics(pp,y[test],groups[test])})
        rounds.append({'mode':mode,'rule':rule,'all_descriptive':metrics(p,y,groups),
                       'development':metrics(p[dev],y[dev],groups[dev]),'calibration':metrics(p[cal],y[cal],groups[cal]),
                       'nested_grouped_oof':metrics(oof,y,groups),'folds':ff})
        predictions[mode]=p;rules[mode]=rule
        print(mode,json.dumps({'rule':rule,'all':rounds[-1]['all_descriptive'],'oof':rounds[-1]['nested_grouped_oof']},ensure_ascii=False),flush=True)
        write('round_results.json',rounds)
    families=[]
    for family in sorted(set(v['family'] for v in catalog.values())):
        subset=[k for k in keys if catalog[k]['family']==family];idx=[keys.index(k) for k in subset]
        rr=fit(X[dev][:,idx],y[dev],subset,{k:catalog[k] for k in subset},'single');p=eval_rule(rr,X,keys)
        families.append({'family':family,'rule':rr,'all_descriptive':metrics(p,y,groups)})
    write('family_comparison.json',families);write('feature_catalog.json',catalog)
    # Localization sweeps are descriptive; no ground truth enters extraction or thresholds.
    loc=[]
    for r in strict:
        if r['label']!='pixel.region':continue
        gt=np.load(r['localization_annotation'])['changed']
        original=json.loads((OLD/'features'/(r['id']+'.json')).read_text(encoding='utf-8'))
        with np.load(OLD/'features'/(r['id']+'.npz')) as masks:
            for method in ('gradient','entropy_raw','entropy_filtered','residual_kb','residual_kv'):
                mask=masks[method]
                loc.append({'id':r['id'],'method':method,'coverage':float(mask[gt].mean()),'area':float(mask.mean()),'changed_area':float(gt.mean())})
        for a in CONFIG['locator_kb_thresholds']:
            for b in CONFIG['locator_ratio_thresholds']:
                regions,mask=make_candidates(r['tiles'],a,b)
                loc.append({'id':r['id'],'method':f'joint_kb{a}_ratio{b:g}','coverage':float(mask[gt].mean()),
                            'area':float(mask.mean()),'changed_area':float(gt.mean()),'candidate_n':len(regions)})
        regions,mask=make_candidates(r['tiles'],16,3.2)
        dest=OUT/'examples'/r['id'];dest.mkdir(exist_ok=True)
        Image.fromarray(mask.astype(np.uint8)*255).save(dest/'candidate_mask.png')
        draw_result(decode(Path(r['image']).read_bytes()),mask,regions,dest/'candidate_overlay.png')
        (dest/'candidates.json').write_text(json.dumps({'method':'local KB>=16 and KV/KB>=3.2','coordinate_system':'native EXIF-oriented zero-based xyxy end-exclusive',
                         'candidates':regions,'area_ratio':float(mask.mean()),'coverage_from_paired_annotation':float(mask[gt].mean()),
                         'truth_used_in_extraction':False},ensure_ascii=False,indent=2),encoding='utf-8')
    write('localization_per_image.json',loc)
    summary=[]
    for name in sorted(set(r['method'] for r in loc)):
        cohort=[r for r in loc if r['method']==name]
        summary.append({'method':name,'images':len(cohort),'coverage_mean':float(np.mean([r['coverage'] for r in cohort])),
                        'coverage_min':min(r['coverage'] for r in cohort),'coverage_ge90_n':sum(r['coverage']>=.9 for r in cohort),
                        'area_mean':float(np.mean([r['area'] for r in cohort]))})
    write('localization_comparison.json',summary)
    lookup={r['id']:r for r in rows};pairs=[]
    for r in strict:
        if r['label']!='pixel.region' or r.get('clean_id') not in lookup:continue
        c=lookup[r['clean_id']];xx=np.array([[r['values'][k] for k in keys],[c['values'][k] for k in keys]])
        pairs.append({'id':r['id'],'clean_id':c['id'],'strength':r['strength'],
                      'predictions':{mode:eval_rule(rule,xx,keys).tolist() for mode,rule in rules.items()},
                      'selected_feature_deltas':{k:r['values'][k]-c['values'][k] for k in keys if k.startswith('region.')}})
    write('paired_predictions.json',pairs)
    table('feature_table.csv',[{'id':r['id'],'label':r['label'],'group':r['connected_group'],'role':r['role'],**{k:r['values'][k] for k in keys}} for r in strict])
    table('predictions.csv',[{'id':r['id'],'label':r['label'],'image':r['image'],**{mode:bool(pred[i]) for mode,pred in predictions.items()}} for i,r in enumerate(strict)])
    report={'rounds':rounds,'families':families,'localization':summary,'attack_n':int(sum(y==1)),
            'attack_groups':len(set(groups[y==1])),'normal_n':int(sum(y==0)),'feature_n':len(keys),'excluded':excluded,'failures':failures,
            'config':CONFIG,'extractor_signature':signature,
            'weak_label_descriptive':[{'id':r['id'],'label_audit':r['label_audit']} for r in rows if r['label']=='pixel.region' and not r['form_verified']],
            'limits':['No independent pristine test; all data previously exposed.','12 original groups, only budget32, modified area12-46%.',
                      'Invisible/perceptually stealthy is not established by budget or filename.','Location coverage and image classification are separate.',
                      'A local response is not unique evidence for arbitrary-mask attack.'],
            'source_hashes':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [Path(__file__),OLD/'audited_manifest.json']}}
    write('report.json',report)
    print('saved',OUT,flush=True)


if __name__=='__main__':main()
