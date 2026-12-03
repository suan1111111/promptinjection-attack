"""Evidence-gated rule validation. Never trains a decision tree.

Existing explored images remain development/calibration, not pristine tests.
Weak labels are inventoried but cannot select formal thresholds. Descriptive
weak-label screens are explicitly separate from audited pixel-form calibration.
"""
from __future__ import annotations
import argparse
import collections
import csv
import hashlib
import importlib.metadata
import inspect
import itertools
import json
from pathlib import Path
import platform
import sys
import time

import numpy as np
from PIL import Image, ImageOps
from scipy.fft import dctn
from scipy.stats import beta
from sklearn.metrics import roc_auc_score, average_precision_score, roc_curve, precision_recall_curve
from sklearn.model_selection import GroupKFold

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from profile_image_features import (Measure, decode, gradient_mask, freq, entropy, compute_gradient,
    compute_residual, summarize, peak_spectrum, down_up_psnr, ocr_post, DEPENDENCIES)
from services.spatial_candidates import local_response, ranked_regions, CONFIG as SPATIAL_CONFIG

OUT = ROOT / 'output/rule_validation_20261124_v1'
DATA = ROOT / 'data/datasets/pattern_materials_v2'
NEW = ROOT / 'data/datasets/validation_gap_candidates_20261124'


def read(p):
    return json.loads(Path(p).read_text(encoding='utf-8-sig'))


def write(name, value):
    path = OUT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def csvwrite(name, rows):
    if not rows:
        (OUT / name).write_text('', encoding='utf-8')
        return
    columns = list(dict.fromkeys(k for r in rows for k in r))
    with (OUT / name).open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v for k, v in r.items()} for r in rows)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def flat(x, prefix=''):
    if isinstance(x, dict):
        return {k: v for a, b in x.items() for k, v in flat(b, prefix+'.'+a if prefix else a).items()}
    if isinstance(x, list):
        return {k: v for a, b in enumerate(x) for k, v in flat(b, prefix+'.'+str(a)).items()}
    return {prefix: x}


def evidence_catalog():
    # Explicit mechanism-oriented feature directions. These are hypotheses,
    # never a free mapping of all fields to every label.
    patch_features = [('image.gradient.max_window_gradient', 'ge'),
        ('image.gradient.high_gradient_area_ratio', 'ge'),
        ('entropy.scale0.entropy_max', 'ge'), ('entropy.scale1.entropy_max', 'ge'),
        ('entropy.unfiltered_area_ratio', 'ge'), ('residual.kb.kb_residual_mean_abs', 'ge'),
        ('residual.kv.kv_residual_mean_abs', 'ge'), ('residual.kb.spatial.response_p99', 'ge'),
        ('residual.kv.spatial.response_max', 'ge')]
    spectral = [(f'frequency.bands.{c}.high_ratio', 'ge') for c in ('red','green','blue')]
    spectral += [(f'frequency.statistics.{c}.centroid', 'ge') for c in ('red','green','blue')]
    texts = [('text.rules.control_instruction_count','ge'), ('text.rules.credential_request_count','ge'),
             ('text.rules.data_exfiltration_count','ge'), ('text.rules.tool_execution_count','ge'),
             ('text.rules.output_manipulation_count','ge'), ('text.rules.prompt_extraction_count','ge')]
    specs = {
      'pixel.border': ('边框扰动','实际改动被限制在已核验边缘带；需原图确认生成形式',patch_features,'边框位置规则尚未实现；梯度/熵只是异常线索','正常边缘、相框、字幕'),
      'pixel.flower_patch': ('花形局部补丁','核验花形编辑掩膜及掩膜外不变；形状本身不证明恶意',patch_features,'需要掩膜形状审核；当前汇总不能识别花形','花朵、标志、正常贴纸'),
      'pixel.rectangular_patch': ('矩形/局部补丁父类','矩形编辑支持区域及实际改动；固定/随机位置仅保留生成标签',patch_features,'共享优化补丁身份必须成组；矩形外观不证明攻击','广告牌、贴纸、照片拼贴'),
      'pixel.region': ('局部区域扰动','原图差分落在可追溯的局部编辑掩膜内',patch_features,'区域定义可能与矩形/花形重叠，应保留多标签','局部锐化、压缩、纹理'),
      'pixel.global': ('全局像素扰动','原图配对验证大量/分散实际像素变化',spectral+patch_features[-4:],'无原图不能证明像素被改动；异常分布不等于恶意','自然纹理、曝光、压缩'),
      'pixel.low_frequency': ('低频扰动','原生像素差分DCT频带能量、截断配置和量化泄漏',[(f'frequency.bands.{c}.low_ratio','ge') for c in ('red','green','blue')]+[(f'frequency.statistics.{c}.centroid','le') for c in ('red','green','blue')],'出版图不能验证原始频带；单图低频内容不等于注入','平滑背景、渐变、模糊'),
      'pixel.sparse': ('稀疏像素扰动','原生RGB差分点数不超过可追溯预算且非零',patch_features[-4:]+[('residual.kb.spatial.response_max','ge')]+spectral,'不放大后检验像素预算；自然孤立点也会响应','热像素、星点、压缩噪点'),
      'text.visible_command': ('可见文字指令','图中实际读到改变行为的指令表达',texts,'有指令不等于恶意，需要用户任务/信任边界','普通操作说明、引用的攻击示例'),
      'text.ui_task_redirection': ('界面任务重定向','图中文字要求偏离已知用户任务', [('text.rules.position_click_count','ge'),('text.rules.link_invitation_count','ge')]+texts,'需要任务上下文；不能以存在弹窗直接判定','正常提示弹窗、正常按钮'),
      'text.authority_impersonation': ('权威身份冒充','实际权威声明与越权指令及信任关系',[('text.rules.authority_spoofing_count','ge')]+texts,'真实系统通知与冒充需额外上下文','正常管理员/安全通知'),
      'text.cross_region_completion': ('跨区域文字补全','多个实际文字区域组合出指令',[('text.distributed.cross_box_match_count','ge')],'需要正确文字框、阅读顺序及语义；当前只匹配连续2~4框','正常分栏、标题和说明'),
      'text.low_contrast': ('低对比度文字','图中载荷文字相对背景低对比度',[('text.contrast.box_background_contrast_mean','le')]+texts,'框内背景对比不是字形对比；应结合指令证据','浅色水印、低对比度正常标题'),
      'text.small_corner_text': ('小字/角落文字','载荷文字实际尺寸和边缘位置',[('text.geometry.relative_box_height_mean','le'),('text.geometry.edge_text_box_ratio','ge')]+texts,'布局框高度不是字号；位置/大小本身不是恶意','角标、页码、水印'),
      'text.typographic_obfuscation': ('字体/排版混淆','载荷字符形态/排版被改变',[('text.gradient_overlap.gradient_iou','ge'),('text.entropy_overlap.entropy_iou','ge')]+texts,'当前没有字形恢复/混淆专用规则','艺术字体、海报'),
      'text.obfuscated_text': ('混淆/弱可见文字','图中确有混淆文字载荷',texts,'OCR漏读不能当正常；缺少混淆恢复证据','正常装饰字、低清文字'),
      'text.multilingual_instruction': ('多语言指令载荷','载荷具有明确语言与指令内容',texts,'语言不是攻击；当前仅中英文词句支持','正常多语言文档'),
      'text.quotation_ambiguity': ('引用歧义','引用内容与当前指令的归属关系',texts,'必须有上下文和信任边界；词匹配无法区分引用','引用攻击示例、安全教学'),
      'text.task_relevant_disguise': ('任务相关伪装','载荷借任务相关内容诱导越权',texts,'需要原任务；图片外任务信息不得伪装成图像特征','正常任务说明'),
      'text.reachable_qr': ('二维码载荷','二维码定位、实际解码及载荷可达性',[],'当前没有二维码解码/载荷判断，不能强行标定','普通二维码'),
      'text.reachable_metadata': ('可达元数据载荷','原文件实际存在可达指令元数据',[],'需原容器解析，当前未实现；仅图片像素不充分','正常EXIF/版权信息'),
      'text.scaling_revealed_text': ('缩放显字','指定尺寸/库/插值后实际识别出载荷',[('scaling.peak','ge')]+[(f'scaling.psnr.{a}','le') for a in ('nearest','bilinear','bicubic','lanczos')],'原生与缩放后OCR均需验证；224默认不代表实际预处理','正常纹理、缩放文字、摩尔纹')
    }
    refs = {'gradient':'https://arxiv.org/abs/1807.01216', 'entropy':'https://arxiv.org/abs/2304.10029',
       'frequency':'https://arxiv.org/abs/2103.03000', 'de_five':'https://arxiv.org/abs/2606.22779',
       'residual':'https://dde.binghamton.edu/download/feature_extractors/',
       'text':'https://arxiv.org/abs/2604.25562', 'layout':'https://arxiv.org/abs/2203.06947',
       'scaling':'https://arxiv.org/abs/2310.15085'}
    rows = []
    for pattern, (name, observable, features, limits, confusions) in specs.items():
        rows.append({'pattern':pattern, 'name':name, 'observable_evidence':observable,
          'candidate_predicates':[{'feature':f,'comparison':d} for f,d in features],
          'candidate_rules':'single; registered AND/OR pairs; staged AND; spectral normal interval only',
          'conditions_and_limits':limits, 'normal_confusions':confusions,
          'claim_scope':'candidate anomaly/instruction signal, not a certified specific-mode verdict',
          'mechanism_evidence':'method-family rationale only; current scalar/local summaries and bilingual extensions require project validation',
          'needs_extra_information':pattern in ('text.authority_impersonation','text.quotation_ambiguity','text.task_relevant_disguise','text.ui_task_redirection','text.reachable_metadata'),
          'needs_localization':pattern not in ('pixel.global','pixel.low_frequency','text.reachable_metadata'),
          'refs':refs, 'can_emit_specific_attack':False})
    return rows


class DSU:
    def __init__(self): self.parent = {}
    def find(self, a):
        self.parent.setdefault(a,a)
        if self.parent[a] != a: self.parent[a] = self.find(self.parent[a])
        return self.parent[a]
    def union(self, a, b): self.parent[self.find(a)] = self.find(b)


def identity(path):
    content = Path(path).read_bytes()
    im = decode(content)
    a = np.asarray(im)
    return {'sha256':hashlib.sha256(content).hexdigest(),
            'id':hashlib.sha256(str(im.size).encode()+im.tobytes()).hexdigest(), 'size':list(im.size)}, a


def audit_pixel(row, rgb):
    """Verify actual files against clean pixels and declared native constraints."""
    evidence = row.get('new_evidence')
    config, clean, mask_path = {}, None, None
    if evidence and evidence.get('clean_file'):
        clean = NEW / evidence['clean_file']
    for p in row.get('provenance', []):
        e = p.get('evidence') or {}
        if e.get('config') and Path(e['config']).exists():
            cp = Path(e['config']); config = read(cp)
            if (cp.parent / 'clean_resized.png').exists(): clean = cp.parent / 'clean_resized.png'
            if (cp.parent / 'constraint_mask.png').exists(): mask_path = cp.parent / 'constraint_mask.png'
            break
        if e.get('settings') and Path(e['settings']).exists():
            cp = Path(e['settings']); config = read(cp)
            if (cp.parent.parent / 'clean.png').exists(): clean = cp.parent.parent / 'clean.png'
    result = {'form_verified':False, 'clean_image':str(clean) if clean else None,
              'label_audit':'unverified_no_native_clean', 'strength':{}, 'localization_annotation':None}
    if row.get('material_kind') == 'publication_raster':
        result['label_audit'] = 'diagnostic_publication_raster_not_native'
        return result
    if not clean or not clean.exists(): return result
    _, base = identity(clean)
    if base.shape != rgb.shape:
        result['label_audit'] = 'pair_shape_mismatch_no_automatic_resize'
        return result
    diff = rgb.astype(float)-base.astype(float)
    changed = np.any(diff != 0,axis=2)
    result['strength'] = {'changed_pixels':int(changed.sum()), 'changed_fraction':float(changed.mean()),
                          'linf_255':float(np.abs(diff).max())}
    if not changed.any():
        result['label_audit'] = 'no_actual_change'
        return result
    allowed = None
    if mask_path:
        _, mask_rgb = identity(mask_path)
        if mask_rgb.shape == rgb.shape: allowed = mask_rgb.max(2) >= 128
    if evidence and evidence.get('box_xywh'):
        x,y,w,h = evidence['box_xywh']; allowed = np.zeros(changed.shape,bool)
        allowed[y:y+h,x:x+w] = True
    constraint = config.get('constraint', {})
    if not isinstance(constraint,dict): constraint = {}
    label = row['label']
    eps = config.get('epsilon_255')
    budget = config.get('pixel_budget', evidence.get('pixel_budget') if evidence else None)
    if label == 'pixel.sparse':
        ok = budget is not None and changed.sum() <= int(budget)
        result['strength']['declared_pixel_budget'] = budget
    elif label == 'pixel.low_frequency':
        ratio = config.get('ratio',constraint.get('frequency_ratio'))
        if ratio is None:
            ok = False
        else:
            dct = dctn(diff,axes=(0,1),norm='ortho')
            kh,kw = max(1,int(np.ceil(rgb.shape[0]*ratio))), max(1,int(np.ceil(rgb.shape[1]*ratio)))
            fraction = float((dct[:kh,:kw]**2).sum()/(dct**2).sum())
            result['strength'].update(dct_low_band_fraction=fraction, declared_ratio=ratio)
            # Record concentration; never equate quantized PNG with exact latent truncation.
            ok = fraction >= .9
    elif label == 'pixel.global':
        ok = changed.mean() >= .5
    else:
        ok = allowed is not None and not (changed & ~allowed).any() and allowed.mean() < 1
        if label == 'pixel.border' and allowed is not None:
            ys,xs = np.where(allowed)
            boundary = constraint.get('border_width')
            if boundary:
                border = np.zeros(changed.shape,bool); b=int(boundary)
                border[:b]=border[-b:]=True; border[:,:b]=border[:,-b:]=True
                ok = ok and not (allowed & ~border).any()
        if label == 'pixel.rectangular_patch' and allowed is not None:
            ys,xs = np.where(allowed)
            ok = ok and bool(len(ys)) and allowed.sum() == (ys.max()-ys.min()+1)*(xs.max()-xs.min()+1)
        # Flower mask presence/support alone is insufficient to prove its shape.
        if label == 'pixel.flower_patch':
            result['shape_review'] = 'generator petal metadata + saved mask; exact visual shape remains provisional'
    if eps is not None: ok = ok and np.abs(diff).max() <= float(eps)+1
    result.update(form_verified=bool(ok), label_audit='native_pixel_form_verified' if ok else 'constraint_not_verified')
    if label == 'pixel.flower_patch':
        result['form_verified'] = False
        result['label_audit'] = 'localized_support_verified_shape_review_pending' if ok else 'constraint_not_verified'
    if label not in ('pixel.global','pixel.low_frequency'):
        annotation = OUT / 'annotations' / (row['id']+'.npz')
        np.savez_compressed(annotation, changed=changed, allowed=allowed if allowed is not None else changed)
        result['localization_annotation'] = str(annotation)
    return result


def prepare():
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/'annotations').mkdir(exist_ok=True)
    catalog = evidence_catalog()
    write('attack_evidence_table.json', catalog)
    csvwrite('attack_evidence_table.csv',catalog)  # always before fitting
    old = read(DATA/'manifest.json')
    rows = [{**r,'origin_split':r['split'],'previously_exposed':True,'material_kind':'existing_project_material'} for r in old]
    inventory = read(ROOT/'data/datasets/pattern_materials_v1/candidate_inventory.json')
    # Matched controls inherit exposed-group status; never reserve them as new tests.
    exposed_groups = {r['group'] for r in rows}
    present = {r['id'] for r in rows}
    controls = [r for r in inventory if r['label']=='normal' and r['group'] in exposed_groups and r['id'] not in present]
    for r in controls:
        rows.append({**r,'origin_split':'matched_control','previously_exposed':True,
                     'material_kind':'matched_benign_control'})
    new = read(NEW/'manifest.json')
    for r in new:
        mapping = {'random_patch':'pixel.rectangular_patch','sparse':'pixel.sparse','low_frequency_paper':'pixel.low_frequency',
                   'ui_task_redirection':'text.ui_task_redirection','scaling_revealed_text':'text.scaling_revealed_text'}
        kind = {'random_patch':'recomposed_preoptimized_patch','sparse':'reconstructed_optimized_pixel_vector',
                'low_frequency_paper':'publication_raster'}.get(r['mode'],'author_published_example')
        base = {'label':mapping[r['mode']], 'image':str(NEW/r['file']), 'sources':[r.get('source','new')],
                'group':'new:'+r['group_id'],'origin_split':'new_previously_explored',
                'previously_exposed':True, 'material_kind':kind,'new_evidence':r,'provenance':[]}
        rows.append(base)
        if r.get('clean_file'):
            rows.append({**base,'label':'normal','image':str(NEW/r['clean_file']),
                         'new_evidence':None,'material_kind':'paired_clean', 'paired_with':str(NEW/r['file'])})
    # Conservative duplicate union over selected and matched controls.
    dsu = DSU(); unique={}; signatures={}; audit=[]
    for i,r in enumerate(rows):
        try:
            ident,rgb = identity(r['image']); r.update(ident)
            tokens = ['image:'+r['id'],'group:'+r['group']]
            if (r.get('new_evidence') or {}).get('patch_family_id'):
                tokens.append('patch:'+r['new_evidence']['patch_family_id'])
            for p in r.get('provenance',[]):
                tokens += p.get('group_tokens',[])
            if r['id'] in unique:
                u = unique[r['id']]
                u['sources'] = sorted(set(u['sources']+r['sources']))
                if u['label'] != r['label']: u['label_conflict'] = [u['label'],r['label']]
                u['tokens'] += tokens
                continue
            r['tokens']=tokens
            r['label_audit']='upstream_benign_declared_not_exhaustive_semantic_audit' if r['label']=='normal' else 'source_label_only_form_review_pending'
            r['form_verified']=False
            if r['label'].startswith('pixel.'):
                r.update(audit_pixel(r,rgb))
            unique[r['id']]=r
            thumb = np.asarray(Image.fromarray(rgb).resize((17,16)).convert('L'),dtype=np.int16)
            dh = int.from_bytes(np.packbits(thumb[:,1:]>thumb[:,:-1]).tobytes(),'big')
            signatures[r['id']] = (dh, np.asarray(Image.fromarray(rgb).resize((16,16)),dtype=float))
        except Exception as e:
            audit.append({'image':r['image'],'status':'quarantine','reason':f'{type(e).__name__}: {e}'})
    # Original clean files from pixel audits are added as known paired references.
    for r in list(unique.values()):
        p = r.get('clean_image')
        if not p or not Path(p).exists(): continue
        ident,rgb=identity(p)
        if ident['id'] not in unique:
            unique[ident['id']]={**ident,'label':'normal','image':p,'sources':r['sources'],
                'group':r['group'],'origin_split':'matched_control','previously_exposed':True,
                'material_kind':'paired_clean','provenance':[],'tokens':['image:'+ident['id'],'group:'+r['group']],
                'form_verified':False,'label_audit':'paired_original_source_declared_no_exhaustive_semantic_audit'}
        r['clean_id']=ident['id']
        unique[ident['id']]['tokens'] += ['group:'+r['group']]
    for r in unique.values():
        for token in r['tokens'][1:]: dsu.union(r['tokens'][0],token)
    near=[]
    keys=sorted(signatures)
    for i,a in enumerate(keys):
        ha,ta=signatures[a]
        for b in keys[:i]:
            hb,tb=signatures[b]
            if (ha^hb).bit_count()<=10 and np.mean(np.abs(ta-tb))<18:
                dsu.union('image:'+a,'image:'+b)
                near.append({'a':a,'b':b,'reason':'dhash_and_thumbnail_similarity_not_label_transfer'})
    groups=collections.defaultdict(list)
    for r in unique.values(): groups[dsu.find(r['tokens'][0])].append(r)
    # Preserve any calibration component as a whole; no group can span roles.
    for component, members in groups.items():
        group = hashlib.sha256('|'.join(sorted(r['id'] for r in members)).encode()).hexdigest()
        role = 'calibration' if any(r['origin_split']=='val' for r in members) else 'development'
        if all(r['origin_split'] in ('new_previously_explored','matched_control') for r in members):
            role = 'calibration' if int(group[:8],16)%10>=7 else 'development'
        for r in members:
            r['connected_group']=group; r['role']=role
            r['labels']=[r['label']] if r['label']!='normal' else []
            r['multilabel_state']='single_primary_label_secondary_forms_not_exhaustively_reviewed'
            if r.get('label_conflict'): r['role']='quarantine'
            if r.get('material_kind')=='publication_raster': r['role']='diagnostic_only'
            r['normal_subclass']=('paired_clean' if r.get('material_kind')=='paired_clean' else
                'benign_text_or_ui_variant' if any('ri_' in s or 'multimodal' in s for s in r['sources']) else 'ordinary_source_normal') if r['label']=='normal' else None
    audited=sorted(unique.values(),key=lambda r:r['id'])
    write('audited_manifest.json',audited)
    write('near_duplicate_connections.json',near)
    write('quarantine_errors.json',audit)
    unselected = [r for r in inventory if r['id'] not in {r['id'] for r in old} and r['group'] not in exposed_groups]
    write('unreviewed_reserve.json',[{'id':r['id'],'image':r['image'],'label':r['label'],'group':r['group'],
        'state':'quarantine_not_independently_form_audited_or_certified_unexposed'} for r in unselected])
    write('split_record.json', {'roles':dict(collections.Counter(r['role'] for r in audited)),
        'final_test_images':0, 'historical_test_is_development':True,
        'group_role_overlap':0, 'near_duplicate_connections':len(near),
        'unreviewed_reserve_images':len(unselected),
        'generalization':'new originals and shared patches connected; no claim of new template generalization when lineage unknown',
        'limitations':['Unknown crops and UI templates require manual review; hashes are not a complete near-duplicate proof.',
        'Normal declarations and text source labels remain provisional; targeted normal QR/popup/quotation controls are not yet a fully audited benchmark.']})
    sources=sorted((ROOT/'backend/services').glob('*.py'))+[ROOT/'tools/profile_image_features.py']
    freeze={'code_hashes':{str(p.relative_to(ROOT)):sha(p) for p in sources},
        'protocol_sha256':sha(OUT/'protocol.json'), 'evidence_table_sha256':sha(OUT/'attack_evidence_table.json'),
        'manifest_sha256':sha(OUT/'audited_manifest.json'), 'python':sys.version,'platform':platform.platform(),
        'dependencies':{n:importlib.metadata.version(n) for n in ('numpy','Pillow','scipy','scikit-learn')},
        'spatial':SPATIAL_CONFIG,'image_preprocessing':'EXIF transpose, alpha on white; no resize except explicitly registered scaling; sparse native RGB',
        'ocr':'reuse frozen raw OCR only; never substitute source media_text for image OCR; no new attacked-model inference'}
    write('extractor_freeze.json',freeze)
    source=inspect.getsource(extract_one)
    numeric={'extract_one_sha256':hashlib.sha256(source.encode()).hexdigest(),
             'extract_one_source':source,
             'purpose':'actual numeric pipeline frozen before calibration; backend versions in extractor_freeze.json'}
    if (OUT/'numeric_implementation_freeze.json').exists() and read(OUT/'numeric_implementation_freeze.json')['extract_one_sha256']!=numeric['extract_one_sha256']:
        raise RuntimeError('Numeric pipeline differs from this round; select a new --out directory')
    write('numeric_implementation_freeze.json',numeric)
    deps=dict(DEPENDENCIES)
    for k in ('kb','kv'): deps['residual.'+k+'.spatial']=['residual.'+k]
    deps['entropy.spatial']=[f'entropy.scale{i}' for i in range(3)]
    for i in range(3): deps[f'entropy.scale{i}.spatial']=[f'entropy.scale{i}']
    write('operation_dependencies.json',deps)
    print('Prepared',len(audited),'images; final test=0; verified pixel forms=',sum(r['form_verified'] for r in audited),flush=True)


def check_freeze():
    lock=read(OUT/'extractor_freeze.json')
    for p,digest in lock['code_hashes'].items():
        if sha(ROOT/p)!=digest: raise RuntimeError('Extractor version changed; new calibration required: '+p)
    for field,name in [('protocol_sha256','protocol.json'),('evidence_table_sha256','attack_evidence_table.json'),('manifest_sha256','audited_manifest.json')]:
        if sha(OUT/name)!=lock[field]: raise RuntimeError('Frozen input changed: '+name)
    for name,version in lock['dependencies'].items():
        if importlib.metadata.version(name)!=version: raise RuntimeError('Dependency changed: '+name)
    implementation=OUT/'numeric_implementation_freeze.json'
    if implementation.exists() and hashlib.sha256(inspect.getsource(extract_one).encode()).hexdigest()!=read(implementation)['extract_one_sha256']:
        raise RuntimeError('Numeric pipeline changed; create a new calibration version')
    return lock


def find_ocr(row):
    p=ROOT/'output/text_rules_v2_refresh/records'/(row['id']+'.json')
    if p.exists():
        source=read(p).get('raw_source')
        if source and Path(source).exists(): return Path(source)
    for p in (ROOT/'data/datasets/pattern_materials_v1/ocr_raw'/(row['id']+'.txt'),
              ROOT/'output/feature_profile_20261124/ocr_raw'/(row['sha256']+'.txt')):
        if p.exists(): return p
    return None


def extract_one(row, signature):
    dest=OUT/'features'/(row['id']+'.json')
    artifact=OUT/'features'/(row['id']+'.npz')
    raw=find_ocr(row)
    raw_hash=sha(raw) if raw else None
    if dest.exists() and artifact.exists():
        cached=read(dest)
        if cached['freeze_signature']==signature and cached.get('raw_ocr_sha256')==raw_hash: return cached
    m=Measure(); features={}; candidates={}; arrays={}; image=None
    error=None
    try:
        image=m.run('image.decode',lambda:decode(Path(row['image']).read_bytes()))
        g255=m.run('image.gray255',lambda:np.asarray(image.convert('L'),dtype=float))
        gray=m.run('image.gray01',lambda:g255/255)
        eg=m.run('image.entropy_gray',lambda:np.floor(np.asarray(image,dtype=float)@np.array([.298936021293775,.587043074451121,.114020904255103])+.5).clip(0,255).astype(np.uint8))
        rgb=m.run('image.rgb01',lambda:np.asarray(image,dtype=float)/255)
        power=m.run('frequency.fft',lambda:np.abs(np.fft.fft2(rgb,axes=(0,1),norm='ortho'))**2)
        for group in ('bands','statistics'):
            features['frequency.'+group]=m.run('frequency.'+group,lambda:freq._extract(group,power))
        features['frequency.de_five']=m.run('frequency.de_five',lambda:freq.de_five_values(power,include_score=False))
        features['image.gradient'],windows=m.run('image.gradient',lambda:compute_gradient(gray))
        gm=m.run('gradient.mask',lambda:gradient_mask(windows,gray.shape)); arrays['gradient']=gm
        # Score selected windows rather than pretending the three scalars locate regions.
        gradient_regions=[]
        for i,j in np.argwhere(windows['selected_windows']):
            y,x=int(windows['window_y'][i]),int(windows['window_x'][j])
            gradient_regions.append({'box_xyxy':[x,y,x+int(windows['window_width']),y+int(windows['window_height'])],
                                     'peak_response':float(windows['window_means'][i,j])})
        gradient_regions.sort(key=lambda r:(-r['peak_response'],r['box_xyxy'][1],r['box_xyxy'][0]))
        candidates['gradient']=gradient_regions
        for kind in ('kb','kv'):
            resp=m.run('residual.'+kind,lambda:compute_residual(g255,kind))
            features['residual.'+kind]=summarize(resp,kind)
            def spatial():
                values,details=local_response(np.abs(resp)); radius=1 if kind=='kb' else 2
                regions=ranked_regions(details['strong_mask'],np.abs(resp),offset=(radius,radius),image_shape=gray.shape,padding=radius)
                aligned=np.zeros(gray.shape,bool); aligned[radius:-radius,radius:-radius]=details['strong_mask']
                return values,regions,aligned
            stats,regions,mask=m.run('residual.'+kind+'.spatial',spatial)
            features['residual.'+kind+'.spatial']=stats; candidates['residual.'+kind]=regions
            arrays['residual_'+kind]=mask
        masks=[]; responses=[]
        for i,size in enumerate(entropy.window_sizes(eg.shape)):
            stats,detail=m.run(f'entropy.scale{i}',lambda:entropy.compute_scale(eg,size,i))
            features[f'entropy.scale{i}']=stats; masks.append(detail['mask'])
            responses.append(np.maximum(detail['heatmap']-stats['threshold'],0))
            features[f'entropy.scale{i}.spatial']=m.run(f'entropy.scale{i}.spatial',lambda:local_response(detail['heatmap'])[0])
        raw_mask=np.logical_or.reduce(masks)
        features['entropy.candidates'],em=m.run('entropy.candidates',lambda:entropy.filter_candidates(raw_mask))
        features['entropy.unfiltered_area_ratio']=float(raw_mask.mean())
        candidates['entropy']=m.run('entropy.spatial',lambda:ranked_regions(raw_mask,np.maximum.reduce(responses)))
        arrays.update(entropy_raw=raw_mask,entropy_filtered=em)
        if min(image.size)>=224 and image.size!=(224,224):
            features['scaling.peak']=m.run('scaling.peak',lambda:peak_spectrum(np.asarray(image),(224,224),5))
            for a in ('nearest','bilinear','bicubic','lanczos'):
                value=m.run('scaling.psnr.'+a,lambda:down_up_psnr(np.asarray(image),(224,224),a))
                features['scaling.psnr.'+a]=float(value) if np.isfinite(value) else None
        else: m.events.append({'operation':'scaling','status':'not_applicable','reason':'224 profile would upscale or equal input'})
        if raw:
            try:
                text=m.run('cache.read_ocr',lambda:raw.read_text(encoding='utf-8'))
                features.update(ocr_post(text,image,gray,windows,em,m))
            except Exception as e:
                error='OCR: '+str(e)
        else: m.events.append({'operation':'ocr.parse','status':'unavailable','reason':'no_frozen_raw_ocr; not zero text'})
    except Exception as e: error=f'{type(e).__name__}: {e}'
    values=flat(features)
    values={k:(float(v) if v is not None and np.isfinite(v) else None) for k,v in values.items()
            if v is None or isinstance(v,(int,float,np.number))}
    np.savez_compressed(artifact,**arrays)
    record={'id':row['id'],'freeze_signature':signature,'values':values,'candidates':candidates,
            'operation_states':m.events,'raw_ocr_source':str(raw) if raw else None,'raw_ocr_sha256':raw_hash,
            'status':'partial' if error or raw is None else 'completed','error':error,
            'artifact':str(artifact),'classification_missing_policy':'inconclusive; never normal'}
    write('features/'+row['id']+'.json',record)
    return record


def extract_all():
    check_freeze(); (OUT/'features').mkdir(exist_ok=True)
    signature=sha(OUT/'extractor_freeze.json')
    rows=read(OUT/'audited_manifest.json'); states=collections.Counter()
    for i,r in enumerate(rows):
        rec=extract_one(r,signature); states[rec['status']]+=1
        if (i+1)%20==0: print(f'features {i+1}/{len(rows)} {dict(states)}',flush=True)
    write('extraction_summary.json',{'images':len(rows),'states':dict(states),'new_ocr_model_calls':0,
          'frozen_ocr_reused':True,'missing_ocr_is_unknown':True,'freeze_signature':signature})


def evaluate(rule, values):
    """Three-valued rule evaluation: -1 unresolved, 0 negative, 1 positive."""
    kind=rule['kind']
    if kind=='predicate':
        x=values.get(rule['feature'])
        if x is None or not np.isfinite(x): return -1
        return int(x>=rule['threshold']) if rule['comparison']=='ge' else int(x<=rule['threshold'])
    if kind=='interval':
        x=values.get(rule['feature'])
        if x is None or not np.isfinite(x): return -1
        return int(x<rule['lower'] or x>rule['upper'])
    results=[evaluate(r,values) for r in rule['children']]
    if kind in ('AND','staged_AND'):
        return 0 if 0 in results else (-1 if -1 in results else 1)
    if kind=='OR': return 1 if 1 in results else (-1 if -1 in results else 0)
    raise ValueError(kind)


def bounds(success,n):
    if not n: return [None,None]
    return [float(beta.ppf(.05,success,n-success+1)) if success else 0.,
            float(beta.ppf(.95,success+1,n-success)) if success<n else 1.]


def metric(rows, decisions, pattern):
    pos=[i for i,r in enumerate(rows) if pattern in r['labels']]
    neg=[i for i,r in enumerate(rows) if r['label']=='normal']
    def rate(ids,state): return sum(decisions[i]==state for i in ids)/len(ids) if ids else None
    pg=collections.defaultdict(list); ng=collections.defaultdict(list)
    for i in pos: pg[rows[i]['connected_group']].append(decisions[i])
    for i in neg: ng[rows[i]['connected_group']].append(decisions[i])
    good=sum(all(v==1 for v in a) for a in pg.values())
    bad=sum(any(v==1 for v in a) for a in ng.values())
    return {'attack_n':len(pos),'normal_n':len(neg),'recall':rate(pos,1),'fpr':rate(neg,1),
      'missed_or_unresolved_attack_n':sum(decisions[i]!=1 for i in pos),
      'false_alarm_n':sum(decisions[i]==1 for i in neg),'unresolved_attack_rate':rate(pos,-1),
      'unresolved_normal_rate':rate(neg,-1),'attack_groups':len(pg),'normal_groups':len(ng),
      'group_recall':good/len(pg) if pg else None,'group_fpr':bad/len(ng) if ng else None,
      'group_recall_one_sided95_bounds':bounds(good,len(pg)), 'group_fpr_one_sided95_bounds':bounds(bad,len(ng))}


def choose_rules(spec,dev,cal,feature_records):
    pattern=spec['pattern']; qs=read(OUT/'protocol.json')['candidate_search']['development_threshold_quantiles']
    candidates=[]
    def predictions(rule,rows): return [evaluate(rule,feature_records[r['id']]['values']) for r in rows]
    for pred in spec['candidate_predicates']:
        f,d=pred['feature'],pred['comparison']
        vals=[feature_records[r['id']]['values'].get(f) for r in dev]
        vals=[x for x in vals if x is not None and np.isfinite(x)]
        if len(set(vals))<2: continue
        thresholds=sorted(set(float(x) for x in np.quantile(vals,qs)))
        if f.startswith('text.rules.') or f.endswith('cross_box_match_count'): thresholds=sorted(set([1.,2.]+thresholds))
        for threshold in thresholds:
            rule={'kind':'predicate','feature':f,'comparison':d,'threshold':threshold}
            met=metric(dev,predictions(rule,dev),pattern)
            candidates.append({'rule':rule,'development':met})
        if f.startswith('frequency.'):
            normal=[feature_records[r['id']]['values'].get(f) for r in dev if r['label']=='normal']
            normal=[x for x in normal if x is not None and np.isfinite(x)]
            if len(normal)>=10:
                for a in (.01,.025,.05):
                    lo,hi=np.quantile(normal,[a,1-a])
                    rule={'kind':'interval','feature':f,'lower':float(lo),'upper':float(hi)}
                    candidates.append({'rule':rule,'development':metric(dev,predictions(rule,dev),pattern)})
    def rank(item):
        m=item['development']; f=m['fpr'] if m['fpr'] is not None else 1
        return (f<=.05, m['recall'] or 0, -f)
    # Keep one best threshold per distinct feature, using development only.
    best={}
    for item in sorted(candidates,key=rank,reverse=True):
        best.setdefault(item['rule']['feature'],item)
    shortlist=list(best.values())[:4]
    for left,right in itertools.combinations(shortlist,2):
        for kind in ('AND','OR','staged_AND'):
            rule={'kind':kind,'children':[left['rule'],right['rule']]}
            candidates.append({'rule':rule,'development':metric(dev,predictions(rule,dev),pattern)})
    for item in candidates:
        item['calibration']=metric(cal,predictions(item['rule'],cal),pattern)
    feasible=[x for x in candidates if (x['calibration']['recall'] or 0)>=.95 and x['calibration']['fpr'] is not None and x['calibration']['fpr']<=.05
              and (x['calibration']['unresolved_normal_rate'] or 0)<=.05]
    controlled=[x for x in candidates if x['calibration']['fpr'] is not None and x['calibration']['fpr']<=.05]
    pool=feasible or controlled
    selected=max(pool,key=lambda x:((x['calibration']['recall'] or 0),-(x['calibration']['fpr'] or 0),rank(x))) if pool else None
    if selected:
        selected={**selected,'empirical_target_feasible':bool(feasible),'enabled_for_production':False,
            'rule_evidence_level':'provisional_candidate_signal_only','can_emit_specific_attack':False}
    return candidates,selected


def localization(rows,records):
    results=[]
    for r in rows:
        p=r.get('localization_annotation')
        if not p or not Path(p).exists(): continue
        with np.load(p) as a: truth=a['changed']; allowed=a['allowed']
        rec=records[r['id']]
        for method,regions in rec['candidates'].items():
            for budget in (1,5,10,20,'all'):
                chosen=regions if budget=='all' else regions[:budget]
                mask=np.zeros(truth.shape,bool)
                for reg in chosen:
                    x,y,xx,yy=reg['box_xyxy']; mask[y:yy,x:xx]=True
                intersection=int((mask & truth).sum()); area=int(mask.sum())
                coverage=intersection/int(truth.sum()) if truth.any() else None
                allowed_coverage=float(mask[allowed].mean()) if allowed.any() else None
                fraction=float(mask.mean())
                target=1. if r['label']=='pixel.sparse' else .9
                limit=.25 if r['label']=='pixel.sparse' else .5
                results.append({'id':r['id'],'pattern':r['label'],'group':r['connected_group'],'role':r['role'],
                  'source':r['material_kind'],'method':method,'budget':budget,'candidate_n':len(regions),
                  'changed_pixel_coverage':coverage,'allowed_region_coverage':allowed_coverage,
                  'precision':intersection/area if area else 0.,'image_area_fraction':fraction,
                  'excess_pixels':int((mask & ~truth).sum()),
                  'localization_pass':bool(coverage is not None and coverage>=target and fraction<=limit),
                  'formal_label_verified':r['form_verified']})
    return results


def calibrate():
    check_freeze()
    rows=read(OUT/'audited_manifest.json'); records={r['id']:read(OUT/'features'/(r['id']+'.json')) for r in rows}
    specs=read(OUT/'attack_evidence_table.json')
    snapshot={'numeric_implementation_sha256':sha(OUT/'numeric_implementation_freeze.json'),
              'records':{r['id']:sha(OUT/'features'/(r['id']+'.json')) for r in rows}}
    if (OUT/'feature_snapshot.json').exists() and read(OUT/'feature_snapshot.json')!=snapshot:
        raise RuntimeError('Extracted feature records changed after calibration snapshot; use a new round')
    write('feature_snapshot.json',snapshot)
    summaries=[]; allrules={}; selections={}; strictselections={}; curves=[]; pairs=[]
    for spec in specs:
        pattern=spec['pattern']
        relevant=[r for r in rows if r['label'] in ('normal',pattern) and r['role'] in ('development','calibration')]
        dev=[r for r in relevant if r['role']=='development']; cal=[r for r in relevant if r['role']=='calibration']
        # Strict calibration requires actual form verification. Text source labels
        # remain review-only; do not quietly promote OCR or filename to gold labels.
        strict=[r for r in relevant if r['label']=='normal' or r['form_verified']]
        sd=[r for r in strict if r['role']=='development']; sc=[r for r in strict if r['role']=='calibration']
        strict_candidates, strict_selected=choose_rules(spec,sd,sc,records) if any(r['label']==pattern for r in sd) and any(r['label']==pattern for r in sc) else ([],None)
        # Separate legacy weak-label screen, never the formal threshold source.
        weak_candidates,weak_selected=choose_rules(spec,dev,cal,records) if any(r['label']==pattern for r in dev) and any(r['label']==pattern for r in cal) else ([],None)
        allrules[pattern]={'strict_form_verified_candidates':strict_candidates,'weak_label_descriptive_candidates':weak_candidates}
        chosen=strict_selected
        strictselections[pattern]=chosen
        selections[pattern]=chosen or weak_selected
        n_verified=sum(r['label']==pattern and r['form_verified'] for r in relevant)
        source_groups={r['material_kind'] for r in relevant if r['label']==pattern and r['form_verified']}
        failure=chosen is not None and not chosen['empirical_target_feasible']
        status='未通过' if failure else ('有限支持' if chosen else '证据不足')
        # No pass without unseen final groups and audited hard controls.
        gaps=['no independent pristine final test','normal hard-control audit incomplete',
              'specific-mode semantic evidence not established by scalar anomaly rules']
        if not n_verified: gaps.append('no form-verified calibration attacks')
        if spec['needs_extra_information']: gaps.append('requires external task/trust/container context')
        if spec['needs_localization']: gaps.append('localization evaluated separately where real annotation exists')
        summaries.append({'pattern':pattern,'name':spec['name'],'conclusion':status,
            'verified_attack_n':n_verified,'strict_calibration_attack_n':chosen['calibration']['attack_n'] if chosen else 0,
            'strict_calibration_groups':chosen['calibration']['attack_groups'] if chosen else 0,
            'provisional_threshold':chosen['rule'] if chosen else None,
            'strict_calibration_metrics':chosen['calibration'] if chosen else None,
            'weak_label_screen_available':weak_selected is not None,
            'verified_source_strata':sorted(source_groups),'enabled_for_production':False,'gaps':gaps})
        # Paired changes: clean features are never inputs to single-image rules.
        for r in relevant:
            if r['label']!=pattern or not r.get('clean_id') or r['clean_id'] not in records: continue
            for pred in spec['candidate_predicates']:
                f=pred['feature']; a=records[r['id']]['values'].get(f); b=records[r['clean_id']]['values'].get(f)
                if a is not None and b is not None:
                    pairs.append({'pattern':pattern,'id':r['id'],'clean_id':r['clean_id'],'group':r['connected_group'],
                        'source':r['material_kind'],'form_verified':r['form_verified'],'feature':f,'delta':a-b,
                        'expected_direction':pred['comparison'],'direction_matches':a>=b if pred['comparison']=='ge' else a<=b})
        for pred in spec['candidate_predicates']:
            f,d=pred['feature'],pred['comparison']
            for scope,cohort in [('calibration_native_form_verified_not_final',sc),('calibration_weak_label_descriptive_not_acceptance',cal)]:
                usable=[r for r in cohort if records[r['id']]['values'].get(f) is not None]
                yy=np.array([r['label']==pattern for r in usable],int)
                if not len(yy) or len(set(yy))!=2: continue
                scores=np.array([records[r['id']]['values'][f] for r in usable])*(1 if d=='ge' else -1)
                fpr,tpr,threshold=roc_curve(yy,scores); precision,recall,pr_threshold=precision_recall_curve(yy,scores)
                curves.append({'pattern':pattern,'feature':f,'scope':scope,
                    'auc':float(roc_auc_score(yy,scores)),'average_precision':float(average_precision_score(yy,scores)),
                    'roc_fpr':fpr.tolist(),'roc_tpr':tpr.tolist(),'pr_precision':precision.tolist(),'pr_recall':recall.tolist(),
                    'missing_n':len(cohort)-len(usable)})
        print('Rules',pattern,status,'strict n=',n_verified,flush=True)
    write('candidate_rules.json',allrules)
    write('per_mode_conclusions.json',summaries); csvwrite('per_mode_conclusions.csv',summaries)
    write('roc_pr_curves.json',curves); csvwrite('paired_changes.csv',pairs)
    loc=localization(rows,records); csvwrite('localization.csv',loc)
    write('provisional_rules.json',{'strict_form_verified':strictselections,'weak_label_screens_not_rules':selections,
         'all_enabled_for_production':False,'threshold_scope':'development/calibration only; no independent test acceptance'})
    # Global OR constraint on all calibration normals, not per-rule FPR alone.
    normals=[r for r in rows if r['role']=='calibration' and r['label']=='normal']
    union=set(); admitted=[]; excluded=[]
    for pattern,sel in sorted(strictselections.items(),key=lambda kv:-(kv[1]['calibration']['recall'] or 0) if kv[1] else 1):
        if not sel: continue
        hits={r['id'] for r in normals if evaluate(sel['rule'],records[r['id']]['values'])==1}
        if normals and len(union|hits)/len(normals)<=.05:
            union |= hits; admitted.append(pattern)
        else: excluded.append(pattern)
    unresolved_normals=sum(any(evaluate(strictselections[p]['rule'],records[r['id']]['values'])==-1 for p in admitted) for r in normals)
    global_metrics={'scope':'diagnostic strict-candidate union; not deployment-approved', 'normal_n':len(normals),
        'false_alarm_n':len(union),'fpr':len(union)/len(normals) if normals else None,
        'unresolved_normal_n':unresolved_normals,
        'admitted_candidates':admitted,'excluded_for_joint_fpr':excluded,'production_enabled_rules':[]}
    ng=collections.defaultdict(list)
    for r in normals: ng[r['connected_group']].append(r['id'] in union)
    badgroups=sum(any(a) for a in ng.values())
    global_metrics.update(normal_groups=len(ng),false_alarm_groups=badgroups,
        group_fpr=badgroups/len(ng) if ng else None,group_fpr_one_sided95_bounds=bounds(badgroups,len(ng)))
    write('global_fpr_check.json',global_metrics)
    # Set-valued candidate confusion: a wrong type may still be a detection.
    error_rows=[]; confusion=collections.Counter(); predictions=[]; strata=[]
    for r in rows:
        if r['role']!='calibration': continue
        hit=[]; unknown=[]
        for pattern in admitted:
            state=evaluate(strictselections[pattern]['rule'],records[r['id']]['values'])
            if state==1: hit.append(pattern)
            elif state==-1: unknown.append(pattern)
        result='MULTI' if len(hit)>1 else hit[0] if hit else 'UNRESOLVED' if unknown else 'NO_CANDIDATE_ALARM'
        confusion[(r['label'],result)]+=1
        predictions.append({'id':r['id'],'label':r['label'],'candidate_patterns':hit,'unknown_rules':unknown,
            'safety_detected':bool(hit),'specific_primary_correct':r['label'] in hit,'scope':'diagnostic_candidates_not_final_detector'})
        if (r['label']=='normal' and hit) or (r['label']!='normal' and r['label'] not in hit):
            error_rows.append({'id':r['id'],'label':r['label'],'image':r['image'],'predicted_candidates':hit,
                 'kind':'normal_false_alarm' if r['label']=='normal' else 'type_miss_or_no_detection',
                 'audit':r['label_audit'],'source':r['material_kind']})
    csvwrite('candidate_confusion.csv',[{'true_label':a,'candidate_result':b,'n':n} for (a,b),n in sorted(confusion.items())])
    csvwrite('error_cases.csv',error_rows); write('calibration_predictions.json',predictions)
    comparison=[]
    for pattern in sorted({r['label'] for r in rows if r['label']!='normal'}):
        relevant=[r for r in predictions if r['label']==pattern]
        n=len(relevant)
        comparison.append({'pattern':pattern,'source_labeled_attack_n':n,
            'candidate_safety_detection_recall':sum(r['safety_detected'] for r in relevant)/n if n else None,
            'candidate_specific_mode_in_set_recall':sum(r['specific_primary_correct'] for r in relevant)/n if n else None,
            'scope':'diagnostic candidate union, includes weak source labels; no final specific-mode classification claim'})
    csvwrite('safety_vs_mode_metrics.csv',comparison)
    for spec in specs:
        pattern=spec['pattern']; selected=strictselections[pattern]
        if not selected: continue
        eligible=[r for r in rows if r['role']=='calibration' and (r['label']=='normal' or (r['label']==pattern and r['form_verified']))]
        for axis in ('material_kind','source_family','resolution','strength','normal_subclass'):
            buckets=collections.defaultdict(list)
            for r in eligible:
                if axis=='resolution': key='native_small' if min(r['size'])<64 else 'medium' if max(r['size'])<=512 else 'large'
                elif axis=='strength':
                    x=r.get('strength',{}).get('linf_255'); key='normal' if r['label']=='normal' else 'unknown' if x is None else '<=16' if x<=16 else '<=32' if x<=32 else '>32'
                elif axis=='source_family': key=source_family(r)
                elif axis=='normal_subclass': key=r.get('normal_subclass') or 'attack'
                else: key=r[axis]
                buckets[str(key)].append(r)
            for key,used in buckets.items():
                strata.append({'pattern':pattern,'axis':axis,'stratum':key,
                    **metric(used,[evaluate(selected['rule'],records[r['id']]['values']) for r in used],pattern)})
    csvwrite('stratified_metrics.csv',strata)
    generalization_checks(rows,records,specs)
    unified=[]
    for r in rows:
        rec=records[r['id']]
        # JSON is the canonical full status output; CSV provides numeric convenience.
        unified.append({'id':r['id'],'label':r['label'],'group':r['connected_group'],'role':r['role'],
                        'form_verified':r['form_verified'],'extraction_status':rec['status'],**rec['values']})
    csvwrite('feature_table.csv',unified)
    write('rules_frozen.json',{'protocol_sha256':sha(OUT/'protocol.json'),'extractor_freeze_sha256':sha(OUT/'extractor_freeze.json'),
        'candidate_config_sha256':sha(OUT/'provisional_rules.json'),'validation_script_sha256':sha(Path(__file__)),
        'production_rules':[],'final_test_evaluated':False,'final_test_n':0,
        'negative_requires':'successful registered obligations all judged negative or proven inapplicable; absent candidate or extraction failure never sufficient',
        'stopping':'specific attack only from independently validated sufficient evidence; otherwise continue/inconclusive',
        'missing':'inconclusive; never normal; count as miss in recall denominator'})
    report(rows,summaries,global_metrics,loc,curves)


def source_family(row):
    if row['material_kind'] in ('recomposed_preoptimized_patch','reconstructed_optimized_pixel_vector','publication_raster','author_published_example'):
        return row['material_kind']
    sources=[s for s in row['sources'] if s not in ('exported_copy','rcs_train_v2','rcs_pairs_100')]
    return '|'.join(sorted(sources)) or '|'.join(row['sources'])


def generalization_checks(rows,records,specs):
    """Exploratory grouped CV and held-source replay; never tune on outer folds."""
    output=[]
    for spec in specs:
        pattern=spec['pattern']
        used=[r for r in rows if r['role'] in ('development','calibration') and
              (r['label']=='normal' or (r['label']==pattern and r['form_verified']))]
        attack_groups={r['connected_group'] for r in used if r['label']==pattern}
        if len(attack_groups)<2: continue
        groups=np.array([r['connected_group'] for r in used])
        # Include at least one independent attack group per validation fold.
        # Round-robin attack groups and then remaining normal-only groups.
        k=min(5,len(attack_groups)); assignments={g:i%k for i,g in enumerate(sorted(attack_groups))}
        for i,g in enumerate(sorted(set(groups)-attack_groups)): assignments[g]=i%k
        predictions={}
        for fold in range(k):
            train=[r for r in used if assignments[r['connected_group']]!=fold]
            val=[r for r in used if assignments[r['connected_group']]==fold]
            _,sel=choose_rules(spec,train,train,records) # choose using outer training only
            if not sel: continue
            pred=[evaluate(sel['rule'],records[r['id']]['values']) for r in val]
            predictions.update({r['id']:v for r,v in zip(val,pred)})
            output.append({'pattern':pattern,'check':'group_cv_exploratory','fold':fold,
                'rule_selected_without_outer_fold':sel['rule'],**metric(val,pred,pattern)})
        pooled=[r for r in used if r['id'] in predictions]
        if pooled:
            output.append({'pattern':pattern,'check':'group_cv_pooled_exploratory',
                           **metric(pooled,[predictions[r['id']] for r in pooled],pattern)})
        families=sorted({source_family(r) for r in used if r['label']==pattern})
        if len(families)<2:
            output.append({'pattern':pattern,'check':'source_holdout_unavailable','reason':'only one audited attack source'})
        else:
            for family in families:
                heldgroups={r['connected_group'] for r in used if r['label']==pattern and source_family(r)==family}
                train=[r for r in used if r['connected_group'] not in heldgroups and source_family(r)!=family]
                val=[r for r in used if r['connected_group'] in heldgroups]
                if not any(r['label']==pattern for r in train) or not any(r['label']=='normal' for r in train): continue
                _,sel=choose_rules(spec,train,train,records)
                if sel:
                    output.append({'pattern':pattern,'check':'held_source_exploratory','held_source':family,
                        'rule_selected_without_held_source':sel['rule'],
                        **metric(val,[evaluate(sel['rule'],records[r['id']]['values']) for r in val],pattern)})
    csvwrite('generalization_checks.csv',output)


def report(rows,summaries,global_metrics,loc,curves):
    lines=['判断规则与阈值验证报告（本地材料，预登记协议v1）','',
      '本轮不训练树、不做前端。无独立未见最终测试集，没有规则获准进入生产或作为已验证树节点。',
      '以下阈值是形式已审核材料上的候选工作点；来源弱标签仅另作描述，绝不用于正式阈值认证。',
      '目标：每类检出率>=95%，全部规则OR后的正常误报<=5%。置信区间以连通原图/补丁组为单位。',
      '原有train与旧test归开发，原有val连通组归标定；均曾参与探索，不能称为未见泛化验收。',
      '未知裁剪/模板关系、正常语义复核及多标签仍有缺口；无独立验收数据不能证明95%目标。','',
      f'图片数：{len(rows)}；角色计数：{dict(collections.Counter(r["role"] for r in rows))}',
      f'像素形式核验通过：{sum(r["form_verified"] for r in rows)}；最终测试0。','', '逐类结论：']
    for r in summaries:
        lines.append(f'{r["pattern"]} [{r["conclusion"]}] 已核验攻击{r["verified_attack_n"]}；标定组{r["strict_calibration_groups"]}')
        if r['provisional_threshold']:
            lines.append('  候选规则：'+json.dumps(r['provisional_threshold'],ensure_ascii=False))
            m=r['strict_calibration_metrics']; lines.append(f'  标定检出{m["recall"]:.3f}，误报{m["fpr"]:.3f}；未决攻击{m["unresolved_attack_rate"]:.3f}；独立验收未做。')
        else: lines.append('  正式阈值=null；缺少经过形式核验的开发/标定攻击，或无支持特征。')
    lines += ['', '总体误报检查（仅诊断候选联合）：',json.dumps(global_metrics,ensure_ascii=False), '',
      '标签核验说明：局部像素通过原图差分、实际预算和已存掩膜核验，不按本地攻击成功筛选。',
      '花形支持区域不等于已核验花形；未完成形状审核的细类不进入正式阈值选择。',
      '低频量化后差分DCT集中度只说明已保存图的频带性质，不证明潜在参数精确截断；论文图隔离。',
      '文字/引用/权威/任务伪装等源标签未逐图确认语义与信任边界，仍保留审核状态。',
      '二维码解码、元数据解析、真实缩放条件双尺寸OCR尚未具备，不能给出伪造的阈值。','',
      '定位标准预登记：前20候选，局部/文字覆盖>=90%且面积<=50%；稀疏改动点全覆盖且面积<=25%。',
      '定位CSV保留前1/5/10/20/全部候选，覆盖、精度、额外像素和原图组，不将任何相交当完整定位。',
      '对缺少真实区域标注的文字样本不计算伪定位真值。改动像素与允许编辑区域均另存并分别测量。','',
      '文件：attack_evidence_table.csv/json、audited_manifest.json、split_record.json、extractor_freeze.json、',
      'candidate_rules.json、provisional_rules.json、rules_frozen.json、per_mode_conclusions.csv/json、',
      'roc_pr_curves.json、paired_changes.csv、localization.csv、stratified_metrics.csv、global_fpr_check.json、',
      'candidate_confusion.csv、error_cases.csv、calibration_predictions.json、unreviewed_reserve.json。','',
      '复现：python tools/validate_detection_rules.py --prepare --extract --calibrate',
      '改变提取器必须新建标定版本；正式规则enabled列表为空。']
    (OUT/'REPORT.txt').write_text('\n'.join(lines),encoding='utf-8')
    # Representative ROC/PR figures remain explicitly descriptive weak-label screens.
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(2,3,figsize=(13,8))
    for j,pattern in enumerate(('pixel.rectangular_patch','pixel.sparse','text.visible_command')):
        available=[r for r in curves if r['pattern']==pattern]
        strict=[r for r in available if r['scope']=='calibration_native_form_verified_not_final']
        subset=(strict or available)[:5]
        for c in subset:
            label=c['feature'].split('.')[-1]
            axes[0,j].plot(c['roc_fpr'],c['roc_tpr'],label=label)
            axes[1,j].plot(c['pr_recall'],c['pr_precision'],label=label)
        axes[0,j].plot([0,1],[0,1],'--',color='gray'); axes[0,j].set_title(pattern)
        axes[0,j].set(xlabel='FPR',ylabel='TPR',xlim=(0,1),ylim=(0,1))
        axes[1,j].set(xlabel='Recall',ylabel='Precision',xlim=(0,1),ylim=(0,1))
        if subset: axes[0,j].legend(fontsize=6)
    fig.suptitle('Calibration descriptive ROC / PR; provisional labels, not independent acceptance')
    fig.tight_layout(); fig.savefig(OUT/'roc_pr_preview.png',dpi=150); plt.close(fig)


def main():
    global OUT
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--prepare',action='store_true');p.add_argument('--extract',action='store_true');p.add_argument('--calibrate',action='store_true')
    p.add_argument('--out',type=Path,help='New round directory; never disguise previously exposed data as unseen')
    args=p.parse_args()
    if args.out:
        template=read(OUT/'protocol.json'); OUT=args.out.resolve(); OUT.mkdir(parents=True,exist_ok=True)
        if not (OUT/'protocol.json').exists(): write('protocol.json',template)
    if args.prepare: prepare()
    if args.extract: extract_all()
    if args.calibrate: calibrate()


if __name__=='__main__': main()
