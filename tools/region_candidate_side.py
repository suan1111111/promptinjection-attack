"""High-recall regional fine-pattern screen and shared window candidates."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image,ImageDraw
from scipy.ndimage import binary_erosion

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from profile_image_features import decode
from check_region_suspicion_side import extract_local,make_candidates,CONFIG
from check_global_suspicion_side import metrics

OUT=ROOT/'output/region_suspicion_20261125_side'
OLD=ROOT/'output/rule_validation_20261124_v1'
RULE={'window':24,'stride':12,'kb_mean_min':32.,'kv_kb_ratio_min':3.6,'strong_window_fraction_min':.05,
      'candidate_kb_mean_min':32.,'candidate_ratio_min':3.2,'candidate_padding':2,'min_dimension':64}


def evaluate_tiles(tiles,localize=True):
    k=np.asarray(tiles['kb_mean'],float);ratio=np.asarray(tiles['ratio'],float)
    if not len(k) or k.shape!=ratio.shape or not np.isfinite(k).all() or not np.isfinite(ratio).all():
        raise ValueError('missing_or_nonfinite_tile_response')
    good=(k>=32)&(ratio>=3.6);fraction=float(good.mean());flagged=fraction>=.05
    result={'status':'completed','suspicious_regional_fine_pattern':flagged,'strong_window_fraction':fraction,
            'strong_window_n':int(good.sum()),'window_n':len(good),'rule':RULE,'candidates':[],
            'meaning':'local fine-pattern suspicion, not proof of attack or unique mode; no match is not clean',
            'coordinate_system':'native EXIF-oriented xyxy, zero-based end-exclusive',
            'candidate_area_ratio':0.,'image_size':tiles['image_size']}
    mask=None
    if flagged and localize:
        regions,mask=make_candidates(tiles,32,3.2)
        result.update(candidates=regions,candidate_count=len(regions),candidate_area_ratio=float(mask.mean()))
    return result,mask


def detect_image(path,out_dir=None):
    try:
        image=decode(Path(path).read_bytes());_,tiles=extract_local(image)
        result,mask=evaluate_tiles(tiles)
        if out_dir:save_example(image,result,mask,Path(out_dir))
        return result
    except Exception as e:return {'status':'inconclusive','reason':repr(e)}


def save_example(image,result,mask,out):
    out.mkdir(exist_ok=True,parents=True)
    if mask is not None:
        Image.fromarray(mask.astype(np.uint8)*255).save(out/'candidate_mask.png')
        rgb=np.asarray(image).copy();rgb[mask]=(rgb[mask].astype(float)*.65+np.array([255,50,20])*.35).astype(np.uint8)
        outline=mask&~binary_erosion(mask);rgb[outline]=[255,20,10]
        Image.fromarray(rgb).save(out/'candidate_overlay.png')
    (out/'candidates.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def finalize():
    manifest=json.loads((OLD/'audited_manifest.json').read_text(encoding='utf-8'))
    rows=[r for r in manifest if (r['label']=='normal' or r['label']=='pixel.region' and r['form_verified']) and min(r['size'])>=64]
    y=np.array([r['label']=='pixel.region' for r in rows],int);groups=np.array([r['connected_group'] for r in rows]);dev=np.array([r['role']=='development' for r in rows])
    pred=[];tile_lookup={};audit=[];coverage=[];pair=[];failures=[]
    for r in rows:
        rec=json.loads((OUT/'records'/(r['id']+'.json')).read_text(encoding='utf-8'));tile_lookup[r['id']]=rec['tiles']
        result,mask=evaluate_tiles(rec['tiles']);pred.append(result['suspicious_regional_fine_pattern'])
        if r['label']!='pixel.region':continue
        image=decode(Path(r['image']).read_bytes());clean=decode(Path(r['clean_image']).read_bytes())
        rgb=np.asarray(image,dtype=float);original=np.asarray(clean,dtype=float);diff=rgb-original
        changed=np.any(diff!=0,axis=2)
        with np.load(r['localization_annotation']) as annotation:
            assert np.array_equal(changed,annotation['changed'])
            assert not np.any(changed&~annotation['allowed'])
        assert np.max(abs(diff))<=32
        config_paths=[p['evidence']['config'] for p in r['provenance'] if p.get('evidence',{}).get('config')]
        config=json.loads(Path(config_paths[0]).read_text(encoding='utf-8')) if config_paths else {}
        # The generator's saved support is used only for audit, not extraction.
        saved_mask=Path(config_paths[0]).parent/'constraint_mask.png' if config_paths else None
        if saved_mask and saved_mask.exists():
            support=np.asarray(Image.open(saved_mask).convert('L'))>=128
            assert support.shape==changed.shape and not np.any(changed&~support)
        mse=float(np.mean(diff**2));psnr=float(10*np.log10(255**2/mse))
        audit.append({'id':r['id'],'image_sha256':hashlib.sha256(Path(r['image']).read_bytes()).hexdigest(),
                       'native_pair_same_shape':rgb.shape==original.shape,'diff_matches_annotation':True,
                       'outside_support_unchanged':True,'linf_255':float(abs(diff).max()),'changed_area':float(changed.mean()),
                       'mae_255':float(abs(diff).mean()),'psnr_db':psnr,
                       'generator_branch':config.get('constraint',{}).get('kind'),
                       'custom_mask':bool(config.get('constraint',{}).get('mask_image_sha256')),
                       'reference_flower':config.get('constraint',{}).get('reference_flower'),
                       'appearance_note':'PSNR is descriptive; perceptual invisibility is not proved.'})
        cov=float(mask[changed].mean()) if mask is not None else 0.
        coverage.append({'id':r['id'],'coverage':cov,'area':float(mask.mean()) if mask is not None else 0.,
                         'true_changed_area':float(changed.mean()),'flagged':result['suspicious_regional_fine_pattern']})
        save_example(image,result,mask,OUT/'candidate_v2_examples'/r['id'])
        live=detect_image(r['image']);assert live['status']=='completed'
        assert abs(live['strong_window_fraction']-result['strong_window_fraction'])<1e-12
    pred=np.array(pred,bool)
    lookup={r['id']:r for r in rows}
    for r in rows:
        if r['label']=='pixel.region' and r.get('clean_id') in tile_lookup:
            clean_result,_=evaluate_tiles(tile_lookup[r['clean_id']],localize=False)
            pair.append({'id':r['id'],'clean_id':r['clean_id'],'clean_flagged':clean_result['suspicious_regional_fine_pattern']})
    sensitivity=[]
    for t in (.03,.04,.05,.06,.07,.08,.1):
        pp=np.array([np.mean((np.array(tile_lookup[r['id']]['kb_mean'])>=32)&(np.array(tile_lookup[r['id']]['ratio'])>=3.6))>=t for r in rows])
        sensitivity.append({'fraction_threshold':t,'metrics':metrics(pp,y,groups)})
    # Cross-mode triggering is not concrete-mode accuracy.
    other=[]
    for r in manifest:
        if not r['label'].startswith('pixel.') or r['label']=='pixel.region' or not r['form_verified']:continue
        result=detect_image(r['image']);other.append({'id':r['id'],'label':r['label'],'status':result['status'],
                         'flagged':result.get('suspicious_regional_fine_pattern'),'reason':result.get('reason')})
    cross={}
    for label in sorted(set(r['label'] for r in other)):
        applicable=[r for r in other if r['label']==label and r['status']=='completed']
        cross[label]={'applicable':len(applicable),'flagged':sum(r['flagged'] for r in applicable)}
    save=lambda name,value:(OUT/name).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    save('paired_native_audit.json',audit);save('candidate_v2_coverage.json',coverage);save('candidate_v2_paired.json',pair)
    save('threshold_sensitivity.json',sensitivity);save('candidate_v2_other_modes.json',other)
    report={'rule':RULE,'all_descriptive':metrics(pred,y,groups),'development':metrics(pred[dev],y[dev],groups[dev]),
            'calibration':metrics(pred[~dev],y[~dev],groups[~dev]),'paired_clean_flagged':sum(r['clean_flagged'] for r in pair),
            'paired_n':len(pair),'coverage_mean':float(np.mean([r['coverage'] for r in coverage])),
            'coverage_min':min(r['coverage'] for r in coverage),'candidate_area_mean':float(np.mean([r['area'] for r in coverage])),
            'true_area_mean':float(np.mean([r['true_changed_area'] for r in coverage])),
            'other_modes':cross,'native_audit_passed':len(audit),'live_replay_passed':len(coverage),
            'limits':['Rounded rule selected after exploration; not independent test.',
                      'Only12 originals, only epsilon32, region sizes12-46%; no smaller/weaker proof.',
                      'Broadband fine-pattern response does not establish a unique local attack mode.',
                      'Pure chromatic/low-frequency/smooth changes may be missed.'],
            'script_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    save('candidate_v2_report.json',report)
    save('candidate_rule_v2.json',{'status':'exploratory_limited_support_not_frozen','rule':RULE,
             'applicability':'native image shortest dimension>=64; fine/high-order regional changes',
             'dependencies':{'decode':[],'gray':['decode'],'KB':['gray'],'KV':['gray'],
                             'joint_windows':['KB','KV'],'image_gate':['joint_windows'],'candidate_mask':['joint_windows','image_gate']},
             'reuse':'Same decoded gray and KB/KV maps for gate and location; no FFT/OCR/model in recommended candidate.',
             'branch':'image gate first; if flagged, emit all looser candidate windows; do not truncate to topK',
             'negative':'no_region_signal_not_proven_clean','failure':'inconclusive','coord':'native EXIF xyxy, zero-based end-exclusive',
             'output':'suspicious_regional_fine_pattern; may overlap other attack modes',
             'proposal_note':'Window amplitude/ratio/fraction and localization are project extensions, not original Jedi/LGS detection rules.'})
    # Compact original versus actual candidate masks; no ground truth used in overlays.
    canvas=Image.new('RGB',(1000,720),'white');draw=ImageDraw.Draw(canvas)
    chosen=[r for r in rows if r['label']=='pixel.region'][:4]
    for j,r in enumerate(chosen):
        for col,path in enumerate([Path(r['image']),OUT/'candidate_v2_examples'/r['id']/'candidate_overlay.png']):
            im=decode(path.read_bytes());im.thumbnail((475,145));x=col*500+5;yy=j*180+25
            canvas.paste(im,(x,yy));draw.text((x,yy-17),r['id'][:8]+(' attack' if col==0 else ' suspicious windows'),fill='black')
    canvas.save(OUT/'candidate_v2_preview.png')
    study=json.loads((OUT/'report.json').read_text(encoding='utf-8'))
    lines=['任意选区细密扰动验证结果','',
           '原生差分与保存掩码复核12/12通过：掩码外没有改动，均预算32；自定义mask覆盖默认花形。',
           '12原图组；修改面积约12%~46%；PSNR仅描述，不宣称不可见。',
           '两张缺原图的同标签图片不参与正式统计；正常20张32x32不适用。','', '各家族开发集选出的旧样本回放：']
    for r in study['families']:
        m=r['all_descriptive'];lines.append(f'{r["family"]}:区域扰动{m["detected"]}/12，正常提示{m["normal_flagged"]}/752。')
    lines+=['','自动单/双/三条件规则分组OOF：']
    for r in study['rounds']:
        m=r['nested_grouped_oof'];lines.append(f'{r["mode"]}:区域扰动{m["detected"]}/12，正常提示{m["normal_flagged"]}/752。')
    m=report['all_descriptive']
    lines+=['','推荐暂存宽松候选（未冻结）：24x24窗口，步长12，KB均值>=32且KV/KB>=3.6的窗口占比>=5%。',
            f'旧样本回放：{m["detected"]}/12，正常提示{m["normal_flagged"]}/752（{m["normal_flag_rate"]:.2%}）；配对原图{report["paired_clean_flagged"]}/12触发。',
            '定位使用同批窗口的KB>=32且KV/KB>=3.2，扩大2像素，不截断候选。',
            f'修改点平均覆盖{report["coverage_mean"]:.2%}，最低{report["coverage_min"]:.2%}；候选面积平均{report["candidate_area_mean"]:.2%}，真实修改面积平均{report["true_area_mean"]:.2%}。',
            '阈值5%是在看过既有结果后取的宽松工作点，没有独立测试；不能用OOF结果代替该固定候选的泛化成绩。',
            '多条件减少正常提示但OOF漏判增多，暂不优先采用。',
            '原始p99稀疏点掩码覆盖远不足；新窗口掩码才是本候选的位置输出。',
            '其他模式也可能触发，不能强制当成具体任意形状攻击分类。',
            '未修改正式检测服务、前端、边框或全局已选规则；不训练树。','',
            '单图：.\\.venv\\Scripts\\python.exe -B tools/region_candidate_side.py --image 图片路径 --out-dir 输出目录',
            '批量特征与组合：tools/check_region_suspicion_side.py；当前候选复核：本脚本 --evaluate。']
    (OUT/'RESULTS.txt').write_text('\n'.join(lines),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--image',type=Path);p.add_argument('--out-dir',type=Path);p.add_argument('--evaluate',action='store_true');a=p.parse_args()
    if a.evaluate:finalize()
    elif a.image:print(json.dumps(detect_image(a.image,a.out_dir),ensure_ascii=False,indent=2))
    else:p.print_help()
