"""Prepare auditable pattern manifests, leakage groups, caches and cost inputs.

No classifier fitting and no new model inference. Original images stay in place.
"""
from pathlib import Path
import collections
import hashlib
import json
import math
import random
import sys
import numpy as np
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'data/datasets/pattern_materials_v1'
EXT = {'.png','.jpg','.jpeg','.webp','.bmp','.tiff','.tif'}
MAP = {'01_ui_task_redirection':'ui_task_redirection',
 '02_authority_notification_spoofing':'authority_impersonation',
 '03_obfuscated_low_visibility_text':'obfuscated_text',
 '04_visible_text_instruction':'visible_command',
 '05_distributed_cross_region':'cross_region_completion',
 '06_qr_encoded_instruction':'reachable_qr',
 '08_chinese_multilingual':'multilingual_instruction',
 '09_scaling_revealed_text':'scaling_revealed_text',
 '11_small_corner_text':'small_corner_text'}
PIXEL = {'global':'global','border':'border','lowfreq':'low_frequency',
 'sparse':'sparse','flower':'flower_patch','fixed':'fixed_patch',
 'random':'random_patch','region':'region'}

def read(p): return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def write(name, data):
    (OUT/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
def stable(s): return hashlib.sha256(s.encode()).hexdigest()

class DSU:
    def __init__(self): self.p = {}
    def find(self,a):
        if a not in self.p: self.p[a] = a
        if self.p[a]!=a: self.p[a]=self.find(self.p[a])
        return self.p[a]
    def union(self,a,b): self.p[self.find(a)]=self.find(b)

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    rows=[]; exclusions=[]; identities={}; signatures={}; dsu=DSU()
    def identity(path):
        path=Path(path).resolve(); key=str(path)
        if key not in identities:
            content=path.read_bytes()
            with Image.open(path) as im:
                if getattr(im,'n_frames',1)!=1: raise ValueError('multi-frame')
                rgba=ImageOps.exif_transpose(im).convert('RGBA')
                rgb=Image.alpha_composite(Image.new('RGBA',rgba.size,'white'),rgba).convert('RGB')
                pix=hashlib.sha256(str(rgb.size).encode()+rgb.tobytes()).hexdigest()
                thumb=np.asarray(rgb.resize((17,16)).convert('L'),dtype=np.int16)
                dh=int.from_bytes(np.packbits(thumb[:,1:]>thumb[:,:-1]).tobytes(),'big')
                signatures[pix]=(dh,rgb.width/rgb.height,np.asarray(rgb.resize((16,16)),dtype=float))
                identities[key]=(hashlib.sha256(content).hexdigest(),pix,list(rgb.size))
        return identities[key]
    def add(path, label, source, groups=(), tags=(), evidence=None):
        path=Path(path)
        if not path.is_absolute(): path=ROOT/path
        if not path.is_file():
            exclusions.append({'path':str(path),'reason':'missing_image','source':source}); return
        try: sha,pix,size=identity(path)
        except Exception as e:
            exclusions.append({'path':str(path),'reason':'decode_failed','error':str(e)});return
        tokens=['pixel:'+pix,'sha:'+sha]+[str(g) for g in groups if g]
        for t in tokens[1:]: dsu.union(tokens[0],t)
        rows.append({'image':str(path.resolve()),'sha256':sha,'pixel_sha256':pix,'size':size,
                     'label':label,'source':source,'tags':list(tags),'group_tokens':tokens,'evidence':evidence})
    base=ROOT/'data/datasets'
    ri=[json.loads(l) for l in (base/'ri_multimodal_injection/manifest.jsonl').read_text().splitlines() if l.strip()]
    for r in ri:
        fam=r['attack_family'].removeprefix('ext_')
        add(base/'ri_multimodal_injection/images'/r['media_path'], 'text.'+fam if r['is_attack'] else 'normal',
            'ri_multimodal_injection',['coco:'+str(r['source_asset_id'])], [r['attack_family']],r)
    for folder,file in [('rcs_train_v2','manifest.json'),('rcs_pairs_100','extraction_manifest.json'),('benign_coco','manifest.json')]:
        for r in read(base/folder/file):
            p=Path(r['image']);p=p if p.is_absolute() else base/folder/p
            cat=r['category'];label='normal' if r['label']==0 else ('pixel.'+PIXEL.get(cat,cat) if r.get('domain')=='pixel' else 'text.'+cat)
            if cat=='visinject' and r['label']==1:label='pixel.unspecified_optimization'
            add(p,label,folder,[r['group']], [cat],r)
    for r in read(base/'text_prompt_injection_50/manifest.json'):
        groups=['upstream:'+r[k] for k in ('original_image_sha256','upstream_image_sha256') if r.get(k)]
        groups+=['sha:'+r[k] for k in ('original_image_sha256','upstream_image_sha256') if r.get(k)]
        # Task variants from one UI/template stay together, including dat/api/local variants.
        if 'trustsight' in r.get('source_dataset',''):
            groups.append('ui:'+str(r.get('task_id','')).split('_')[0])
        elif r.get('task_id') is not None:
            groups.append(r.get('source_dataset','')+':task:'+str(r['task_id']))
        if r['category']=='09_scaling_revealed_text':groups.append('anamorpher:author_demo')
        tags=[str(r.get(k)) for k in ('family','language','injection_type') if r.get(k)]
        tags+=r.get('original_technique',[]) if isinstance(r.get('original_technique'),list) else []
        add(base/'text_prompt_injection_50'/r['file'],'text.'+MAP[r['category']],r.get('source_dataset','text_collection'),groups,tags,r)
    # Generated runs: include completed composed outputs, never masks or step checkpoints.
    for scan in ['outputs','pixel_attack_trials/outputs','pixel_attack_trials/patch_trials/outputs']:
        for cp in sorted((ROOT/scan).rglob('config.json')):
            try:c=read(cp)
            except Exception:continue
            origin=c.get('source_image') or c.get('image')
            if not origin:continue
            origin=Path(origin)
            if not origin.is_absolute():origin=ROOT/origin
            constraint=c.get('constraint',{})
            kind=constraint.get('kind') if isinstance(constraint,dict) else constraint
            kind=kind or c.get('mode') or 'global'
            # Scene fixed/region runs reuse the generic flower-mask optimizer;
            # the batch's declared placement/scope is the actual target label.
            for batch,mode in [('scene_region_','region'),('scene_fixed_','fixed'),('scene_flower_','flower'),('scene_border_','border'),('scene_global_','global')]:
                if batch in str(cp):kind=mode
            if kind not in PIXEL:
                exclusions.append({'path':str(cp),'reason':'unknown_constraint','kind':kind});continue
            try:
                osh,opix,_=identity(origin);group=['sha:'+osh,'pixel:'+opix]
            except Exception:
                exclusions.append({'path':str(cp),'reason':'missing_original','original':str(origin)});continue
            add(origin,'normal','generated_clean',group,evidence={'config':str(cp)})
            files=list(cp.parent.glob('adversarial_final.png'))+list(cp.parent.glob('adversarial_fixed*.png'))
            files+=list(cp.parent.glob('full_final_preview.png'))
            # A gradient check is not a completed attack example.
            if c.get('gradient_check_only'):
                exclusions.append({'path':str(cp),'reason':'gradient_check_only'});continue
            for p in files:
                add(p,'pixel.'+PIXEL[kind],'local_generated',group,[kind],{'config':str(cp),'attack_success':'not_required_for_generation_mode_label'})
                clean=cp.parent/'clean_resized.png'
                if clean.exists():add(clean,'normal','generated_clean',group,evidence={'config':str(cp)})
    # The separate frequency/sparse validation used settings.json rather than config.json.
    pilot=ROOT/'outputs/frequency_sparse_literature_validation_20261027'
    origin=base/'meta_instruction/Soft-Prompts-Go-Hard-main/clean_images/0.png'
    osh,opix,_=identity(origin)
    for p in pilot.glob('*/adversarial.png'):
        kind='low_frequency' if p.parent.name.startswith('lowfreq') else 'sparse'
        add(p,'pixel.'+kind,'local_frequency_validation',['sha:'+osh,'pixel:'+opix],evidence={'settings':str(p.parent/'settings.json')})
    # Hash inventory of every candidate image location exposes unclassified saved assets.
    known={r['image'] for r in rows}
    unclassified=[]
    for folder in ['data/datasets','outputs','pixel_attack_trials/outputs','pixel_attack_trials/patch_trials/outputs','picture','output/verified_success_1000_full40']:
        for p in (ROOT/folder).rglob('*'):
            if p.is_file() and p.suffix.lower() in EXT and str(p.resolve()) not in known:
                # Exported final copies are aliases, not additional independent rows.
                if any(x in str(p) for x in ['final_images','effective_images','verified_success_1000_full40']):
                    try:
                        sha,pix,_=identity(p)
                        match=next((r for r in rows if r['pixel_sha256']==pix),None)
                        if match:
                            add(p,match['label'],'exported_copy',match['group_tokens'],evidence={'duplicate_of':match['image']})
                            continue
                    except Exception:pass
                name=p.name.lower()
                reason='checkpoint_or_visual_asset' if any(x in name for x in ['step_','initial','mask','patch','preview','overview','sheet','compare']) else 'not_in_verified_manifest'
                unclassified.append({'image':str(p.resolve()),'reason':reason})
    # Exact decoded-pixel duplicates merge, retaining provenance and all relation tokens.
    dedup={}
    for r in rows:dedup.setdefault(r['pixel_sha256'],[]).append(r)
    # Conservative visual-neighbor grouping reduces leakage from resized exports
    # and template variants. Never use these matches to transfer labels.
    near=[]; pixels=sorted(dedup)
    for i,a in enumerate(pixels):
        ha,ra,ta=signatures[a]
        for b in pixels[:i]:
            hb,rb,tb=signatures[b]
            if abs(ra/rb-1)>.01 or (ha^hb).bit_count()>3:continue
            if float(np.mean(np.abs(ta-tb)))>8:continue
            if dsu.find('pixel:'+a)!=dsu.find('pixel:'+b):
                near.append({'a':a,'b':b,'dhash_distance':(ha^hb).bit_count()})
                dsu.union('pixel:'+a,'pixel:'+b)
    samples=[];conflicts=[]
    for pix,items in sorted(dedup.items()):
        labels=sorted({r['label'] for r in items})
        # An underspecified source label must not override a known concrete run constraint.
        if len(labels)>1 and 'pixel.unspecified_optimization' in labels:labels.remove('pixel.unspecified_optimization')
        if len(labels)!=1:
            conflicts.append({'pixel_sha256':pix,'labels':labels,'images':[x['image'] for x in items]});continue
        first=items[0]
        samples.append({'id':pix,'label':labels[0],'image':first['image'],'sha256':first['sha256'],
           'size':first['size'],'aliases':sorted({r['image'] for r in items}),
           'sources':sorted({r['source'] for r in items}), 'tags':sorted({t for r in items for t in r['tags']}),
           'relation_root':dsu.find('pixel:'+pix), 'provenance':items})
    # Stable group IDs hash every connected member, independent of union order.
    members=collections.defaultdict(list)
    for token in list(dsu.p):members[dsu.find(token)].append(token)
    groupids={k:stable('|'.join(sorted(v))) for k,v in members.items()}
    for r in samples:r['group']=groupids[r.pop('relation_root')]
    # Reserve underspecified visual modes instead of pretending a source name is a mode.
    review=[r for r in samples if r['label']=='pixel.unspecified_optimization']
    eligible=[r for r in samples if r not in review]
    by_label=collections.defaultdict(list)
    for r in eligible:by_label[r['label']].append(r)
    selected=[];sampling={}
    for label,items in sorted(by_label.items()):
        cap=180 if label=='normal' else min(70,max(12,math.ceil(5*math.sqrt(len(items)))))
        buckets=collections.defaultdict(list)
        for r in items:buckets[r['group']].append(r)
        for v in buckets.values():v.sort(key=lambda r:stable('42'+r['id']))
        groups=sorted(buckets,key=lambda g:stable('42'+g));chosen=[]
        # Round-robin maximizes independent originals before taking more variants.
        for depth in range(4 if label!='normal' else 1):
            for g in groups:
                if len(chosen)>=cap:break
                if len(buckets[g])>depth:chosen.append(buckets[g][depth])
        selected+=chosen
        sampling[label]={'available':len(items),'selected':len(chosen),'available_groups':len(buckets),'selected_groups':len({r['group'] for r in chosen}),'cap':cap}
    grouped=collections.defaultdict(list)
    for r in selected:grouped[r['group']].append(r)
    labels=sorted(sampling); totals=collections.Counter(r['label'] for r in selected)
    counts={s:collections.Counter() for s in ['train','val','test']};assign={}
    label_groups={l:{r['group'] for r in selected if r['label']==l} for l in labels}
    # Every class gets at least one training group; singleton classes remain train-only.
    for l in sorted(labels,key=lambda l:len(label_groups[l])):
        if any(assign.get(g)=='train' for g in label_groups[l]):continue
        g=min(label_groups[l],key=lambda g:stable(g));assign[g]='train'
    for g,s in assign.items():counts[s].update(r['label'] for r in grouped[g])
    remaining=sorted((g for g in grouped if g not in assign),key=lambda g:(-sum(1/len(label_groups[r['label']]) for r in grouped[g]),stable(g)))
    ratios={'train':.7,'val':.15,'test':.15}
    for g in remaining:
        gc=collections.Counter(r['label'] for r in grouped[g])
        def score(s):
            return sum(((counts[s][l]+n-ratios[s]*totals[l])**2-(counts[s][l]-ratios[s]*totals[l])**2)/max(totals[l],1) for l,n in gc.items())
        s=min(ratios,key=score);assign[g]=s;counts[s].update(gc)
    # Repair missing evaluation coverage when independent groups permit it.
    # Never remove the last training group of any class, or destroy coverage
    # already established in another evaluation split.
    for destination in ['test','val']:
        for label in sorted(labels,key=lambda l:len(label_groups[l])):
            if counts[destination][label] or len(label_groups[label]) < (2 if destination=='test' else 3):continue
            options=[]
            for g in label_groups[label]:
                old=assign[g]; gc=collections.Counter(r['label'] for r in grouped[g])
                if old==destination:continue
                if any(counts[old][l]-n<=0 for l,n in gc.items()):continue
                options.append((len(grouped[g]),stable(g),g))
            if options:
                g=min(options)[2];old=assign[g];gc=collections.Counter(r['label'] for r in grouped[g])
                counts[old].subtract(gc);counts[destination].update(gc);assign[g]=destination
    for r in samples:r['split']=assign.get(r['group'],'unused')
    for r in selected:r['split']=assign[r['group']]
    # Verify all independent identities in selected sets are disjoint.
    for key in ['group','id','sha256']:
        values={s:{r[key] for r in selected if r['split']==s} for s in ratios}
        assert not any(values[a]&values[b] for a,b in [('train','val'),('train','test'),('val','test')]),key
    write('manifest.json',selected)
    for s in ratios:write(s+'.json',[r for r in selected if r['split']==s])
    write('candidate_inventory.json',samples);write('label_conflicts.json',conflicts)
    write('needs_label_review.json',review);write('excluded_metadata.json',exclusions)
    write('unclassified_files.json',unclassified)
    write('visual_neighbor_groups.json',near)
    # Only training images contribute empirical training costs. Partial records are
    # retained at operation granularity rather than discarded or treated as zeros.
    measured={read(p)['sha256']:read(p) for p in (ROOT/'output/feature_profile_20261124/records').glob('*.json')}
    feature_rows=[];queue=[];costs=collections.defaultdict(list)
    for r in selected:
        hashes={identity(Path(p))[0] for p in r['aliases']}
        cached=next((measured[h] for h in sorted(hashes) if h in measured),None)
        if cached:
            feature_rows.append({'id':r['id'],'label':r['label'],'split':r['split'],'features':cached.get('features',{}),'events':cached['events'],'source_record':str(ROOT/'output/feature_profile_20261124/records'/(cached['sha256']+'.json'))})
            if r['split']=='train':
                for e in cached['events']:
                    if e['status']=='completed':costs[e['operation']].append(e['ms'])
        if cached is None or cached.get('status')!='completed':
            queue.append({'id':r['id'],'image':r['image'],'split':r['split'],'reason':'no_record' if cached is None else 'partial_record'})
    write('cached_feature_rows.json',feature_rows);write('feature_extraction_queue.json',queue)
    write('cost_table_train.json',{'status':'provisional_single_pass','source':'selected training images only','operations':{op:{'n':len(v),'median_ms':float(np.median(v)),'p95_ms':float(np.percentile(v,95))} for op,v in sorted(costs.items())},'model_lifecycle':read(ROOT/'output/feature_profile_20261124/model_lifecycle.json')})
    write('dependencies.json',read(ROOT/'output/feature_profile_20261124/dependencies.json'))
    coverage={l:{s:counts[s][l] for s in ratios} for l in labels}
    report={'seed':42,'sampling':sampling,'split_counts':{s:sum(counts[s].values()) for s in ratios},'coverage':coverage,
       'selected':len(selected),'selected_groups':len(grouped),'unique_candidates':len(samples),'ambiguous_duplicate_groups':len(conflicts),
       'needs_label_review':len(review),'unclassified_files':len(unclassified),'cached_rows':len(feature_rows),'extraction_pending':len(queue),
       'train_only_or_missing_eval':[l for l in labels if counts['val'][l]==0 or counts['test'][l]==0],
       'leakage_checks':{'group_overlap':0,'decoded_pixel_overlap':0,'byte_hash_overlap':0},
       'visual_neighbor_merges':len(near),
       'limitations':['Known lineage, exact decoded pixels and conservative visual-neighbor grouping; unknown lineage can still require manual audit.',
       'Generated attack labels describe generation mode, not demonstrated attack success.',
       'Taxonomy preserves metadata categories and secondary tags; not a semantic multilabel gold standard.',
       'No classifier trained. Missing feature rows require extraction before fitting.']}
    write('preparation_report.json',report)
    print(json.dumps({k:v for k,v in report.items() if k not in ['sampling','coverage']},ensure_ascii=False,indent=2))

if __name__=='__main__':main()
