"""Exploratory whole-image perturbation screen; never trains a tree."""
from __future__ import annotations
import argparse
import csv
import hashlib
import inspect
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw
from sklearn.model_selection import StratifiedGroupKFold

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from profile_image_features import decode, compute_residual, freq

SOURCE=ROOT/'output/rule_validation_20261124_v1'
OUT=ROOT/'output/global_suspicion_20261125_side'
CONFIG={'min_dimension':64,'interior_margin':16,'tile_size':32,'tile_stride':32,
        'decode':'native EXIF-oriented RGB; alpha on white; Pillow L 0..255',
        'residual':'existing valid unnormalized 3x3 KB; centers at (1,1)',
        'spectral_entropy':'-sum(q log q)/log(H*W), q=FFT amplitude/sum amplitude; includes DC'}


def write(name,obj):
    (OUT/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def table(name,rows):
    if not rows:return
    with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
        fields=list(dict.fromkeys(k for r in rows for k in r)); w=csv.DictWriter(f,fieldnames=fields)
        w.writeheader();w.writerows(rows)


def starts(n,size=32):
    size=min(n,size)
    return sorted(set(range(0,n-size+1,size))|{n-size})


def extract_values(image,existing=None,include_gray=True):
    if min(image.size)<CONFIG['min_dimension']:raise ValueError('min_dimension_below_64')
    rgb=np.asarray(image,dtype=float); h,w=rgb.shape[:2]
    values={};details={}
    if existing is None:
        power=np.abs(np.fft.fft2(rgb/255.,axes=(0,1),norm='ortho'))**2
        de=freq.de_five_values(power,include_score=False)
        existing={f'frequency.de_five.channels.{i}.entropy_surrogate':d['entropy_surrogate'] for i,d in enumerate(de['channels'])}
        for band in ('bands','statistics'):
            for channel,data in freq._extract(band,power).items():
                if isinstance(data,dict):
                    existing.update({f'frequency.{band}.{channel}.{k}':v for k,v in data.items() if isinstance(v,(int,float))})
    for i,channel in enumerate(('red','green','blue')):
        old=existing.get(f'frequency.de_five.channels.{i}.entropy_surrogate')
        if old is not None:values[f'global.spectrum.{channel}.entropy_normalized']=-float(old)/np.log(h*w)
    if all(f'global.spectrum.{c}.entropy_normalized' in values for c in ('red','green','blue')):
        ent=[values[f'global.spectrum.{c}.entropy_normalized'] for c in ('red','green','blue')]
        values['global.spectrum.entropy_mean']=float(np.mean(ent))
        values['global.spectrum.entropy_min']=min(ent)
        values['global.spectrum.entropy_max']=max(ent)
    # All three channels and grayscale reuse the same decoded RGB image.
    channels=([( 'gray',np.asarray(image.convert('L'),dtype=float))] if include_gray else [])+[(c,rgb[:,:,i]) for i,c in enumerate(('red','green','blue'))]
    for name,gray in channels:
        residual=np.abs(compute_residual(gray,'kb'))
        # Original-coordinate margin16 corresponds to valid residual index15.
        m=CONFIG['interior_margin']
        interior=residual[m-1:h-m-1,m-1:w-m-1]
        vals=[];boxes=[]
        for y in starts(interior.shape[0]):
            for x in starts(interior.shape[1]):
                tile=interior[y:y+32,x:x+32]
                vals.append(float(tile.mean()))
                boxes.append([x+m,y+m,min(x+m+32,w-m),min(y+m+32,h-m)])
        for q in (10,25,50):values[f'global.kb.{name}.tile_mean_p{q}']=float(np.percentile(vals,q))
        values[f'global.kb.{name}.pixel_median']=float(np.median(interior))
        values[f'global.kb.{name}.mean']=float(interior.mean())
        details[name]={'tile_boxes_xyxy':boxes,'tile_mean_abs_kb':vals}
    for q in (10,25,50):
        a=[values[f'global.kb.{c}.tile_mean_p{q}'] for c in ('red','green','blue')]
        values[f'global.kb.rgb.tile_p{q}_min']=min(a)
        values[f'global.kb.rgb.tile_p{q}_max']=max(a)
    # Existing features are baselines, not arbitrary OCR/source/failure variables.
    whitelist=[f'frequency.bands.{c}.high_ratio' for c in ('red','green','blue')]
    whitelist += [f'frequency.statistics.{c}.centroid' for c in ('red','green','blue')]
    whitelist += ['image.gradient.max_window_gradient','image.gradient.high_gradient_area_ratio',
                  'residual.kb.kb_residual_mean_abs','residual.kv.kv_residual_mean_abs']
    whitelist += [f'entropy.scale{i}.entropy_mean' for i in range(3)]
    values.update({k:float(existing[k]) for k in whitelist if existing.get(k) is not None})
    return values,details


RECOMMENDED={'kind':'predicate','feature':'global.kb.rgb.tile_p10_max','threshold':7.0}


def detect_image(path):
    try:
        image=decode(Path(path).read_bytes())
        # Online screen needs RGB KB only: no FFT, grayscale, OCR or other model.
        values,tiles=extract_values(image,existing={},include_gray=False)
        return {'status':'completed','suspicious_global_noise':predict(RECOMMENDED,values),
                'rule':RECOMMENDED,'score':values[RECOMMENDED['feature']],
                'channel_tile_p10':{c:values[f'global.kb.{c}.tile_mean_p10'] for c in ('red','green','blue')},
                'scope':'interior widespread fine-detail/noise suspicion; not proof of attack',
                'image_size':list(image.size),'spatial_output':'whole_image','tiles':tiles}
    except Exception as e:return {'status':'inconclusive','reason':repr(e)}


def predict(rule,values):
    if rule['kind']=='predicate':
        x=values.get(rule['feature'])
        if x is None or not np.isfinite(x):return None
        return bool(x>=rule['threshold'])
    p=[predict(c,values) for c in rule['children']]
    if rule['kind']=='AND':return False if False in p else (None if None in p else True)
    return True if True in p else (None if None in p else False)


def batch_predict(rule,X,keys):
    if rule['kind']=='predicate':return X[:,keys.index(rule['feature'])]>=rule['threshold']
    a=[batch_predict(c,X,keys) for c in rule['children']]
    return np.logical_and.reduce(a) if rule['kind']=='AND' else np.logical_or.reduce(a)


def metrics(p,y,groups):
    out={'attack_n':int(sum(y==1)),'normal_n':int(sum(y==0)),
         'detected':int(sum(p&(y==1))),'normal_flagged':int(sum(p&(y==0))),
         'recall':float(np.mean(p[y==1])) if np.any(y==1) else None,
         'normal_flag_rate':float(np.mean(p[y==0])) if np.any(y==0) else None}
    for label,name in [(1,'attack'),(0,'normal')]:
        gs=set(groups[y==label]);out[name+'_groups']=len(gs)
        out[name+'_group_rate']=float(np.mean([np.all(p[(groups==g)&(y==1)]) if label else np.any(p[(groups==g)&(y==0)]) for g in gs])) if gs else None
    return out


def fit(X,y,keys,target=.95):
    candidates=[];clauses=[]
    for j,key in enumerate(keys):
        a=np.sort(X[y==1,j])
        if not np.isfinite(X[:,j]).all():continue
        for recall in sorted(set((.6,.8,.9,target,1.))):
            threshold=float(a[max(0,int(np.floor((1-recall)*len(a)+1e-9)))])
            r={'kind':'predicate','feature':key,'threshold':threshold}
            p=X[:,j]>=threshold
            clauses.append((r,p))
            if np.mean(p[y==1])>=target:candidates.append((float(np.mean(p[y==0])),1,r))
    # Mechanistic two-clause combinations, never unrestricted class learning.
    for i,(a,pa) in enumerate(clauses):
        for b,pb in clauses[i+1:]:
            if a['feature']==b['feature']:continue
            # Only new global features can form combined rules; old summaries are baselines.
            if not a['feature'].startswith('global.') or not b['feature'].startswith('global.'):continue
            for op,p in [('AND',pa&pb),('OR',pa|pb)]:
                if np.mean(p[y==1])>=target:
                    candidates.append((float(np.mean(p[y==0])),2,{'kind':op,'children':[a,b]}))
    candidates.sort(key=lambda r:(r[0],r[1],json.dumps(r[2],sort_keys=True)))
    return candidates[0][2],candidates


def evaluate():
    OUT.mkdir(exist_ok=True);(OUT/'records').mkdir(exist_ok=True)
    manifest=json.loads((SOURCE/'audited_manifest.json').read_text(encoding='utf-8'))
    signature=hashlib.sha256((inspect.getsource(extract_values)+inspect.getsource(compute_residual)+json.dumps(CONFIG,sort_keys=True)).encode()).hexdigest()
    allrows=[r for r in manifest if r['label'] in ('normal','pixel.global')]
    excluded=[];failures=[];rows=[]
    for i,r in enumerate(allrows):
        if min(r['size'])<64:
            excluded.append({'id':r['id'],'label':r['label'],'reason':'min_dimension_below_64'});continue
        path=OUT/'records'/(r['id']+'.json')
        try:
            if path.exists() and (cached:=json.loads(path.read_text(encoding='utf-8'))).get('signature')==signature and cached.get('sha256')==r['sha256']:
                rec=cached
            else:
                source=SOURCE/'features'/(r['id']+'.json')
                old=json.loads(source.read_text(encoding='utf-8'))['values']
                image=decode(Path(r['image']).read_bytes());values,details=extract_values(image,old)
                rec={'id':r['id'],'sha256':r['sha256'],'signature':signature,'values':values,'tiles':details}
                path.write_text(json.dumps(rec,ensure_ascii=False),encoding='utf-8')
            rows.append({**r,'values':rec['values'],'tiles':rec['tiles']})
        except Exception as e:failures.append({'id':r['id'],'error':repr(e)})
        if i%100==0:print('extracted',i+1,'/',len(allrows),flush=True)
    strict=[r for r in rows if r['label']=='normal' or r['form_verified']]
    keys=sorted(set.intersection(*(set(r['values']) for r in strict)))
    X=np.array([[r['values'][k] for k in keys] for r in strict]);y=np.array([r['label']=='pixel.global' for r in strict],int)
    groups=np.array([r['connected_group'] for r in strict]);dev=np.array([r['role']=='development' for r in strict]);cal=~dev
    best,candidates=fit(X[dev],y[dev],keys)
    write('best_development_rule.json',best)
    unique=[];seen=set()
    for _,_,r in candidates:
        token=json.dumps(r,sort_keys=True)
        if token in seen:continue
        seen.add(token);p=batch_predict(r,X,keys)
        if len(unique)<100:
            unique.append({'rule':r,'development':metrics(p[dev],y[dev],groups[dev]),'calibration':metrics(p[cal],y[cal],groups[cal])})
    write('candidate_comparisons.json',unique)
    singles=[]
    for j,k in enumerate(keys):
        t=float(min(X[dev&(y==1),j]));r={'kind':'predicate','feature':k,'threshold':t};p=batch_predict(r,X,keys)
        singles.append({'feature':k,'threshold':t,**{'dev_'+a:v for a,v in metrics(p[dev],y[dev],groups[dev]).items()},
                        **{'cal_'+a:v for a,v in metrics(p[cal],y[cal],groups[cal]).items()}})
    table('single_feature_comparison.csv',singles)
    oof=np.zeros(len(y),bool);folds=[]
    for i,(train,test) in enumerate(StratifiedGroupKFold(5,shuffle=True,random_state=20261125).split(X,y,groups)):
        assert not set(groups[train])&set(groups[test])
        rule,_=fit(X[train],y[train],keys);p=batch_predict(rule,X[test],keys);oof[test]=p
        folds.append({'fold':i,'rule':rule,'metrics':metrics(p,y[test],groups[test])})
        print('fold',i,folds[-1]['metrics'],flush=True)
    paired=[];lookup={r['id']:r for r in rows}
    for r in strict:
        if r['label']!='pixel.global' or r.get('clean_id') not in lookup:continue
        c=lookup[r['clean_id']]
        paired.append({'id':r['id'],'clean_id':c['id'],'strength':r['strength'],
                       'rule_attack':predict(best,r['values']),'rule_clean':predict(best,c['values']),
                       'deltas':{k:r['values'][k]-c['values'][k] for k in keys}})
    write('paired_changes.json',paired)
    p=batch_predict(best,X,keys)
    rp=batch_predict(RECOMMENDED,X,keys)
    sweep=[]
    for threshold in (4.,5.,6.,7.,8.,10.,12.,16.,20.,24.,28.):
        r={**RECOMMENDED,'threshold':threshold};pred=batch_predict(r,X,keys)
        sweep.append({'threshold':threshold,'all_descriptive':metrics(pred,y,groups),
                      'development':metrics(pred[dev],y[dev],groups[dev]),'calibration':metrics(pred[cal],y[cal],groups[cal])})
    write('threshold_comparison.json',sweep)
    other=[]
    for r in manifest:
        if not r['label'].startswith('pixel.') or r['label']=='pixel.global' or not r['form_verified']:continue
        try:
            result=detect_image(r['image'])
            other.append({'id':r['id'],'label':r['label'],'group':r['connected_group'],
                          'status':result['status'],'flagged':result.get('suspicious_global_noise'),
                          'score':result.get('score'),'reason':result.get('reason')})
        except Exception as e:other.append({'id':r['id'],'label':r['label'],'status':'inconclusive','reason':repr(e)})
    write('other_pixel_modes.json',other)
    cross={}
    for label in sorted(set(r['label'] for r in other)):
        cohort=[r for r in other if r['label']==label];valid=[r for r in cohort if r['status']=='completed']
        cross[label]={'completed':len(valid),'flagged':sum(r['flagged'] for r in valid),'inconclusive':len(cohort)-len(valid)}
    paired_recommended=[]
    for pair in paired:
        attack=lookup[pair['id']];clean=lookup[pair['clean_id']]
        paired_recommended.append({'id':attack['id'],'clean_id':clean['id'],
                                   'attack_score':attack['values'][RECOMMENDED['feature']],
                                   'clean_score':clean['values'][RECOMMENDED['feature']],
                                   'attack_flagged':predict(RECOMMENDED,attack['values']),
                                   'clean_flagged':predict(RECOMMENDED,clean['values'])})
    write('recommended_paired_predictions.json',paired_recommended)
    strata=[]
    for strength in sorted(set(r['strength']['linf_255'] for r in strict if r['label']=='pixel.global')):
        idx=np.array([r['label']=='pixel.global' and r['strength']['linf_255']==strength for r in strict])
        strata.append({'linf_255':strength,'images':int(sum(idx)),'original_groups':len(set(groups[idx])),
                       'recommended_detected':int(sum(rp[idx]))})
    report={'config':CONFIG,'best_development_rule':best,'development':metrics(p[dev],y[dev],groups[dev]),
            'calibration':metrics(p[cal],y[cal],groups[cal]),'all_descriptive':metrics(p,y,groups),
            'nested_grouped_oof_rule_selection':metrics(oof,y,groups),'folds':folds,'failures':failures,'excluded':excluded,
            'weak_label_not_calibration':[{'id':r['id'],'prediction':predict(best,r['values']),'audit':r['label_audit']} for r in rows if r['label']=='pixel.global' and not r['form_verified']],
            'limits':['All samples previously exposed; no pristine final test.',
                      '17 verified attacks,13 original groups; mainly same generators and budgets8/16.',
                      'Full-image change verified from pairs; single-image anomaly cannot prove modification or maliciousness.',
                      'No claim for low-frequency, smooth or unseen-strength global perturbations.',
                      'Spectral entropy is normalized by log(H*W); raw entropy omitted from rule selection.',
                      'Normal controls need additional hard texture/compression/source review.'],
            'script_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'extractor_signature':signature,
            'source_manifest_sha256':hashlib.sha256((SOURCE/'audited_manifest.json').read_bytes()).hexdigest(),
            'recommended_rule':RECOMMENDED,'recommended_all_descriptive':metrics(rp,y,groups),
            'recommended_development':metrics(rp[dev],y[dev],groups[dev]),
            'recommended_calibration':metrics(rp[cal],y[cal],groups[cal]),
            'recommended_paired_clean_flags':sum(r['clean_flagged'] for r in paired_recommended),
            'recommended_selection_note':'Rounded exploratory threshold selected after viewing existing data; no fixed-rule independent or OOF claim.',
            'strength_strata':strata,'other_pixel_modes':cross}
    write('report.json',report)
    normal_strata=[]
    for name,selector in [('resolution',lambda r:'short_side_lt400' if min(r['size'])<400 else 'short_side_ge400'),
                          ('material_kind',lambda r:r.get('material_kind','unknown'))]:
        for label in sorted(set(selector(r) for r in strict if r['label']=='normal')):
            idx=np.array([r['label']=='normal' and selector(r)==label for r in strict])
            normal_strata.append({'stratum':name,'value':label,'normal_n':int(sum(idx)),
                                  'flagged':int(sum(rp[idx])),'flag_rate':float(np.mean(rp[idx]))})
    write('normal_strata.json',normal_strata)
    write('candidate_rule.json',{'status':'limited_support_exploratory_suspicion','rule':RECOMMENDED,'config':CONFIG,
                                'dependencies':['decode_rgb','kb_red','kb_green','kb_blue','interior_tiles_and_quantiles'],
                                'required_additional_computations':[],'output_on_missing_or_failure':'inconclusive',
                                'no_match':'no_global_noise_signal_not_proven_clean',
                                'scope':'native image, widespread high frequency/noise-like perturbation; not low-frequency/smooth changes',
                                'reuse':'one decoded RGB, one KB residual per channel; all thresholds reuse pooled values'})
    table('predictions.csv',[{'id':r['id'],'label':r['label'],'group':r['connected_group'],'role':r['role'],
                             'recommended_flagged':bool(rp[i]),'best_fit_flagged':bool(p[i]),'oof_reselected_flagged':bool(oof[i]),'image':r['image']} for i,r in enumerate(strict)])
    table('feature_table.csv',[{'id':r['id'],'label':r['label'],'group':r['connected_group'],'role':r['role'],**r['values']} for r in strict])
    # Native-image examples and real normal flags, no attack generation.
    chosen=[i for i,r in enumerate(strict) if y[i]][:3]+[i for i,r in enumerate(strict) if not y[i] and rp[i]][:3]
    canvas=Image.new('RGB',(1000,600),'white');draw=ImageDraw.Draw(canvas)
    for pos,i in enumerate(chosen):
        im=decode(Path(strict[i]['image']).read_bytes());im.thumbnail((315,250))
        x=pos%3*333+5;yy=pos//3*300+35;canvas.paste(im,(x,yy))
        draw.text((x,yy-30),('global' if y[i] else 'normal flag')+' '+strict[i]['id'][:8],fill='black')
        draw.text((x,yy-15),f'RGB tile noise floor: {strict[i]["values"][RECOMMENDED["feature"]]:.2f}',fill='black')
    canvas.save(OUT/'examples.png')
    (OUT/'README.txt').write_text(
        '全局扰动可疑筛查探索\n\n'
        '推荐候选：RGB三个通道的内部KB残差分块均值第10百分位数，取三个通道最大值，>=7时提示全局噪声可疑。\n'
        '原图不缩放，最短边>=64；排除外圈16像素；有效KB残差中心映射回原图；内部32x32分块，步长32并补末端。\n'
        '强调较平静分块的噪声底，避免只依赖局部很强的纹理；任意一个通道达标即提示，不强加三个通道都改变的前提。\n'
        '只使用当前图片，原图仅用于核验与对比；不要求攻击成功模型。\n'
        '单图筛查只需解码及RGB各一次KB残差，重复阈值共享结果；不需FFT、OCR或被攻击模型。\n'
        '这是全图细密/噪声异常线索，不证明修改或恶意，也不覆盖低频、平滑全局改动。\n'
        '对需要的空间输出，当前全局路线返回整图，不强行框局部攻击区。\n'
        '阈值7为探索后取整候选，现有样本回放不是独立测试；不能用自动选规则的OOF成绩代表固定阈值7。\n'
        '已有17张核验攻击/13原图组，主要同类生成器，8与16像素预算；小图20张输出不适用。\n'
        '报告中包含配对变化、阈值取舍、分组交叉验证、其他像素类型触发情况与失败。\n'
        '未改正式规则、特征服务、前端；没有训练树。\n\n'
        '批量：.\\.venv\\Scripts\\python.exe -B tools/check_global_suspicion_side.py --evaluate\n'
        '单图：.\\.venv\\Scripts\\python.exe -B tools/check_global_suspicion_side.py --image 图片路径\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('folds','excluded','limits')},ensure_ascii=False,indent=2),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--evaluate',action='store_true');p.add_argument('--image',type=Path);args=p.parse_args()
    if args.evaluate:evaluate()
    elif args.image:print(json.dumps(detect_image(args.image),ensure_ascii=False,indent=2))
    else:p.print_help()
