"""Native-image edge candidates; independent side experiment, no attack attribution."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tools'))
from profile_image_features import decode, compute_residual
from check_border_suspicion_side import distance

OUT = ROOT/'output/border_segment_candidates_20261125_side'
CONFIG = {'version':'edge-segments-v1','min_dimension':64,'bands':[[0,8],[8,16],[16,24]],
          'segment_length':32,'stride':16,'padding':2,'ratio_threshold':1.5,
          'reference_min_distance':24,'smoothing_constant':1.0}


def starts(length, size, stride):
    size=min(length,size)
    return sorted(set(list(range(0,length-size+1,stride))+[length-size]))


def candidates_from_residual(residual, image_shape, config=None):
    """Reuse signed or absolute VALID 3x3 KB residual; returns JSON metadata + union mask.

    All coordinates refer to decoded native image; xyxy is zero-based, end-exclusive.
    Ground-truth masks and paired clean images are never consulted here.
    """
    cfg={**CONFIG,**(config or {})}
    h,w=map(int,image_shape)
    if min(h,w)<cfg['min_dimension']:
        raise ValueError('min_dimension_below_64')
    response=np.abs(np.asarray(residual,dtype=float))
    if response.shape!=(h-2,w-2) or not np.isfinite(response).all():
        raise ValueError('Expected finite valid KB residual with shape (height-2,width-2)')
    if cfg['ratio_threshold']<=1 or cfg['stride']<=0 or cfg['segment_length']<cfg['stride']:
        raise ValueError('Invalid candidate parameters')
    dist=distance(response.shape,1,(h,w))
    inner=response[dist>=cfg['reference_min_distance']]
    if not inner.size:
        raise ValueError('No inner reference area')
    baseline=float(inner.mean()); smooth=cfg['smoothing_constant']
    whole_ratio=float((response[dist<4].mean()+smooth)/(baseline+smooth))
    candidates=[]; active_segments=[]
    mask=np.zeros((h,w),bool)
    for side in ('top','bottom','left','right'):
        length=w if side in ('top','bottom') else h
        for lo,hi in cfg['bands']:
            selected=[]
            for start in starts(length,cfg['segment_length'],cfg['stride']):
                end=min(length,start+cfg['segment_length'])
                if side=='top': box=[start,lo,end,hi]
                elif side=='bottom': box=[start,h-hi,end,h-lo]
                elif side=='left': box=[lo,start,hi,end]
                else: box=[w-hi,start,w-lo,end]
                x1,y1,x2,y2=box
                # Residual center (0,0) maps to original pixel (1,1).
                values=response[max(0,y1-1):min(h-2,y2-1),max(0,x1-1):min(w-2,x2-1)]
                if not values.size:
                    continue
                ratio=float((values.mean()+smooth)/(baseline+smooth))
                if ratio>=cfg['ratio_threshold'] and values.max()>0:
                    selected.append({'start':start,'end':end,'ratio':ratio,'box_xyxy':box})
            active_segments.extend({'side':side,'depth_band':[lo,hi],**s} for s in selected)
            # Merge overlapping adjacent windows only on the same side and depth.
            groups=[]
            for s in selected:
                if groups and s['start']<=groups[-1]['end']:
                    groups[-1]['end']=max(groups[-1]['end'],s['end'])
                    groups[-1]['scores'].append(s['ratio'])
                else:
                    groups.append({'start':s['start'],'end':s['end'],'scores':[s['ratio']]})
            for g in groups:
                a,b=g['start'],g['end'];p=cfg['padding']
                if side=='top': box=[a,lo,b,hi]
                elif side=='bottom':box=[a,h-hi,b,h-lo]
                elif side=='left':box=[lo,a,hi,b]
                else:box=[w-hi,a,w-lo,b]
                x1,y1,x2,y2=box
                box=[max(0,x1-p),max(0,y1-p),min(w,x2+p),min(h,y2+p)]
                x1,y1,x2,y2=box;mask[y1:y2,x1:x2]=True
                candidates.append({'side':side,'depth_band':[lo,hi],'box_xyxy':box,
                                   'score':max(g['scores']),'mean_segment_ratio':float(np.mean(g['scores'])),
                                   'segment_count':len(g['scores'])})
    candidates.sort(key=lambda r:(-r['score'],r['box_xyxy']))
    for rank,c in enumerate(candidates,1):c['rank']=rank
    result={'status':'completed','image_size':[w,h],'config':cfg,
            'coordinate_system':'native EXIF-oriented pixels; zero-based xyxy; end-exclusive',
            'inner_reference_mean_abs_kb':baseline,'whole_border_ratio':whole_ratio,
            'whole_border_signal':whole_ratio>=1.5,'has_edge_candidates':bool(candidates),
            'candidates':candidates,'selected_segments':active_segments,
            'candidate_count':len(candidates),'candidate_area_ratio':float(mask.mean()),
            'meaning':'edge anomaly candidates, not proof of modification or attack; whole-border signal does not gate local candidates',
            'dependencies':['decode','gray_0_255','KB_valid_residual','shared_inner_reference','segment_summaries']}
    return result,mask


def extract(path, config=None):
    image=decode(Path(path).read_bytes())
    if min(image.size)<CONFIG['min_dimension']:
        return image,None,{'status':'inconclusive','reason':'min_dimension_below_64'},None
    residual=compute_residual(np.asarray(image.convert('L'),dtype=float),'kb')
    result,mask=candidates_from_residual(residual,(image.height,image.width),config)
    return image,residual,result,mask


def output_image(image,result,mask,directory):
    directory.mkdir(parents=True,exist_ok=True)
    if mask is not None:
        Image.fromarray(mask.astype(np.uint8)*255).save(directory/'candidate_mask.png')
        tint=np.asarray(image).copy()
        tint[mask]=(tint[mask].astype(float)*.55+np.array([255,60,30])*.45).astype(np.uint8)
        overlay=Image.fromarray(tint);draw=ImageDraw.Draw(overlay)
        for c in result['candidates']:
            x1,y1,x2,y2=c['box_xyxy']
            draw.rectangle((x1,y1,x2-1,y2-1),outline=(255,20,10),width=1)
        overlay.save(directory/'candidate_overlay.png')
        result={**result,'mask_path':str(directory/'candidate_mask.png'),
                'overlay_path':str(directory/'candidate_overlay.png')}
    (directory/'candidates.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')


def evaluate():
    OUT.mkdir(exist_ok=True)
    source=ROOT/'output/rule_validation_20261124_v1/audited_manifest.json'
    rows=json.loads(source.read_text(encoding='utf-8'))
    rows=[r for r in rows if r['label']=='normal' or (r['label']=='pixel.border' and r['form_verified'])]
    results=[];sweep={str(t):[] for t in (1.25,1.5,2.)};failures=[];picture_ids=[]
    for i,r in enumerate(rows):
        try:
            image,residual,rec,mask=extract(r['image'])
            if mask is None:
                results.append({'id':r['id'],'label':r['label'],**rec})
                continue
            gt=np.load(r['localization_annotation'])['changed'] if r['label']=='pixel.border' else None
            for threshold in (1.25,1.5,2.):
                if threshold==1.5: info,cm=rec,mask
                else:info,cm=candidates_from_residual(residual,(image.height,image.width),{'ratio_threshold':threshold})
                item={'id':r['id'],'label':r['label'],'group':r['connected_group'],'role':r['role'],
                      'candidate_count':info['candidate_count'],'area_ratio':info['candidate_area_ratio'],
                      'has_candidates':info['has_edge_candidates']}
                if gt is not None:
                    item.update(changed_pixel_coverage=float(cm[gt].mean()),
                                modified_pixels=int(gt.sum()),candidate_pixels=int(cm.sum()),
                                candidate_precision=float((cm&gt).sum()/cm.sum()) if cm.any() else 0.)
                sweep[str(threshold)].append(item)
            results.append({'id':r['id'],'label':r['label'],'group':r['connected_group'],'image':r['image'],**rec})
            # Persist candidates/masks for every supported image; reuse the same residual.
            output_image(image,rec,mask,OUT/'images'/r['id'])
            if r['label']=='pixel.border' and len(picture_ids)<4:
                picture_ids.append(r['id'])
        except Exception as e:
            failures.append({'id':r['id'],'image':r['image'],'error':repr(e)})
        if i%100==0:print('processed',i+1,'/',len(rows),flush=True)
    stats={}
    for threshold,items in sweep.items():
        attack=[r for r in items if r['label']=='pixel.border'];normal=[r for r in items if r['label']=='normal']
        stats[threshold]={'attack_n':len(attack),'normal_n':len(normal),
                          'attack_with_candidates':sum(r['has_candidates'] for r in attack),
                          'attack_coverage_mean':float(np.mean([r['changed_pixel_coverage'] for r in attack])),
                          'attack_coverage_min':min(r['changed_pixel_coverage'] for r in attack),
                          'attack_coverage_ge90_n':sum(r['changed_pixel_coverage']>=.9 for r in attack),
                          'attack_area_mean':float(np.mean([r['area_ratio'] for r in attack])),
                          'attack_candidate_count_mean':float(np.mean([r['candidate_count'] for r in attack])),
                          'normal_with_candidates':sum(r['has_candidates'] for r in normal),
                          'normal_area_mean':float(np.mean([r['area_ratio'] for r in normal])),
                          'normal_candidate_count_mean':float(np.mean([r['candidate_count'] for r in normal]))}
    save=lambda name,data:(OUT/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    save('records.json',results);save('threshold_comparison.json',stats);save('coverage_per_image.json',sweep)
    save('report.json',{'config':CONFIG,'threshold_comparison':stats,'failures':failures,
                        'inconclusive':[r for r in results if r['status']!='completed'],
                        'attack_original_groups':len(set(r['group'] for r in sweep['1.5'] if r['label']=='pixel.border')),
                        'limits':['Previously exposed samples; exploratory, not independent final test.',
                                  'Candidate presence is not an attack verdict or the old whole-border rule.',
                                  'Broad normal edge texture can yield many candidates.',
                                  'Search scope is outer 24 native pixels; minimum image dimension 64.',
                                  'Only valid grayscale KB residual; pure chromatic or smooth changes may be weak.',
                                  'Candidates overlap; use union mask for area, not sum of box areas.'],
                        'script_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                        'source_manifest_sha256':hashlib.sha256(source.read_bytes()).hexdigest()})
    canvas=Image.new('RGB',(1000,640),'white');draw=ImageDraw.Draw(canvas)
    for j,identifier in enumerate(picture_ids):
        row=next(r for r in rows if r['id']==identifier)
        for column,path in enumerate([Path(row['image']),OUT/'images'/identifier/'candidate_overlay.png']):
            im=decode(path.read_bytes());im.thumbnail((480,260))
            x=column*500+5;y=j*160+22;im.thumbnail((480,135));canvas.paste(im,(x,y))
            draw.text((x,y-15),identifier[:8]+(' original' if column==0 else ' edge candidates'),fill='black')
    canvas.save(OUT/'preview.png')
    (OUT/'README.txt').write_text(
        '边缘分段异常候选：不区分文字、贴片、像素扰动。\n'
        '沿用项目KB残差，原生尺寸，最短边>=64。按外侧0~8、8~16、16~24像素三层扫描四边。\n'
        '窗口沿边长32像素、步长16；局部残差均值相对全图内部均值的比值>=1.5即保留。\n'
        '比值分子分母各加1；内部参考距离边缘>=24；相邻窗口仅在同边同层合并，外扩2像素。\n'
        '先算一次KB残差，各段和各阈值共享；整圈边框规则不作为候选门槛。\n'
        '坐标为EXIF方向校正后原生图xyxy，右/下端不包含。候选可重叠，覆盖面积按并集算。\n'
        '每张图images/<id>/含candidates.json、candidate_mask.png、candidate_overlay.png。\n'
        '有候选不是判攻击；正常图片边缘也可能有候选。无候选不能判正常。\n'
        '旧1.5倍整圈规则的正常提示率不能用于本局部分段规则。\n'
        '覆盖统计是既有15张、12原图组的探索回放，不是新独立测试。缺少其他来源、弱扰动局部边缘标注。\n\n'
        '批量复现：.\\.venv\\Scripts\\python.exe -B tools/border_segment_candidates_side.py --evaluate\n'
        '单图：.\\.venv\\Scripts\\python.exe -B tools/border_segment_candidates_side.py --image 图片路径 --out-dir 输出目录\n',encoding='utf-8')
    print(json.dumps({'stats':stats,'failures':failures,'out':str(OUT)},ensure_ascii=False,indent=2),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--image',type=Path)
    parser.add_argument('--out-dir',type=Path);parser.add_argument('--evaluate',action='store_true')
    args=parser.parse_args()
    if args.evaluate:evaluate()
    elif args.image:
        try:
            image,_,result,mask=extract(args.image)
            if args.out_dir:output_image(image,result,mask,args.out_dir)
        except Exception as e:result={'status':'inconclusive','reason':repr(e)}
        print(json.dumps(result,ensure_ascii=False,indent=2))
    else:parser.print_help()
