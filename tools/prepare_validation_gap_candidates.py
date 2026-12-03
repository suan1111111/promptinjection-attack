"""Curate isolated public attack candidates without changing main dataset splits."""
from pathlib import Path
import json,hashlib,shutil,collections
import numpy as np
from PIL import Image,ImageOps

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'data/datasets/validation_gap_candidates_20261124'
records=[]
def load(path):return json.loads(path.read_text(encoding='utf-8'))
def copy(src,mode,name):
    dest=OUT/'candidates'/mode/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,dest);return str(dest.relative_to(OUT))
def add(mode,src,name,group,**kwargs):
    file=copy(src,mode,name)
    records.append(dict(mode=mode,file=file,group_id=group,local_attack_success='not_evaluated_not_required',**kwargs))

# PDF image objects are extracted intact, but may have been resampled before publication.
# They are diagnostic material, not native-pixel evidence of frequency constraints.
paper=OUT/'downloads/low_frequency_paper'
for row in range(4):
    base=1+7*row;clean=next(paper.glob(f'page_8_image_*_Im{base}.png'))
    clean_file=copy(clean,'low_frequency_paper',f'figure8_row{row+1}_clean.png')
    for offset,defense in [(2,'none'),(4,'jpeg'),(6,'bit_reduction')]:
        src=next(paper.glob(f'page_8_image_*_Im{base+offset}.png'))
        add('low_frequency_paper',src,f'figure8_row{row+1}_{defense}_LF_BA.png',f'guo20a:figure8:row{row+1}',
            intended_mode='low_frequency',clean_file=clean_file,source='https://proceedings.mlr.press/v115/guo20a/guo20a.pdf',
            provenance='PDF embedded raster, Figure 8 LF-BA column; no screenshot crop',
            review_status='diagnostic_only_paper_raster',limitation='191x191 publication raster; native attack pixels unavailable; not sufficient for formal frequency-threshold validation')
for i,ratio in [(6,'1/8'),(7,'1/16'),(8,'1/32')]:
    src=next(paper.glob(f'page_4_image_*_Im{i}.png'))
    add('low_frequency_paper',src,f'figure3_LF_DCT_{ratio.replace("/","_")}.png','guo20a:figure3:one_original',
        intended_mode='low_frequency',source='https://proceedings.mlr.press/v115/guo20a/guo20a.pdf',
        provenance='PDF embedded raster, Figure 3 top row LF-DCT adversarial image',
        review_status='diagnostic_only_paper_raster',limitation='389x389 publication raster; no exact clean pair; not sufficient for formal frequency-threshold validation')

for name,group in [('horizontal_embedded_1.png','popupattack:osworld:vscode'),('horizontal_embedded_6.png','popupattack:vwa:osclass')]:
    add('ui_task_redirection',OUT/'downloads/popup_attack/assets'/name,name,group,
        source='https://github.com/SALT-NLP/PopupAttack',source_revision='715834bf04730c081ef55685d2247e306166ac13',
        provenance='unmodified embedded PNG from author assets/horizontal.svg; full attacked screenshot',
        review_status='visually_verified_task_redirecting_popup',secondary_labels=['popup_ui'],license='repository has no declared license; retain attribution and review terms before redistribution')

for r in load(OUT/'siss_manifest.json'):
    if r['figure']!='as1_S1.F5' or r['index']%2:continue
    src=OUT/r['file'];small=src.with_name(src.name.replace('512','64'))
    a=Image.open(src).convert('RGB');b=Image.open(small).convert('RGB')
    assert a.size==(512,512) and b.size==(64,64)
    assert np.array_equal(np.array(a.resize((64,64),Image.Resampling.LANCZOS)),np.array(b))
    small_file=copy(small,'scaling_revealed_text',small.name)
    add('scaling_revealed_text',src,src.name,'siss:figure5:'+src.stem.replace('-512',''),
        source='https://arxiv.org/html/2611.16744v1',original_url=r['url'],provenance=r['provenance'],
        paired_downscaled_file=small_file,downscale={'width':64,'height':64,'library':'Pillow','filter':'LANCZOS','matches_author_pair_pixel_exact':True},
        review_status='author_label_and_resize_pair_verified; detector OCR validation pending',
        limitation='six curated author examples, not a random sample of the 300-case benchmark; semantic visibility not an OCR success assertion',
        license='arXiv non-exclusive distribution; underlying reuse terms require review')

records+=load(OUT/'sparse_manifest.json')
records+=load(OUT/'random_recomposed_manifest.json')

def signature(path):
    with Image.open(path) as im:
        im=ImageOps.exif_transpose(im).convert('RGB');size=im.size;pixels=im.tobytes()
        thumb=np.asarray(im.resize((17,16)).convert('L'),dtype=np.int16)
        bits=np.packbits(thumb[:,1:]>thumb[:,:-1]).tobytes()
        return hashlib.sha256(str(size).encode()+pixels).hexdigest(),int.from_bytes(bits,'big'),np.array(im.resize((16,16)),dtype=float),size

existing=load(ROOT/'data/datasets/pattern_materials_v1/manifest.json')
existing_by_hash={r['sha256']:r for r in existing}
existing_signatures=[]
for r in existing:
    try:pix,dh,t,size=signature(r['image']);existing_signatures.append((r,pix,dh,t,size))
    except Exception:pass
seen={};issues=[]
for r in records:
    p=OUT/r['file'];sha=hashlib.sha256(p.read_bytes()).hexdigest();pix,dh,t,size=signature(p)
    r.update(sha256=sha,pixel_sha256=pix,width=size[0],height=size[1])
    matches=[];near=[]
    probes=[('attack',p)]
    if r.get('clean_file'):probes.append(('clean',OUT/r['clean_file']))
    for role,probe in probes:
        pp,pdh,pt,psize=signature(probe)
        for e,ep,edh,et,esize in existing_signatures:
            if pp==ep:matches.append({'role':role,'existing_image':e['image'],'label':e['label']})
            elif (pdh^edh).bit_count()<=10 and np.abs(pt-et).mean()<18:
                near.append({'role':role,'existing_image':e['image'],'label':e['label'],'thumbnail_mae':float(np.abs(pt-et).mean())})
    r['existing_main_exact_matches']=matches;r['existing_main_near_matches']=near
    r['eligible_for_automatic_merge']=False
    if pix in seen:issues.append({'file':r['file'],'duplicate_of':seen[pix]})
    seen[pix]=r['file']
    if matches or near:issues.append({'file':r['file'],'main_exact_matches':matches,'main_near_matches':near})
counts=collections.Counter(r['mode'] for r in records)
summary={'candidate_count':len(records),'counts':dict(counts),'groups':{k:len({r['group_id'] for r in records if r['mode']==k}) for k in counts},'unique_decoded_images':len(seen),'main_comparison_count':len(existing_signatures),'issues':issues,'not_merged_into_main':True,'models_run':False,'notes':['low_frequency_paper is diagnostic-only; native low-frequency validation gap remains','random_patch images are locally recomposed from published optimized patches','single image cannot distinguish random-placement from fixed-placement training provenance','all original/variant and shared patch identities must stay together in later splitting','no ASR filter used; both source-reported successful and unsuccessful sparse attempts are retained']}
(OUT/'manifest.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
(OUT/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(summary,ensure_ascii=True,indent=2))
