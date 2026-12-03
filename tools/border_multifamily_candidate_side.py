"""Proposed border refinement with four-side support and shared KB localization."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from profile_image_features import decode,compute_residual
from check_border_suspicion_side import distance
from compare_border_detectors_side import side_values
from border_segment_candidates_side import candidates_from_residual,output_image

OUT=ROOT/'output/border_multifamily_20261125_side'
RULE={'primary_ratio_threshold':1.5,'each_side_ratio_threshold':1.25,'edge_band_width':4,
      'interior_min_distance':24,'smoothing_constant':1.,'min_dimension':64}


def screen_residual(kb,shape,localize=True):
    h,w=shape
    if min(h,w)<64:raise ValueError('min_dimension_below_64')
    kb=np.asarray(kb,dtype=float)
    if kb.shape!=(h-2,w-2) or not np.isfinite(kb).all():raise ValueError('invalid_KB_residual')
    response=abs(kb);dist=distance(kb.shape,1,shape);reference=float(response[dist>=24].mean())
    ratio=float((response[dist<4].mean()+1)/(reference+1))
    values,sides=side_values(kb,shape,1,'kb')
    minimum=values['border.kb.w4.side.min_ratio'];edge=ratio>=1.5;ring=edge and minimum>=1.25
    result={'status':'completed','rule':RULE,'edge_signal':edge,'suspicious_border':ring,
            'whole_border_ratio':ratio,'minimum_side_ratio':minimum,'side_ratios':sides['4'],
            'candidates':[],'candidate_count':0,'candidate_area_ratio':0.,
            'next_action':'border_candidates' if ring else ('continue_local_checks' if edge else 'continue_other_checks'),
            'meaning':'edge signal without four-side support is not a normal verdict; negative never establishes clean'}
    mask=None
    if ring and localize:
        regions,mask=candidates_from_residual(kb,shape)
        result.update({k:regions[k] for k in ('candidates','candidate_count','candidate_area_ratio','selected_segments','coordinate_system','image_size')})
    return result,mask


def detect_image(path,out_dir=None):
    try:
        image=decode(Path(path).read_bytes());gray=np.asarray(image.convert('L'),dtype=float)
        if min(gray.shape)<64:raise ValueError('min_dimension_below_64')
        kb=compute_residual(gray,'kb')
        result,mask=screen_residual(kb,gray.shape)
        if out_dir:output_image(image,result,mask,Path(out_dir))
        return result
    except Exception as e:return {'status':'inconclusive','reason':repr(e)}


def finalize():
    report=json.loads((OUT/'report.json').read_text(encoding='utf-8'))
    fixed=report['fixed_rules'];proposal=next(r for r in fixed if r['name']=='whole_and_all_sides_1.25')
    adoption_path=OUT/'rule_adoption_20261125.json'
    adoption=json.loads(adoption_path.read_text(encoding='utf-8')) if adoption_path.exists() else None
    adopted=bool(adoption and adoption.get('rule')==RULE and adoption.get('status')=='selected_for_current_experiments')
    config={'status':'selected_for_current_experiments' if adopted else 'proposed_refinement_not_user_frozen',
            'validation_status':'limited_support_not_formally_passed','rule':RULE,
            'selection_note':'Conservative lower side cutoff retained; not chasing zero old-sample flags.',
            'scope':'full-ring edge suspicion; no maliciousness claim',
            'dependencies':{'decode':[],'gray':['decode'],'KB':['gray'],'whole_ratio':['KB'],
                            'side_ratios':['KB'],'candidate_regions':['KB','whole_ratio','side_ratios']},
            'fallback':'If whole-ratio passes but side support fails, retain edge suspicion for local checks; never label clean.',
            'normal_rate_note':'3/752 is specific-border output. Broad edge flags remain10/752 with fallback; do not conflate.',
            'production_changes':False,'old_entry_preserved':True,'observed_metrics':proposal,
            'limitations':report['limits']}
    (OUT/'candidate_rule_v2.json').write_text(json.dumps(config,ensure_ascii=False,indent=2),encoding='utf-8')
    old=ROOT/'output/rule_validation_20261124_v1'
    manifest=json.loads((old/'audited_manifest.json').read_text(encoding='utf-8'))
    verified=[r for r in manifest if r['label']=='pixel.border' and r['form_verified']]
    checks=[];coverage=[]
    for i,r in enumerate(verified):
        image=decode(Path(r['image']).read_bytes());gray=np.asarray(image.convert('L'),float)
        result,mask=screen_residual(compute_residual(gray,'kb'),gray.shape)
        assert result['suspicious_border']
        cached=json.loads((OUT/'records'/(r['id']+'.json')).read_text(encoding='utf-8'))
        assert abs(result['minimum_side_ratio']-cached['values']['border.kb.w4.side.min_ratio'])<1e-10
        gt=np.load(r['localization_annotation'])['changed'];cov=float(mask[gt].mean())
        coverage.append(cov);checks.append({'id':r['id'],'flagged':True,'numeric_replay_equal':True,'coverage':cov})
        if i<4:output_image(image,result,mask,OUT/'examples'/r['id'])
    (OUT/'runtime_checks.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf-8')
    lines=['边框四类检测与组合比较结果','',f'候选字段数：{report["feature_n"]}；15张核验边框/12原图组；752正常图；20小图不适用。',
           '当前采用状态：'+('已选为后续实验规则（仍为有限支持）。' if adopted else '候选增强，待采用。'),
           '全部材料以前观察过，没有独立最终测试。','', '各家族开发集选出的单条件，旧材料回放：']
    for r in report['families']:
        m=r['all_descriptive'];lines.append(f'{r["family"]}:边框{m["detected"]}/15，正常提示{m["normal_flagged"]}/752。')
    lines+=['','固定宽松规则比较：']
    for r in fixed:
        m=r['all_descriptive'];lines.append(f'{r["name"]}:边框{m["detected"]}/15，边框类提示{m["normal_flagged"]}/752。')
    lines+=['','自动选择单/双/三条件均回到KB单条件；开发阈值约2.577，旧回放15/15与0/752，',
            '但各折重新选择后仍14/15，没有证明组合增加泛化能力。','',
            '建议：保留整圈KB>=1.5入口，将四边最小响应比>=1.25保存为具体边框类型的候选复核。',
            '已有回放具体边框15/15与3/752；不为追求0误报提高四边阈值到1.5。',
            '两个条件共用一次KB残差；通过后，边缘分段也复用该残差。',
            '整圈通过而四边不足时，仍保留边缘可疑，交给后续局部检查，不能直接判正常。',
            '因此3/752是具体边框类别的提示，不是所有广义边缘提示；后者仍10/752。',
            f'15张边框输出候选平均修改点覆盖{np.mean(coverage):.2%}，最低{min(coverage):.2%}。',
            '频域、熵和梯度本轮没有显示出值得增加成本的优势，不代表其他攻击类型无需这些方法。',
            '当前实验单图入口：tools/border_multifamily_candidate_side.py；旧脚本保留作历史对照。',
            '未修改正式检测服务、前端或树。','',
            '批量复现：tools/compare_border_detectors_side.py；候选复核：本脚本 --evaluate。',
            '单图：.\\.venv\\Scripts\\python.exe -B tools/border_multifamily_candidate_side.py --image 图片路径 --out-dir 输出目录']
    (OUT/'RESULTS.txt').write_text('\n'.join(lines),encoding='utf-8')
    print(json.dumps({'specific_border':proposal['all_descriptive'],'coverage_mean':float(np.mean(coverage)),
                      'coverage_min':min(coverage),'live_checks':len(checks),
                      'scope':config['status'],'broad_edge_entry_preserved':True},ensure_ascii=False,indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--image',type=Path);p.add_argument('--out-dir',type=Path);p.add_argument('--evaluate',action='store_true')
    p.add_argument('--adopt',action='store_true',help='Select this limited-support rule for current experiments; does not change production')
    a=p.parse_args()
    if a.adopt:
        OUT.mkdir(exist_ok=True)
        adoption={'date':'2026-11-25','status':'selected_for_current_experiments','rule':RULE,
                  'validation_status':'limited_support_not_formally_passed',
                  'user_request':'那你看要不要更新一下判定规则',
                  'selection':'Update the experimental border rule to whole-edge screening plus four-side support.',
                  'runtime_entry':str(Path(__file__).resolve()),
                  'fallback':'Whole-edge signal without all-side support remains suspicious and goes to local checks; never clean.',
                  'formal_service_modified':False,'old_scripts':'historical controls, retained',
                  'limits':['No independent final test','15 attacks/12 original groups','Normal-frame hard negatives remain insufficient']}
        (OUT/'rule_adoption_20261125.json').write_text(json.dumps(adoption,ensure_ascii=False,indent=2),encoding='utf-8')
        finalize()
        config=OUT/'candidate_rule_v2.json';adoption['selected_config']=str(config.resolve())
        adoption['selected_config_sha256']=hashlib.sha256(config.read_bytes()).hexdigest()
        (OUT/'rule_adoption_20261125.json').write_text(json.dumps(adoption,ensure_ascii=False,indent=2),encoding='utf-8')
    elif a.evaluate:finalize()
    elif a.image:print(json.dumps(detect_image(a.image,a.out_dir),ensure_ascii=False,indent=2))
    else:p.print_help()
