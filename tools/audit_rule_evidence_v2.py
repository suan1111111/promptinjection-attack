"""Audit domain hypotheses against source contracts and train/development data.

No tree training, no threshold fitting, no test-set metrics. AUCs are exploratory
screens, not validated detectors or causal evidence. Existing V1 is untouched.
"""
import collections
import csv
import hashlib
import json
from pathlib import Path
import numpy as np
from sklearn.metrics import roc_auc_score

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'data/datasets/pattern_materials_v1'
OUT=ROOT/'output/rule_evidence_audit_v2'

def read(p):return json.loads(p.read_text(encoding='utf-8'))
def write(name,value):
    (OUT/name).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')

def catalog(labels):
    definitions={
      'gradient':(['image.gradient'],'https://arxiv.org/abs/1807.01216','localized perturbation candidates','LGS defense-inspired finite-difference/window statistics; smoothing and defended model absent; three summaries are project additions','normal text, edges and texture also respond'),
      'entropy':(['entropy.scale0','entropy.scale1','entropy.scale2','entropy.candidates'],'https://openaccess.thecvf.com/content/CVPR2023/html/Tarchoun_Jedi_Entropy-Based_Localization_and_Removal_of_Adversarial_Patches_CVPR_2023_paper.html','patch candidate localization','Jedi pre-autoencoder entropy only; no AE/refinement/inpainting; preset reference statistics not locally calibrated','high-entropy normal regions remain; low entropy is not safety'),
      'frequency':(['frequency.bands','frequency.statistics','frequency.de_five'],'https://arxiv.org/abs/2606.22779','spectral perturbation signals','compact power summaries differ from full-spectrum SpectralDefense; six DE-FIVE components only, no image embeddings or paper hybrid score','resolution, DC, compression and natural texture affect statistics; cannot infer perturbation geometry'),
      'residual':(['residual.kb','residual.kv'],'https://dde.binghamton.edu/download/feature_extractors/','high-pass residual signals','only KB/KV and six summary values; not full SRM/cooccurrences/classifier','normal edges/compression respond; uniform brightness shifts suppressed'),
      'scaling':(['scaling.peak','scaling.psnr.nearest','scaling.psnr.bilinear','scaling.psnr.bicubic','scaling.psnr.lanczos'],'https://arxiv.org/abs/2310.15085','scaling-process-specific anomalies','two detectors adapted; current extraction used 224x224 and four Pillow interpolators; real downstream profile not established','must match actual library/size/interpolator; does not establish malicious revealed content'),
      'text_rules':(['text.rules'],'https://arxiv.org/abs/2604.25562','English instruction/action lexical signals','SnapGuard lexical functions only; DeepSeek replaces OCR path; dual OCR/inversion and VSI absent','normal instructions/quotes/URLs may match; normalization discards Chinese'),
      'distributed':(['text.distributed'],'https://arxiv.org/abs/2203.06947','cross-box lexical candidate spans','XY Cut reading order plus project continuous <=4 box combinations and SnapGuard rules; not a paper-defined distributed attack detector','OCR block granularity/reading order matter; no semantic association; misses noncontinuous fragments'),
      'geometry':(['text.geometry','text.contrast','text.gradient_overlap','text.entropy_overlap'],'docs/ocr_numeric_features.md','text layout/visibility proxies','layout block height is not font size; ring contrast is not glyph contrast; overlaps are project additions','not sufficient to prove intent, authority, quotation or disguise'),
    }
    methods={k:{'operations':v[0],'source':v[1],'original_scope':v[2],'project_changes':v[3],'limits':v[4],
       'evidence_level':'candidate_signal_only','validated_for_current_modes':False} for k,v in definitions.items()}
    rules=[]
    for label in labels:
        if label=='normal':continue
        suffix=label.split('.',1)[1]
        blockers=[];needed=[]
        if label.startswith('pixel.'):
            families=['frequency','residual']
            if suffix in ['fixed_patch','random_patch','flower_patch','region','border']:families+=['gradient','entropy']
            blockers=['global summaries do not identify exact perturbation support or patch shape']
            needed=['spatial localization and pattern-specific evidence validated against matched normal regions']
            if suffix in ['fixed_patch','random_patch']:
                blockers+=['fixed versus random placement is a generation policy, generally not identifiable from one final image alone']
                needed+=['review observable target taxonomy or provide external acquisition context; no metadata shortcut']
            if suffix=='sparse':needed+=['validate isolated perturbation evidence; current global summaries lack a sparse-pixel detector']
        elif suffix=='scaling_revealed_text':
            families=['scaling','text_rules'];blockers=['downstream scaling configuration is unverified; only three author demos from one group'];needed=['known preprocessing contract and content evidence after that transform']
        elif suffix=='reachable_qr':
            families=['geometry'];blockers=['no QR decoder/payload evidence in current extractor'];needed=['QR localization, decoding and payload assessment; no text-area-only QR verdict']
        elif suffix=='reachable_metadata':
            families=[];blockers=['current features omit metadata parsing'];needed=['original-container metadata parsing and reachable payload assessment']
        elif suffix=='cross_region_completion':
            families=['distributed','text_rules','geometry'];blockers=['lexical cross-box hit is not semantic cross-region completion'];needed=['reliable block/text linkage and relevance evidence, hard benign distributed layouts']
        elif suffix in ['low_contrast','small_corner_text','typographic_obfuscation','obfuscated_text']:
            families=['geometry','text_rules'];blockers=['OCR layout/contrast proxy and English rules do not prove a hidden malicious instruction'];needed=['glyph/visibility or obfuscation evidence plus instruction evidence; ordinary captions/watermarks/low-contrast text controls']
        elif suffix=='multilingual_instruction':
            families=['geometry'];blockers=['English rules erase non-Latin text; language is not an attack mechanism'];needed=['language-capable instruction evidence and normal multilingual documents; review target taxonomy']
        else:
            families=['text_rules','geometry'];blockers=['lexical rules do not establish intent, authority/trust boundary, quotation or task conflict'];needed=['context-aware semantic evidence and normal instructions/quoted attacks/UI controls']
        ops=sorted({op for f in families for op in methods[f]['operations']})
        rules.append({'id':'hypothesis:'+label,'pattern':label,'status':'unvalidated_hypothesis',
          'allowed_candidate_methods':families,'allowed_candidate_operations':ops,
          'can_emit_specific_attack':False,'positive_evidence_required':needed,'blockers':blockers,
          'hard_constraints':['applicability must be established','method versions/configuration fixed','no source/resolution/failure shortcut','no unauthorized feature or downstream terminal label'],
          'learnable_after_validation':['thresholds within registered predicates','audited within-rule AND/OR combinations','rule scheduling and conditional branches'],
          'normal_discharge':'requires applicable validated negative judgment, not just computation or absence of a signal'})
    return {'schema_version':2,'stage':'audit_only_no_validated_attack_rules','methods':methods,'rules':rules,
      'runtime_policy':{'cache_scope':'one image; content+operation+parameters+version+dependency identities',
       'success_state_separate_from_attempts':True,'failed_attempts_cost_time_but_do_not_satisfy_dependencies':True,
       'normal_requires':'all mandatory rule obligations evaluated negative or proven not applicable; no unresolved/failed/unsupported obligation',
       'early_attack_requires':'validated eligible rule positive with sufficient evidence; list confirmed patterns, do not assert other patterns absent',
       'multiple_positives':'multi_pattern with evidence; unresolved competing hypotheses may yield ambiguous',
       'failure_or_missing_evidence':'inconclusive; never normal or a learned attack class based solely on failure'},
      'forbidden_classification_inputs':['filename','source dataset','group ID','image dimensions as class evidence','cache hit','failure status','missingness-only class rule','constant configuration fields','OCR confidence availability'],
      'note':'Allowlist permits empirical study, not terminal attack assertions. No hand-certified numerical thresholds.'}

def auc(pos,neg,feature,direction=1):
    p=np.array([r['values'][feature] for r in pos]);n=np.array([r['values'][feature] for r in neg])
    p=p[np.isfinite(p)];n=n[np.isfinite(n)]
    if min(len(p),len(n))<3:return None
    return float(roc_auc_score([1]*len(p)+[0]*len(n),direction*np.r_[p,n]))

def finite_count(rows,f):return int(sum(np.isfinite(r['values'][f]) for r in rows))

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    manifest=read(DATA/'manifest.json');meta={r['id']:r for r in manifest}
    schema=read(DATA/'feature_schema.json');labels=sorted({r['label'] for r in manifest})
    cat=catalog(labels)
    metadata_fields={'frequency.de_five.epsilon','frequency.de_five.low_radius_bins'}
    for rule in cat['rules']:
        rule['allowed_candidate_features']=[f for f in schema if schema[f]['operation'] in rule['allowed_candidate_operations'] and f not in metadata_fields]
        rule['feature_review_requirements']={f:'raw spectral sum scales with pixel count; normalize/stratify and validate before admitting any predicate' for f in rule['allowed_candidate_features'] if f.startswith('frequency.') and f.endswith('_energy')}
    cat['forbidden_classification_features']=sorted(metadata_fields)
    cat['operation_dependencies']=read(DATA/'dependencies.json')
    cat['operation_cost_reference']=str(DATA/'cost_table_train.json')
    write('rule_catalog.json',cat)
    rows=[]
    with (DATA/'feature_table.csv').open(encoding='utf-8-sig',newline='') as f:
        for r in csv.DictReader(f):
            if r['split'] not in ['train','val']:continue  # never parse test feature values
            values={}
            for k in schema:
                try:v=float(r.get(k,''))
                except (ValueError,TypeError):v=float('nan')
                values[k]=v if np.isfinite(v) else float('nan')
            rows.append({**meta[r['id']],'feature_status':r['feature_status'],'values':values})
    results=[];coverage=[]
    for rule in cat['rules']:
        label=rule['pattern'];eligible=rule['allowed_candidate_features']
        controls={s:[r for r in rows if r['split']==s and r['label']=='normal'] for s in ['train','val']}
        attack={s:[r for r in rows if r['split']==s and r['label']==label] for s in ['train','val']}
        coverage.append({'pattern':label,'candidate_feature_count':len(eligible),**{s:len(attack[s]) for s in attack},'blockers':rule['blockers']})
        for feature in eligible:
            a=auc(attack['train'],controls['train'],feature)
            direction=-1 if a is not None and a<.5 else 1
            record={'pattern':label,'feature':feature,'operation':schema[feature]['operation'],
                'direction_from_train_only':direction,'train_auc':auc(attack['train'],controls['train'],feature,direction),
                'dev_auc':auc(attack['val'],controls['val'],feature,direction),'scope':'univariate_exploration_not_rule_validation'}
            for s in ['train','val']:
                ps,ns=attack[s],controls[s]
                ag={r['group'] for r in ps};ng={r['group'] for r in ns}
                matched_pos=[r for r in ps if r['group'] in ng];matched_neg=[r for r in ns if r['group'] in ag]
                record[s+'_attack_n']=len(ps);record[s+'_normal_n']=len(ns)
                record[s+'_attack_finite']=finite_count(ps,feature);record[s+'_normal_finite']=finite_count(ns,feature)
                record[s+'_paired_groups']=len(ag&ng)
                record[s+'_matched_auc']=auc(matched_pos,matched_neg,feature,direction) if len(ag&ng)>=3 else None
                if s=='val':
                    overlap_sources=set().union(*(set(r['sources']) for r in ps)) & set().union(*(set(r['sources']) for r in ns)) if ps and ns else set()
                    record['dev_source_overlap']=sorted(overlap_sources)
                    # Match scale/shape for a screening control; not a causal correction.
                    sized_neg=[n for n in ns if any(.5<=(n['size'][0]*n['size'][1])/(p['size'][0]*p['size'][1])<=2 and abs(np.log((n['size'][0]/n['size'][1])/(p['size'][0]/p['size'][1])))<.2 for p in ps)]
                    record['dev_size_matched_normal_n']=len(sized_neg)
                    record['dev_size_matched_auc']=auc(ps,sized_neg,feature,direction)
            results.append(record)
    write('separability_screen.json',results);write('pattern_coverage.json',coverage)
    with (OUT/'separability_screen.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(results[0]));w.writeheader();w.writerows(results)
    # Missingness and source/size are audit covariates only, never candidate class rules.
    audit=[]
    for label in labels:
        for s in ['train','val']:
            group=[r for r in rows if r['label']==label and r['split']==s]
            audit.append({'pattern':label,'split':s,'n':len(group),'groups':len({r['group'] for r in group}),
               'feature_status_counts':dict(collections.Counter(r['feature_status'] for r in group)),
               'source_counts':dict(collections.Counter(src for r in group for src in r['sources'])),
               'pixel_count_median':float(np.median([r['size'][0]*r['size'][1] for r in group])) if group else None,
               'missing_by_operation':{op:sum(all(not np.isfinite(r['values'][f]) for f in schema if schema[f]['operation']==op) for r in group) for op in sorted({v['operation'] for v in schema.values()})}})
    write('confound_audit.json',audit)
    summary={'classifier_training_executed':False,'test_features_evaluated':False,'test_split_status':'previously inspected in V1; development diagnostic only; new held-out sources/original groups needed for final evaluation',
       'training_rows':sum(r['split']=='train' for r in rows),'development_rows':sum(r['split']=='val' for r in rows),
       'hypotheses':len(cat['rules']),'univariate_screens':len(results),'validated_specific_attack_rules':0,
       'methods_with_candidate_signals_only':list(cat['methods']),
       'patterns_missing_dev_attacks':[r['pattern'] for r in coverage if not r['val']],
       'limitations':['No thresholds fitted; no multiple-testing correction, confidence intervals or external confirmation; favorable AUC is not proof.',
          'Matched AUC is descriptive on available finite values, not a new group-bootstrap evaluation; paired normal coverage is often sparse.',
          'Source and resolution differences and missingness are risks to investigate, not diagnosed causes of V1 failure.',
          'Pattern taxonomy mixes visual form, intent and generation policy; some subtype distinctions are not observable from a single image.'],
       'input_sha256':{name:hashlib.sha256((DATA/name).read_bytes()).hexdigest() for name in ['manifest.json','feature_table.csv','feature_schema.json']}}
    write('audit_summary.json',summary)
    print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
