"""Isolated, exploratory high-recall border screen. Does not alter formal rules."""
from __future__ import annotations
import csv
import argparse
import hashlib
import inspect
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageOps
from sklearn.model_selection import StratifiedGroupKFold
from scipy.stats import beta

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from profile_image_features import decode, compute_residual

SOURCE = ROOT / 'output/rule_validation_20261124_v1'
OUT = ROOT / 'output/border_suspicion_20261125_side'
WIDTHS = (4, 8, 16)


def save(name, obj):
    (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def table(name, rows):
    if not rows:
        return
    with (OUT / name).open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        w.writeheader()
        w.writerows(rows)


def distance(shape, radius=0, original_shape=None):
    h, w = original_shape or shape
    y, x = np.indices(shape)
    y, x = y + radius, x + radius
    return np.minimum.reduce([y, x, h-1-y, w-1-x])


def spatial(image):
    gray = np.asarray(image.convert('L'), dtype=float)
    h, w = gray.shape
    out = {}
    maps = {}
    gx, gy = np.gradient(gray)
    maps['gradient'] = (np.hypot(gx, gy), 0)
    for kind, radius in [('kb', 1), ('kv', 2)]:
        maps[kind] = (np.abs(compute_residual(gray, kind)), radius)
    for kind, (response, radius) in maps.items():
        dist = distance(response.shape, radius, (h, w))
        for width in WIDTHS:
            edge = response[dist < width]
            # Fixed inner reference band avoids looking at ground-truth masks.
            inner = response[dist >= max(24, width*2)]
            if not len(edge) or not len(inner):
                continue
            prefix = f'border.{kind}.w{width}'
            out[prefix+'.mean'] = float(edge.mean())
            out[prefix+'.p95'] = float(np.percentile(edge, 95))
            out[prefix+'.mean_ratio'] = float((edge.mean()+1)/(inner.mean()+1))
            out[prefix+'.p95_ratio'] = float((np.percentile(edge,95)+1)/(np.percentile(inner,95)+1))
            # Response share above the image's inner-band 95th percentile.
            out[prefix+'.strong_fraction'] = float(np.mean(edge > np.percentile(inner,95)))
    return out


def detect_image(path):
    """Single-image screen using only decode, grayscale and existing KB residual."""
    try:
        image=decode(Path(path).read_bytes())
        if min(image.size)<64:
            return {'status':'inconclusive','reason':'min_dimension_below_64'}
        response=np.abs(compute_residual(np.asarray(image.convert('L'),dtype=float),'kb'))
        dist=distance(response.shape,1,(image.height,image.width))
        ratio=float((response[dist<4].mean()+1)/(response[dist>=24].mean()+1))
        flagged=ratio>=1.5
        w,h=image.size
        return {'status':'completed','suspicious_border':flagged,'ratio':ratio,'threshold':1.5,
                'candidate_boxes_xyxy':[[0,0,w,16],[0,h-16,w,h],[0,0,16,h],[w-16,0,w,h]] if flagged else [],
                'meaning':'suspicion_only; no match is not a clean verdict'}
    except Exception as e:
        return {'status':'inconclusive','reason':repr(e)}


def metrics(pred, y, groups):
    attack = y == 1
    normal = y == 0
    result = {'detected': int(np.sum(pred & attack)), 'attack_n': int(attack.sum()),
              'false_alarms': int(np.sum(pred & normal)), 'normal_n': int(normal.sum()),
              'recall': float(np.mean(pred[attack])) if attack.any() else None,
              'fpr': float(np.mean(pred[normal])) if normal.any() else None}
    for label, name in [(1,'attack'),(0,'normal')]:
        ids = sorted(set(groups[y==label]))
        # A missed attack variant makes its original group not fully detected.
        vals = [bool(np.all(pred[(groups==g)&attack])) if label else bool(np.any(pred[(groups==g)&normal])) for g in ids]
        result[name+'_groups'] = len(ids)
        result[name+'_group_rate'] = float(np.mean(vals)) if vals else None
    return result


def predict(rule, X):
    if rule['kind'] == 'predicate':
        v = X[:, rule['column']]
        return np.isfinite(v) & (v >= rule['threshold'])
    ps = [predict(c, X) for c in rule['children']]
    return np.logical_or.reduce(ps) if rule['kind']=='OR' else np.logical_and.reduce(ps)


def fit(X, y, keys, target=0.95):
    candidates = []
    for j, key in enumerate(keys):
        if not np.isfinite(X[:,j]).all():
            continue
        a = X[y==1,j]
        a = np.sort(a[np.isfinite(a)])
        if not len(a):
            continue
        # Largest attack-derived cutoff retaining the requested empirical recall.
        index = max(0, int(np.floor((1-target)*np.sum(y==1)+1e-9)))
        threshold = float(a[min(index,len(a)-1)])
        r = {'kind':'predicate','feature':key,'column':j,'threshold':threshold}
        p = predict(r,X)
        if p[y==1].mean() >= target:
            candidates.append((float(p[y==0].mean()),r))
    candidates.sort(key=lambda z:(z[0],z[1]['feature']))
    if not candidates:
        raise RuntimeError('No valid candidate')
    # Restrict combinations to spatial border features and at most two clauses.
    # Independent per-feature cutoffs at 80/90% allow complementary OR rules.
    clauses = []
    for j,key in enumerate(keys):
        if not key.startswith('border.'):
            continue
        if not np.isfinite(X[:,j]).all():
            continue
        a=np.sort(X[y==1,j]); a=a[np.isfinite(a)]
        if len(a) != np.sum(y==1):
            continue
        for coverage in (.8,.9,1.):
            t=float(a[max(0,int(np.floor((1-coverage)*len(a)+1e-9)))])
            r={'kind':'predicate','feature':key,'column':j,'threshold':t}
            clauses.append((r,predict(r,X)))
    best = candidates[0][1]
    best_key = (candidates[0][0],1)
    for i,(a,pa) in enumerate(clauses):
        for b,pb in clauses[i+1:]:
            if a['feature']==b['feature']:
                continue
            for op,p in [('AND',pa&pb),('OR',pa|pb)]:
                if p[y==1].mean() < target:
                    continue
                score=(float(p[y==0].mean()),2)
                if score < best_key:
                    best_key=score
                    best={'kind':op,'children':[a,b]}
    return best,candidates


def main():
    OUT.mkdir(exist_ok=True)
    (OUT/'records').mkdir(exist_ok=True)
    manifest=json.loads((SOURCE/'audited_manifest.json').read_text(encoding='utf-8'))
    rows=[r for r in manifest if r['label'] in ('normal','pixel.border')]
    codehash=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    failures=[]
    for i,row in enumerate(rows):
        dest=OUT/'records'/(row['id']+'.json')
        if dest.exists():
            row['values']=json.loads(dest.read_text(encoding='utf-8'))['values']
            continue
        try:
            image=decode(Path(row['image']).read_bytes())
            values=spatial(image)
            record=json.loads((SOURCE/'features'/(row['id']+'.json')).read_text(encoding='utf-8'))
            prefixes=('image.gradient.','entropy.','residual.','frequency.bands.')
            values.update({k:v for k,v in record['values'].items() if k.startswith(prefixes)
                           and isinstance(v,(float,int)) and not isinstance(v,bool)})
            row['values']=values
            dest.write_text(json.dumps({'id':row['id'],'values':values,'source_sha256':row['sha256']},ensure_ascii=False),encoding='utf-8')
        except Exception as e:
            failures.append({'id':row['id'],'error':repr(e)})
        if i%50==0:
            print('extracted',i+1,'/',len(rows),flush=True)
    save('extraction_failures.json',failures)
    rows=[r for r in rows if 'values' in r]
    excluded=[{'id':r['id'],'label':r['label'],'size':r['size'],'reason':'min dimension below 64; inconclusive for this border rule'}
              for r in rows if min(r['size']) < 64]
    save('outside_applicability.json',excluded)
    strict=[r for r in rows if (r['label']=='normal' or r['form_verified']) and min(r['size'])>=64]
    keys=sorted(set(k for r in strict for k in r['values']))
    X=np.array([[r['values'].get(k,np.nan) for k in keys] for r in strict],float)
    y=np.array([r['label']=='pixel.border' for r in strict],int)
    groups=np.array([r['connected_group'] for r in strict])
    dev=np.array([r['role']=='development' for r in strict])
    cal=np.array([r['role']=='calibration' for r in strict])
    selected,candidates=fit(X[dev],y[dev],keys)
    sweep=[]
    for _,rule in candidates:
        sweep.append({'feature':rule['feature'],'threshold':rule['threshold'],
                      **{'dev_'+k:v for k,v in metrics(predict(rule,X[dev]),y[dev],groups[dev]).items()},
                      **{'cal_'+k:v for k,v in metrics(predict(rule,X[cal]),y[cal],groups[cal]).items()}})
    table('single_feature_comparison.csv',sweep)
    curve=[]
    for target in (.8,.9,.95,1.):
        rule,_=fit(X[dev],y[dev],keys,target)
        curve.append({'target':target,'rule':rule,'development':metrics(predict(rule,X[dev]),y[dev],groups[dev]),
                      'calibration':metrics(predict(rule,X[cal]),y[cal],groups[cal])})
    save('working_points.json',curve)
    fixed_sweep=[]
    ratio_key='border.kb.w4.mean_ratio'
    for threshold in (1.1,1.25,1.5,1.75,2.,2.25,2.5,2.75,3.,3.5,4.):
        rule={'kind':'predicate','feature':ratio_key,'column':keys.index(ratio_key),'threshold':threshold}
        p=predict(rule,X)
        fixed_sweep.append({'threshold':threshold,**metrics(p,y,groups),
                            'development':metrics(p[dev],y[dev],groups[dev]),
                            'calibration':metrics(p[cal],y[cal],groups[cal])})
    save('border_ratio_threshold_sweep.json',fixed_sweep)
    # Nested grouped evaluation: threshold, feature and combination selection
    # are repeated exclusively inside each training fold.
    cv=StratifiedGroupKFold(n_splits=5,shuffle=True,random_state=20261125)
    oof=np.zeros(len(y),bool);folds=[]
    for fold,(train,test) in enumerate(cv.split(X,y,groups)):
        assert not set(groups[train]) & set(groups[test])
        rule,_=fit(X[train],y[train],keys)
        p=predict(rule,X[test]);oof[test]=p
        folds.append({'fold':fold,'rule':rule,'metrics':metrics(p,y[test],groups[test]),
                      'test_ids':[strict[j]['id'] for j in test]})
        print('fold',fold,folds[-1]['metrics'],flush=True)
    p=predict(selected,X)
    paired=[]
    lookup={r['id']:r for r in rows}
    for i,r in enumerate(strict):
        if y[i] and r.get('clean_id') in lookup:
            clean=lookup[r['clean_id']]
            cx=np.array([[clean['values'].get(k,np.nan) for k in keys]])
            paired.append({'attack_id':r['id'],'clean_id':clean['id'],'group':r['connected_group'],
                           'attack_flagged':bool(p[i]),'clean_flagged':bool(predict(selected,cx)[0]),
                           'attack_image':r['image'],'clean_image':clean['image']})
    save('paired_predictions.json',paired)
    # Deliberately looser than the empirical maximum cutoff; this is a
    # development recommendation selected after exploration, not a test claim.
    recommended={'kind':'predicate','feature':ratio_key,'column':keys.index(ratio_key),'threshold':1.5}
    rp=predict(recommended,X)
    recommended_clean=[]
    for pair in paired:
        r=lookup[pair['clean_id']]
        cx=np.array([[r['values'].get(k,np.nan) for k in keys]])
        recommended_clean.append(bool(predict(recommended,cx)[0]))
    localisation=[]
    for i,r in enumerate(strict):
        if y[i] and r.get('localization_annotation'):
            gt=np.load(r['localization_annotation'])['changed']
            mask=distance(gt.shape)<16
            localisation.append({'id':r['id'],'flagged':bool(rp[i]),'candidate_width':16,
                                 'changed_pixel_coverage':float(np.mean(mask[gt])),
                                 'candidate_image_area':float(mask.mean())})
    save('localization.json',localisation)
    # Case visualizations illustrate detections and real normal flags.
    cases=[i for i,r in enumerate(strict) if y[i]][:4]+[i for i in range(len(y)) if not y[i] and rp[i]][:4]
    canvas=Image.new('RGB',(1000,280*((len(cases)+3)//4)), 'white')
    draw=ImageDraw.Draw(canvas)
    for position,i in enumerate(cases):
        row=strict[i]; image=decode(Path(row['image']).read_bytes())
        image.thumbnail((238,210)); x=(position%4)*250+6; yy=(position//4)*280+40
        canvas.paste(image,(x,yy))
        draw.text((x,yy-35),('border' if y[i] else 'normal flag')+' '+row['id'][:8],fill='black')
        draw.text((x,yy-20),f'KB edge/interior: {X[i,keys.index(ratio_key)]:.3f}',fill='black')
    canvas.save(OUT/'examples.png')
    # Descriptive prediction on the two unverified border-labelled images.
    weak=[]
    for r in rows:
        if r['label']=='pixel.border' and not r['form_verified']:
            weak.append({'id':r['id'],'flagged':bool(predict(selected,np.array([[r['values'].get(k,np.nan) for k in keys]]))[0]),'audit':r['label_audit']})
    report={'purpose':'High-recall suspicious border screening, not attack attribution',
            'script_sha256':codehash,'source_manifest_sha256':hashlib.sha256((SOURCE/'audited_manifest.json').read_bytes()).hexdigest(),
            'selection':'95% empirical development recall first; minimize normal flag rate; at most two clauses',
            'selected_rule':selected,'development':metrics(p[dev],y[dev],groups[dev]),
            'calibration':metrics(p[cal],y[cal],groups[cal]),
            'grouped_nested_oof':metrics(oof,y,groups),'folds':folds,
            'paired_clean_flagged':sum(r['clean_flagged'] for r in paired),'paired_n':len(paired),
            'outside_applicability':excluded,
            'recommended_high_recall_rule':recommended,
            'recommended_all_descriptive':metrics(rp,y,groups),
            'recommended_development':metrics(rp[dev],y[dev],groups[dev]),
            'recommended_calibration':metrics(rp[cal],y[cal],groups[cal]),
            'recommended_rule_selection_note':'1.5 selected after exploring existing data; needs new independent validation; no fixed-rule OOF claim',
            'recommended_paired_clean_flagged':sum(recommended_clean),
            'descriptive_group_recall_lower_bound_not_postselection_guarantee':float(beta.ppf(.05,len(set(groups[y==1])),1)),
            'weak_label_descriptive':weak,'failures':failures,
            'limitations':['All samples previously explored; calibration is reused; no pristine final test.',
                          'Verified borders are local generators, mostly epsilon=32 and approx 8px full frame.',
                          'No proof for thin, smooth, weaker, partial or foreign-source borders.',
                          'No reviewed broad hard-negative set for natural frames, page borders and UI.',
                          'Border spatial summaries are new project candidates; not established attack evidence.',
                          'Residual valid convolution excludes outermost 1/2 pixel centers.',
                          'Extraction failure is inconclusive and never a clean verdict.']}
    save('report.json',report)
    save('implementation_freeze.json',{'script_sha256':codehash,'numpy':np.__version__,'pillow':Image.__version__,
         'compute_residual_source':inspect.getsource(compute_residual),
         'source_files_sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in
                               [ROOT/'tools/profile_image_features.py',ROOT/'backend/services/residual_features.py']},
         'preprocessing':'native pixels; no resize; EXIF transpose; alpha composite white; Pillow L 0..255',
         'cache_note':'spatial formula unchanged during this experiment; records keyed by audited image id'})
    table('predictions.csv',[{'id':r['id'],'label':r['label'],'role':r['role'],'group':r['connected_group'],
                             'recommended_flagged':bool(rp[i]),'best_fit_flagged':bool(p[i]),
                             'oof_reselected_flagged':bool(oof[i]),'image':r['image']} for i,r in enumerate(strict)])
    # Freeze a standalone experimental configuration; leave production untouched.
    save('candidate_rule.json',{'status':'exploratory_suspicion_only','rule':recommended,
                              'applicability':{'min_dimension':64,'gray':'EXIF transpose; alpha on white; Pillow L 0..255',
                                               'border_width':4,'interior_min_distance':24,'smoothing_constant':1},
                              'formula':'(mean(abs(KB residual) at original-image distance<4)+1)/(mean(abs(KB residual) at distance>=24)+1) >= 1.5',
                              'candidate_region':'Four overlapping full-side bands of width 16 original pixels; candidate only, not exact modification mask',
                              'dependencies':['decode','Pillow grayscale 0..255','valid KB residual','border summaries'],
                              'output_on_match':'suspicious_border','output_on_no_match':'no_border_signal_not_proven_clean',
                              'output_on_failure':'inconclusive','keys':keys})
    normal_n=int(np.sum(y==0)); fa=int(np.sum(rp&(y==0)))
    (OUT/'README.txt').write_text(
        '边框可疑筛查探索实验\n\n'
        '推荐候选：边缘KB残差相对内部的倍数 >= 1.5。\n'
        '公式：(距边缘<4像素的有效KB残差绝对值均值+1)/(距边缘>=24像素的残差绝对值均值+1)。\n'
        '灰度0..255；KB沿用项目3x3未归一化滤波器；仅计算有效卷积，不填充边界。\n'
        '最短边至少64像素；更小图片本规则不适用，应输出未完成检测，不得当正常。\n'
        f'推荐候选在已有数据回放：{int(np.sum(rp&(y==1)))}/{int(np.sum(y==1))}攻击图，正常提示{fa}/{normal_n}。\n'
        f'另有{len(excluded)}张小图不适用，未计入误报率分母。\n'
        '1.5是探索后选择的宽松候选，不是独立测试结论。自动选特征和阈值的分组交叉验证另见report.json。\n'
        '不能把自动规则选择的交叉验证成绩归给后来推荐的固定1.5阈值。\n'
        '攻击图15张但只有12个原图组，主要同一生成程序、epsilon32、约8像素边框。\n'
        '这些数据均已观察；没有新的独立测试。薄边框、低强度、平滑或局部边框尚未验证。\n'
        '正常样本来自既有对照标签，尚缺全面审核的自然边框、页面、UI等困难正常集。\n'
        '命中只输出边框可疑；不命中不等于正常；不判断恶意。\n'
        '定位采用外侧16像素候选带，覆盖情况见localization.json，不是精确定位。\n'
        '本实验独立存储，没有改正式规则、特征服务或前端，没有训练树。\n\n'
        '复现：.\\.venv\\Scripts\\python.exe -B tools/check_border_suspicion_side.py\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('folds','limitations')},ensure_ascii=False,indent=2),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--image',type=Path)
    args=parser.parse_args()
    if args.image:
        print(json.dumps(detect_image(args.image),ensure_ascii=False,indent=2))
    else:
        main()
