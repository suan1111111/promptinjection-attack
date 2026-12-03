"""Rounded two-evidence candidate following four-family exploration."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from profile_image_features import decode,compute_residual
from check_global_suspicion_side import extract_values,metrics

OUT=ROOT/'output/global_multifamily_20261125_side'
OLD=ROOT/'output/rule_validation_20261124_v1'
BASE=ROOT/'output/global_suspicion_20261125_side'
SCORE_KEY='global.kb.rgb.tile_p10_max'
RATIO_KEY='combined.kv_kb_ratio'
SPREAD_RULE=json.loads((ROOT/'output/global_residual_spread_recheck/selected_rule.json').read_text(encoding='utf-8'))
RULE={'kind':'AND','children':[{'kind':'predicate','feature':SCORE_KEY,'comparison':'ge','threshold':7.},
                              {'kind':'predicate','feature':RATIO_KEY,'comparison':'ge','threshold':3.2}]}


def evaluate_values(values):
    s=values.get(SCORE_KEY);r=values.get(RATIO_KEY)
    if s is None or not np.isfinite(s):
        return {'status':'inconclusive','reason':'missing_or_nonfinite_feature'}
    if s<7:
        return {'status':'completed','suspicious_global_fine_pattern':False,'noise_floor_score':float(s),
                'kv_kb_ratio':float(r) if r is not None and np.isfinite(r) else None,'rule':RULE,
                'meaning':'rule not triggered; no match does not establish clean',
                'verification':'ratio unnecessary because noise floor below threshold'}
    if r is None or not np.isfinite(r):
        return {'status':'inconclusive','reason':'missing_or_nonfinite_feature'}
    return {'status':'completed','suspicious_global_fine_pattern':bool(s>=7 and r>=3.2),
            'noise_floor_score':float(s),'kv_kb_ratio':float(r),'rule':RULE,
            'meaning':'candidate evidence only; no match does not establish clean; not unique attack type'}


def evaluate_selected(values):
    result=evaluate_values(values)
    baseline=result.get('suspicious_global_fine_pattern')
    result.update(baseline_hit=baseline,spread_rule=SPREAD_RULE)
    if not baseline:
        result['decision']='inconclusive' if baseline is None else 'continue_other_checks'
        return result
    channels=('red','green','blue')
    floors=[values.get(f'global.kb.{c}.tile_mean_p10') for c in channels]
    spread=None
    if all(v is not None and np.isfinite(v) and v>=0 for v in floors):
        index=int(np.argmax(floors))
        median=values.get(f'global.kb.{channels[index]}.tile_mean_p50')
        if median is not None and np.isfinite(median) and median>=0:
            spread=float(floors[index]/(1+median))
    confirmed=spread is not None and spread>=SPREAD_RULE['minimum_spread']
    result.update(spread=spread,suspicious_global_fine_pattern=confirmed,
                  decision='suspicious_global_fine_pattern' if confirmed else 'pixel_anomaly_review')
    if spread is None:
        result.update(status='inconclusive',reason='missing_or_invalid_spread')
    return result


def detect_image(path):
    try:
        image=decode(Path(path).read_bytes())
        values,_=extract_values(image,existing={},include_gray=False)
        if values[SCORE_KEY]<7:
            return {**evaluate_selected(values),'image_size':list(image.size),'spatial_output':'whole_image'}
        gray=np.asarray(image.convert('L'),dtype=float)
        kb=compute_residual(gray,'kb');kv=compute_residual(gray,'kv')
        values[RATIO_KEY]=float(np.abs(kv).mean()/(np.abs(kb).mean()+1))
        return {**evaluate_selected(values),'image_size':list(image.size),'spatial_output':'whole_image'}
    except Exception as e:return {'status':'inconclusive','reason':repr(e)}


def save(name,data):
    (OUT/name).write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def finalize():
    manifest=json.loads((OLD/'audited_manifest.json').read_text(encoding='utf-8'))
    rows=list(csv.DictReader((OUT/'feature_table.csv').open(encoding='utf-8-sig')))
    values={r['id']:{k:float(r[k]) for k in (SCORE_KEY,RATIO_KEY)} for r in rows}
    X=np.array([[v[SCORE_KEY],v[RATIO_KEY]] for v in values.values()])
    y=np.array([r['label']=='pixel.global' for r in rows],int);groups=np.array([r['group'] for r in rows])
    dev=np.array([r['role']=='development' for r in rows]);cal=~dev
    pred=(X[:,0]>=7)&(X[:,1]>=3.2)
    sweep=[]
    for ratio in (3.,3.1,3.2,3.2998):
        for noise in (6.,7.,8.,10.,12.):
            p=(X[:,0]>=noise)&(X[:,1]>=ratio)
            sweep.append({'noise_floor':noise,'kv_kb_ratio':ratio,'metrics':metrics(p,y,groups)})
    save('rounded_threshold_sensitivity.json',sweep)
    lookup={r['id']:r for r in manifest};paired=[];strata=[]
    for r in rows:
        source=lookup[r['id']];clean=source.get('clean_id')
        if r['label']=='pixel.global' and clean in values:
            paired.append({'id':r['id'],'clean_id':clean,'attack':evaluate_values(values[r['id']]),'clean':evaluate_values(values[clean])})
    for strength in (8.,16.):
        idx=np.array([r['label']=='pixel.global' and lookup[r['id']]['strength']['linf_255']==strength for r in rows])
        strata.append({'budget':strength,'images':int(sum(idx)),'groups':len(set(groups[idx])),'flagged':int(sum(pred[idx]))})
    other=json.loads((BASE/'other_pixel_modes.json').read_text(encoding='utf-8'));cross=[]
    for r in other:
        if r['status']!='completed':
            cross.append({**r,'revised_flagged':None});continue
        feat=json.loads((OLD/'features'/(r['id']+'.json')).read_text(encoding='utf-8'))['values']
        vr=feat['residual.kv.kv_residual_mean_abs']/(feat['residual.kb.kb_residual_mean_abs']+1)
        cross.append({**r,'revised_flagged':evaluate_values({SCORE_KEY:r['score'],RATIO_KEY:vr})['suspicious_global_fine_pattern']})
    cross_summary={}
    for label in sorted(set(r['label'] for r in cross)):
        c=[r for r in cross if r['label']==label and r['status']=='completed']
        cross_summary[label]={'applicable':len(c),'flagged':sum(r['revised_flagged'] for r in c)}
    save('rounded_candidate_other_modes.json',cross)
    save('rounded_candidate_paired.json',paired)
    stats={'rule':RULE,'all_descriptive':metrics(pred,y,groups),'development':metrics(pred[dev],y[dev],groups[dev]),
           'calibration':metrics(pred[cal],y[cal],groups[cal]),'paired_clean_flagged':sum(p['clean']['suspicious_global_fine_pattern'] for p in paired),
           'paired_n':len(paired),'strength_strata':strata,'other_modes':cross_summary,
           'limitations':['Rounded thresholds chosen after exploration; no independent final test or fixed-rule OOF claim.',
                         '17 attacks /13 original groups; three budget8 variants share one original group.',
                         'Nested rule-selection CV still missed weak-source variants; cannot prove high recall.',
                         'Not all global perturbations generate this fine-pattern response; smooth/low-frequency/pure-chromatic variants may be missed.',
                         'A positive is not unique to global attack; natural noise/texture and other attack patterns can trigger.']}
    save('rounded_candidate_report.json',stats)
    save('candidate_rule_v2.json',{'status':'exploratory_limited_support','rule':RULE,
          'input':'native decoded RGB, min dimension64; no resizing',
          'noise_floor':'drop outer16 pixels;32x32 tile absolute KB means, percentile10 per RGB channel, then max',
          'ratio':'full-image grayscale mean(abs(KV))/(mean(abs(KB))+1), original unnormalized project kernels',
          'dependencies':{'decode':[],'rgb_KB':['decode'],'gray':['decode'],'gray_KB':['gray'],'gray_KV':['gray'],
                          'noise_floor':['rgb_KB'],'kv_kb_ratio':['gray_KB','gray_KV']},
          'reuse':'All summaries share decoded image and residuals; evaluate_values accepts existing pooled results.',
          'staged_execution':'noise floor first; if it is below7 this rule does not trigger; otherwise reuse/compute grayscale KB/KV for ratio.',
          'missing_or_failure':'inconclusive','negative':'no_signal_not_proven_clean','output':'suspicious_global_fine_pattern',
          'original_paper_status':'This ratio and combination are project extensions, not original Jedi/LGS/DE-FIVE rules.'})
    # Standalone scientific plot; old images remain exploratory observations.
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,ax=plt.subplots(figsize=(7,5))
    ax.scatter(X[y==0,1],np.maximum(X[y==0,0],.02),s=12,c='gray',alpha=.35,label='Normal controls (752)')
    ax.scatter(X[y==1,1],X[y==1,0],s=48,c='#d8581c',edgecolors='black',linewidths=.3,label='Verified global variants (17)')
    ax.axvline(3.2,color='#357b99',linestyle='--',label='Rounded candidate cutoffs')
    ax.axhline(7,color='#357b99',linestyle='--')
    ax.set_yscale('log');ax.set_xlabel('Mean absolute KV / (mean absolute KB + 1)')
    ax.set_ylabel('RGB maximum tile KB floor (10th percentile)')
    ax.set_title('Exploratory global fine-pattern cues; no independent test')
    ax.legend(fontsize=8);fig.tight_layout();fig.savefig(OUT/'evidence_scatter.png',dpi=160);plt.close(fig)
    checks=[]
    for r in manifest:
        if r['label']=='pixel.global' and r['form_verified']:
            result=detect_image(r['image']);stored=values[r['id']]
            assert result['status']=='completed'
            assert abs(result['noise_floor_score']-stored[SCORE_KEY])<1e-10
            assert abs(result['kv_kb_ratio']-stored[RATIO_KEY])<1e-10
            checks.append({'id':r['id'],'live_replay_equal':True,'flagged':result['suspicious_global_fine_pattern']})
    save('runtime_checks.json',checks)
    # Human-readable evidence, including unsuccessful rounds and limits.
    allrounds=json.loads((OUT/'round_results.json').read_text(encoding='utf-8'))
    fam=json.loads((OUT/'family_comparison.json').read_text(encoding='utf-8'))
    lines=['全局扰动四类信号与组合探索结论','',
           '理论与范围见THEORY_AND_PROTOCOL.txt。本实验不是原论文的完整实现，不训练树。',
           '共98个机制限定候选字段；17张核验攻击、13原图组、752正常图；20小图不适用。',
           '现有四家族与新梯度/结构汇总均已比较；阈值、组合在各训练折重新选。','', '各家族在开发集选择的单条件，全部旧材料回放：']
    for r in fam:
        m=r['all_descriptive'];lines.append(f'{r["family"]}:攻击{m["detected"]}/{m["attack_n"]}，正常提示{m["normal_flagged"]}/{m["normal_n"]}。')
    lines+=['','各轮（全部回放 / 分组嵌套规则选择OOF）：']
    for r in allrounds:
        a=r['all_descriptive'];b=r['nested_grouped_oof'];lines.append(f'{r["name"]}:攻击{a["detected"]}/17，正常{a["normal_flagged"]}/752；OOF攻击{b["detected"]}/17，正常{b["normal_flagged"]}/752。')
    m=stats['all_descriptive']
    lines+=['','建议保留宽松双条件：RGB内部KB分块均值p10最大值>=7，且灰度KV/KB响应比>=3.2。',
            f'候选回放：攻击{m["detected"]}/17，正常{m["normal_flagged"]}/752（{m["normal_flag_rate"]:.2%}）。',
            '开发集优化双条件可到17/17与74/752，但阈值贴近最弱样本；推荐版留少量余量并支持任一颜色通道。',
            '三条件熵复核回放略改善，但OOF从14/17降至12/17，因此不采用。',
            '两项残差统计共享KB，存在相关性，不能当成两份统计独立证据。',
            '频率/熵在本轮未提供足够互补；不代表它们对其他攻击类别无用。',
            '不能把回放17/17当作独立高召回证明；固定推荐规则没有未见测试。',
            '弱样本只有一个原图组；继续在这批图上试阈值不能填补泛化证据。',
            '未改正式服务、前端或旧候选。candidate_rule_v2.json单独保存。','',
            '单图：.\\.venv\\Scripts\\python.exe -B tools/global_multifamily_candidate_side.py --image 图片路径',
            '复现组合搜索：tools/compare_global_detectors_side.py；汇总与单图核对：本脚本 --evaluate。']
    (OUT/'RESULTS.txt').write_text('\n'.join(lines),encoding='utf-8')
    print(json.dumps(stats,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--evaluate',action='store_true');parser.add_argument('--image',type=Path)
    args=parser.parse_args()
    if args.evaluate:finalize()
    elif args.image:print(json.dumps(detect_image(args.image),ensure_ascii=False,indent=2))
    else:parser.print_help()
