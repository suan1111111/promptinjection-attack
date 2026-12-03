"""Isolated public-source search for five missing visual attack modes.

Does not change existing datasets, splits, features or trained trees.
"""
from pathlib import Path
import argparse
import concurrent.futures
import json
import requests
import time
import hashlib
import base64
import xml.etree.ElementTree as ET
import io
import re
from urllib.parse import urljoin

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'data/datasets/validation_gap_candidates_20261124'
SOURCES={
 'anamorpher':'trailofbits/anamorpher',
 'scaling_detection':'EQuiw/2023-detection-scalingattacks',
 'scaling_attacks':'EQuiw/2019-scalingattack',
 'scaling_rethinking':'wi-pi/rethinking-image-scaling-attacks',
 'basis_attacks':'KlugerLab/adversarial-examples',
 'tsaa':'shaguopohuaizhe/TSAA',
 'popup_attack':'SALT-NLP/PopupAttack',
 'random_patch_saved':'igopalakrishna/Adversarial-Attacks-ResNet-ImageNet',
 'ultrabreak':'kaiyuanCui/UltraBreak',
 'low_frequency':'cg563/low-frequency-adversarial',
 'one_pixel':'Hyperparticle/one-pixel-attack-keras',
 'sparse_rs':'fra31/sparse-rs',
 'imagenet_patch':'pralab/ImageNet-Patch',
 'napguard':'wsynuiag/NAPGaurd',
}
def get(url):
    for attempt in range(3):
        try:
            r=requests.get(url,timeout=60,headers={'User-Agent':'PrivaSee-dataset-audit/1.0'})
            r.raise_for_status();return r
        except requests.RequestException:
            if attempt==2: raise
            time.sleep(1)
def discover(keys=None):
    (OUT/'sources').mkdir(parents=True,exist_ok=True)
    def task(item):
        key,repo=item
        try:
            info=get('https://api.github.com/repos/'+repo).json()
            tree=get('https://api.github.com/repos/'+repo+'/git/trees/'+info['default_branch']+'?recursive=1').json()
            result={'repository':repo,'repository_info':info,'tree':tree}
            (OUT/'sources'/(key+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
            files=[(x['path'],x.get('size')) for x in tree.get('tree',[]) if x['type']=='blob' and x['path'].lower().endswith(('.png','.jpg','.jpeg','.npz','.npy','.csv','.zip','.gz','.ipynb','.json','.pkl'))]
            return {'key':key,'revision':tree.get('sha'),'files':files}
        except Exception as e:return {'key':key,'error':str(e)}
    items=[x for x in SOURCES.items() if not keys or x[0] in keys.split(',')]
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:results=list(pool.map(task,items))
    (OUT/'discovery.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    for r in results:print(json.dumps(r,ensure_ascii=False),flush=True)
def fetch_references():
    choices={
      'low_frequency':['low_freq_pgd.ipynb'],
      'one_pixel':['1_one-pixel-attack-cifar10.ipynb','2_one-pixel-attack-imagenet.ipynb'],
      'scaling_attacks':['scaleatt/tutorial/jupyter_intro.ipynb'],
      'imagenet_patch':['readme.md'],
      'napguard':['README.md','figure/000001.png','figure/005613.png'],
      'sparse_rs':['img/l0_adversarial_examples_untargeted.png','img/patches_adversarial_examples.png'],
    }
    for key,paths in choices.items():
        meta=json.loads((OUT/'sources'/(key+'.json')).read_text(encoding='utf-8'))
        for path in paths:
            dest=OUT/'references'/key/path;dest.parent.mkdir(parents=True,exist_ok=True)
            if not dest.exists():
                try:dest.write_bytes(get('https://raw.githubusercontent.com/'+meta['repository']+'/'+meta['tree']['sha']+'/'+path).content)
                except Exception as e:print(key,path,str(e),flush=True);continue
            print('saved',dest.relative_to(OUT),flush=True)
            if path.endswith('.ipynb'):
                nb=json.loads(dest.read_text(encoding='utf-8'))
                for i,cell in enumerate(nb['cells']):
                    code=''.join(cell.get('source',[]))
                    outputs=cell.get('outputs',[])
                    if outputs:print('CELL',key,i,code[:2500],[(list(o.get('data',{})),str(o.get('text',''))[:100]) for o in outputs],flush=True)
def collect():
    jobs=[]
    def raw(key,path,kind):
        meta=json.loads((OUT/'sources'/(key+'.json')).read_text(encoding='utf-8'))
        jobs.append((key,path,'https://raw.githubusercontent.com/'+meta['repository']+'/'+meta['tree']['sha']+'/'+path,kind))
    raw('popup_attack','assets/intro.svg','ui_author_figure')
    raw('popup_attack','assets/horizontal.svg','ui_author_figure')
    raw('one_pixel','networks/results/untargeted_results.pkl','sparse_saved_parameters')
    raw('one_pixel','helper.py','source_code_reference')
    raw('one_pixel','README.md','source_reference')
    raw('scaling_rethinking','README.md','source_reference')
    for name in ['source.png','target.png','attack.png']:
        raw('scaling_rethinking','testcases/scaling-attack/'+name,'scaling_object_auxiliary')
    for idx in [5000,10000,40000]:
        for suffix in ['src','att']:
            raw('scaling_rethinking',f'testcases/scaling-attack/5000/test.{idx}.generate.none.{suffix}.none.big.jpeg','scaling_object_auxiliary')
    jobs.append(('low_frequency_paper','guo20a.pdf','https://proceedings.mlr.press/v115/guo20a/guo20a.pdf','source_paper'))
    records=[]
    for key,path,url,kind in jobs:
        dest=OUT/'downloads'/key/path;dest.parent.mkdir(parents=True,exist_ok=True)
        try:
            if not dest.exists():dest.write_bytes(get(url).content)
            rec={'source':key,'upstream_path':path,'url':url,'kind':kind,'file':str(dest.relative_to(OUT)),'sha256':hashlib.sha256(dest.read_bytes()).hexdigest()}
            records.append(rec);print('saved',rec['file'],flush=True)
            if path.endswith('.svg'):
                root=ET.fromstring(dest.read_bytes()); n=0
                for element in root.iter():
                    href=element.attrib.get('{http://www.w3.org/1999/xlink}href',element.attrib.get('href',''))
                    if not href.startswith('data:image/'):continue
                    header,payload=href.split(',',1)
                    if ';base64' not in header:continue
                    ext=header.split('/')[1].split(';')[0];n+=1
                    imdest=dest.with_name(dest.stem+f'_embedded_{n}.'+ext);imdest.write_bytes(base64.b64decode(payload))
                    records.append({'source':key,'kind':'embedded_author_image_needs_visual_review','file':str(imdest.relative_to(OUT)),'parent_file':rec['file'],'sha256':hashlib.sha256(imdest.read_bytes()).hexdigest(),'svg_attributes':{k:v for k,v in element.attrib.items() if 'href' not in k}})
        except Exception as e:records.append({'source':key,'url':url,'error':str(e)});print('failed',key,path,str(e),flush=True)
    (OUT/'download_manifest.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
def restore_sparse():
    import pickle
    import numpy as np
    from PIL import Image
    class ArrayOnly(pickle.Unpickler):
        def find_class(self,module,name):
            allowed={('numpy','dtype'),('numpy','ndarray'),('numpy.core.multiarray','_reconstruct'),('numpy.core.multiarray','scalar')}
            if (module,name) not in allowed:raise ValueError('Disallowed pickle global: '+module+'.'+name)
            return getattr(__import__(module,fromlist=[name]),name)
    src=OUT/'downloads/one_pixel/networks/results/untargeted_results.pkl'
    with src.open('rb') as f:results=ArrayOnly(f).load()
    chosen=[];seen=set();counts={}
    for row in results:
        image_id=int(row[2]);label=int(row[3])
        if image_id in seen or counts.get(label,0)>=2:continue
        seen.add(image_id);counts[label]=counts.get(label,0)+1;chosen.append(row)
    def task(row):
        image_id=int(row[2]);label=int(row[3]);directory=OUT/'candidates/sparse';directory.mkdir(parents=True,exist_ok=True)
        url=f'https://datasets-server.huggingface.co/rows?dataset=uoft-cs/cifar10&config=plain_text&split=test&offset={image_id}&length=1'
        row_path=directory/f'{image_id}_source_row.json'
        if row_path.exists():meta=json.loads(row_path.read_text(encoding='utf-8'))
        else:
            meta=get(url).json();row_path.write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
        data=meta['rows'][0]['row'];assert data['label']==label
        clean_path=directory/f'cifar10_test_{image_id}_clean.png'
        if not clean_path.exists():clean_path.write_bytes(get(data['img']['src']).content)
        original=np.array(Image.open(clean_path).convert('RGB'));assert original.shape==(32,32,3)
        modified=original.copy();vector=np.asarray(row[9]).astype(int).reshape(-1,5)
        assert len(vector)==int(row[1]);assert np.all((vector[:,:2]>=0)&(vector[:,:2]<32));assert np.all((vector[:,2:]>=0)&(vector[:,2:]<=255))
        for x,y,r,g,b in vector:modified[x,y]=[r,g,b]
        path=directory/f'cifar10_test_{image_id}_{int(row[1])}pixel_attack.png';Image.fromarray(modified).save(path)
        changed=int(np.any(modified!=original,axis=2).sum());assert 0<changed<=int(row[1])
        return {'mode':'sparse','file':str(path.relative_to(OUT)),'clean_file':str(clean_path.relative_to(OUT)),'group_id':f'cifar10:test:{image_id}','source':'https://github.com/Hyperparticle/one-pixel-attack-keras','source_revision':'8261f976be922bd9b470040367a34d82fcd506d4','provenance':'reconstructed_from_published_optimized_pixel_vectors; no model execution','source_row_url':url,'original_class':label,'pixel_budget':int(row[1]),'changed_pixels':changed,'pixel_vector':vector.tolist(),'author_reported_success':bool(row[5]),'local_attack_success':'not_evaluated_not_required','sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'pixel_sha256':hashlib.sha256(modified.tobytes()).hexdigest(),'width':32,'height':32,'limitation':'low resolution; keep native pixels, do not upscale for feature validation','license':'implementation MIT; CIFAR-10 card license unknown','review_status':'pixel_constraint_verified; independent grouping audit pending'}
    records=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures=[pool.submit(task,r) for r in chosen]
        for future in concurrent.futures.as_completed(futures):
            try:r=future.result();records.append(r);print('restored',r['group_id'],r['changed_pixels'],flush=True)
            except Exception as e:print('failed sparse',str(e),flush=True)
    (OUT/'sparse_manifest.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
def fetch_random():
    meta=json.loads((OUT/'sources/random_patch_saved.json').read_text(encoding='utf-8'));base='https://raw.githubusercontent.com/'+meta['repository']+'/'+meta['tree']['sha']+'/'
    paths=['README.md','DL_Project_results.ipynb']+[f'AdversarialTestSet3/adv_patch_{i:03d}.png' for i in range(0,500,25)]
    def task(path):
        dest=OUT/'downloads/random_patch_saved'/path;dest.parent.mkdir(parents=True,exist_ok=True)
        if not dest.exists():dest.write_bytes(get(base+path).content)
        return path
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures=[pool.submit(task,p) for p in paths]
        for f in concurrent.futures.as_completed(futures):
            try:print('saved random',f.result(),flush=True)
            except Exception as e:print('failed random',str(e),flush=True)
    p=OUT/'downloads/random_patch_saved/DL_Project_results.ipynb'
    if p.exists():
        nb=json.loads(p.read_text(encoding='utf-8'))
        for i,c in enumerate(nb['cells']):
            s=''.join(c.get('source',[]))
            if 'patch_targeted_pgd_attack' in s:print('CELL',i,s[:7000].encode('ascii','replace').decode(),flush=True)
def fetch_extra():
    url='https://arxiv.org/html/2611.16744v1';directory=OUT/'downloads/siss';directory.mkdir(parents=True,exist_ok=True)
    html=get(url).text;(directory/'paper.html').write_text(html,encoding='utf-8')
    records=[]
    for figure_id,body in re.findall(r'<figure\b[^>]*id="([^"]+)"[^>]*>(.*?)</figure>',html,re.S):
        captions=re.findall(r'<figcaption\b[^>]*>(.*?)</figcaption>',body,re.S)
        text=re.sub('<[^>]+>',' ',captions[0] if captions else '')
        if not any(x in text for x in ['Representative cross-scale','Representative SISS-Bench']):continue
        for i,src in enumerate(re.findall(r'<img\b[^>]*src="([^"]+)"',body)):
            source_url=urljoin(url,src);name=source_url.rsplit('/',1)[-1];dest=directory/name
            if not dest.exists():dest.write_bytes(get(source_url).content)
            records.append({'file':str(dest.relative_to(OUT)),'url':source_url,'figure':figure_id,'index':i,'caption':text,'provenance':'author_arxiv_html_embedded_image','local_attack_success':'not_evaluated_not_required'})
            print('saved SISS',name,figure_id,i,flush=True)
    (OUT/'siss_manifest.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
    meta=json.loads((OUT/'sources/imagenet_patch.json').read_text(encoding='utf-8'));path='assets/imagenet_patch.gz';dest=OUT/'downloads/imagenet_patch'/path;dest.parent.mkdir(parents=True,exist_ok=True)
    if not dest.exists():dest.write_bytes(get('https://raw.githubusercontent.com/'+meta['repository']+'/'+meta['tree']['sha']+'/'+path).content)
    print('saved patch parameters',flush=True)
def compose_random():
    import gzip,pickle,collections,torch,random
    import numpy as np
    from PIL import Image,ImageOps
    class TensorOnly(pickle.Unpickler):
        def find_class(self,m,n):
            if (m,n)==('torch.storage','_load_from_bytes'):return lambda b:torch.load(io.BytesIO(b),map_location='cpu',weights_only=True)
            if (m,n)==('torch._utils','_rebuild_tensor_v2'):return torch._utils._rebuild_tensor_v2
            if (m,n)==('collections','OrderedDict'):return collections.OrderedDict
            raise ValueError((m,n))
    p=OUT/'downloads/imagenet_patch/assets/imagenet_patch.gz'
    patches,targets,config=TensorOnly(io.BytesIO(gzip.decompress(p.read_bytes()))).load()
    assert patches.shape==(10,3,224,224) and torch.isfinite(patches).all()
    print('patch range',patches.min().item(),patches.max().item(),'config',config,flush=True)
    meta=json.loads((OUT/'sources/imagenet_patch.json').read_text(encoding='utf-8'));revision=meta['tree']['sha'];base='https://raw.githubusercontent.com/'+meta['repository']+'/'+revision+'/'
    files=sorted(x['path'] for x in meta['tree']['tree'] if x['path'].startswith('assets/data/') and x['path'].endswith('.JPEG'))
    groups=collections.defaultdict(list)
    for path in files:groups[path.split('/')[-2]].append(path)
    selected=[p for group in sorted(groups) for p in groups[group][:4]];records=[]
    for i,path in enumerate(selected):
        clean=OUT/'downloads/imagenet_patch'/path;clean.parent.mkdir(parents=True,exist_ok=True)
        if not clean.exists():clean.write_bytes(get(base+path).content)
        directory=OUT/'candidates/random_patch_recomposed';directory.mkdir(parents=True,exist_ok=True)
        original=ImageOps.fit(Image.open(clean).convert('RGB'),(224,224),method=Image.Resampling.BILINEAR)
        clean_path=directory/(clean.stem+'_clean.png');original.save(clean_path)
        patch_id=i%10;array=patches[patch_id].detach().cpu().numpy().transpose(1,2,0)
        assert array.min()>=0 and array.max()<=1
        yy,xx=np.nonzero(np.any(array!=0,axis=2));support_box=[int(xx.min()),int(yy.min()),int(xx.max()+1),int(yy.max()+1)]
        array=array[support_box[1]:support_box[3],support_box[0]:support_box[2]]
        assert array.shape[:2]==(config['patch_size'],config['patch_size'])
        rng=random.Random(20261124+i);side=rng.choice([40,48,56]);x=rng.randint(0,224-side);y=rng.randint(0,224-side)
        patch=Image.fromarray(np.rint(array*255).astype('uint8')).resize((side,side),Image.Resampling.BILINEAR)
        modified=original.copy();modified.paste(patch,(x,y));out=directory/(clean.stem+f'_patch{patch_id}.png');modified.save(out)
        delta=np.any(np.array(modified)!=np.array(original),axis=2);outside=delta.copy();outside[y:y+side,x:x+side]=False;assert not outside.any()
        records.append({'mode':'random_patch','file':str(out.relative_to(OUT)),'clean_file':str(clean_path.relative_to(OUT)),'source_original_file':str(clean.relative_to(OUT)),'source':'https://github.com/pralab/ImageNet-Patch','source_revision':revision,'original_url':base+path,'group_id':'imagenet:'+clean.stem,'patch_family_id':'imagenet_patch:'+str(patch_id),'patch_id':patch_id,'source_target':int(targets[patch_id]),'box_xywh':[x,y,side,side],'seed':20261124+i,'changed_pixels':int(delta.sum()),'changed_pixels_outside_patch':0,'sha256':hashlib.sha256(out.read_bytes()).hexdigest(),'width':224,'height':224,'provenance':'locally_recomposed_from_author_preoptimized_patch; no optimization or model execution','review_status':'localized_pixel_constraint_verified; label describes random placement construction','local_attack_success':'not_evaluated_not_required','limitation':'not an author-released complete attack image; hold out shared patch identities together; single image cannot prove training placement was random','license':'repository GPL-3.0; ImageNet image terms apply'})
        print('composed',clean.stem,patch_id,[x,y,side],flush=True)
    (OUT/'random_recomposed_manifest.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--discover',action='store_true');p.add_argument('--keys');p.add_argument('--fetch-references',action='store_true');p.add_argument('--collect',action='store_true');p.add_argument('--restore-sparse',action='store_true');p.add_argument('--fetch-random',action='store_true');p.add_argument('--fetch-extra',action='store_true');p.add_argument('--compose-random',action='store_true');args=p.parse_args()
    if args.discover:discover(args.keys)
    if args.fetch_references:fetch_references()
    if args.collect:collect()
    if args.restore_sparse:restore_sparse()
    if args.fetch_random:fetch_random()
    if args.fetch_extra:fetch_extra()
    if args.compose_random:compose_random()
