"""Replay frozen regional candidate and probe attenuated paired differences.

Attenuation is a controlled image-form diagnostic, not a newly optimized attack
and not an independent test. No thresholds are fitted in this script.
"""
from __future__ import annotations
import hashlib,json,sys
from pathlib import Path
import numpy as np
from PIL import Image
from scipy.stats import beta
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
from region_candidate_side import RULE,evaluate_tiles
from check_region_suspicion_side import extract_local,make_candidates
from profile_image_features import decode
OUT=ROOT/'output/region_rule_recheck_20261127'

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def write(name,value):(OUT/name).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')

def main():
    OUT.mkdir(exist_ok=True,parents=True)
    manifest=json.loads((ROOT/'output/rule_validation_20261124_v1/audited_manifest.json').read_text(encoding='utf-8'))
    rows=[r for r in manifest if r['label']=='pixel.region' and r['form_verified']]
    write('protocol.json',dict(rule=RULE,thresholds_frozen_before_recheck=True,budgets_255=[0,4,8,16,24,32],
        derivation='clean + round((original_attack-clean)*budget/32), uint8; not reoptimized',
        provenance='same already-exposed originals; no additional independent samples',
        purpose='identify limits of current fixed fine-pattern gate and candidate coverage',
        metric='native modified-point coverage; zero when image gate does not trigger',
        signature=sha(__file__)))
    details=[];audit=[]
    for r in rows:
        assert sha(r['image'])==r['sha256'],'stale image '+r['id']
        clean=decode(Path(r['clean_image']).read_bytes());attack=decode(Path(r['image']).read_bytes())
        c=np.asarray(clean,dtype=np.int16);a=np.asarray(attack,dtype=np.int16)
        assert c.shape==a.shape;delta=a-c
        with np.load(r['localization_annotation']) as gt:
            changed=np.any(delta!=0,axis=2)
            assert np.array_equal(changed,gt['changed']);assert not np.any(changed&~gt['allowed'])
        assert np.abs(delta).max()<=32
        configs=[p['evidence']['config'] for p in r['provenance'] if p.get('evidence',{}).get('config')]
        config=Path(configs[0]);maskpath=config.parent/'constraint_mask.png'
        audit.append(dict(id=r['id'],original_group=r['connected_group'],role=r['role'],
            clean_sha256=sha(r['clean_image']),attack_sha256=sha(r['image']),
            saved_mask_sha256=sha(maskpath) if maskpath.exists() else None,
            config_sha256=sha(config),native_difference_verified=True))
        for budget in (0,4,8,16,24,32):
            pixels=np.clip(c+np.rint(delta*(budget/32)),0,255).astype(np.uint8)
            im=Image.fromarray(pixels);_,tiles=extract_local(im);result,mask=evaluate_tiles(tiles)
            actual=np.any(pixels.astype(np.int16)!=c,axis=2)
            _,ungated=make_candidates(tiles,RULE['candidate_kb_mean_min'],RULE['candidate_ratio_min'])
            details.append(dict(id=r['id'],connected_group=r['connected_group'],role=r['role'],budget_255=budget,
                flagged=result['suspicious_regional_fine_pattern'],strong_window_fraction=result['strong_window_fraction'],
                changed_fraction=float(actual.mean()),actual_linf_255=int(np.abs(pixels.astype(np.int16)-c).max()),
                coverage=float(mask[actual].mean()) if actual.any() and mask is not None else 0. if actual.any() else None,
                candidate_area=float(mask.mean()) if mask is not None else 0.,
                ungated_coverage=float(ungated[actual].mean()) if actual.any() else None))
    summary=[]
    for budget in (0,4,8,16,24,32):
        sub=[r for r in details if r['budget_255']==budget];coverage=[r['coverage'] for r in sub if r['coverage'] is not None]
        summary.append(dict(budget_255=budget,n=len(sub),flagged=sum(r['flagged'] for r in sub),
            coverage_mean=float(np.mean(coverage)) if coverage else None,coverage_min=min(coverage) if coverage else None,
            candidate_area_mean=float(np.mean([r['candidate_area'] for r in sub]))))
    original=[r for r in details if r['budget_255']==32];n=len(original);k=sum(r['flagged'] for r in original)
    report=dict(rule=RULE,summary=summary,independent_original_groups=len({r['connected_group'] for r in rows}),
        saved_mask_unique_byte_hashes=len({r['saved_mask_sha256'] for r in audit if r['saved_mask_sha256']}),
        recall_group_one_sided95_lower=float(beta.ppf(.05,k,n-k+1)) if k else 0.,
        conclusion='limited support on existing fine-pattern samples; not all arbitrary-shape perturbations',
        no_tree=True,no_independent_test=True)
    write('native_audit.json',audit);write('strength_results.json',details);write('report.json',report)
    print(json.dumps(report,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
