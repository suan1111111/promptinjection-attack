"""Reproducible supplementary audits/figures; does not alter labels or thresholds."""
import argparse
import collections
import csv
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageOps

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
import validate_detection_rules as validation


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,default=validation.OUT)
    out=parser.parse_args().out;validation.OUT=out
    rows=validation.read(out/'audited_manifest.json');byid={r['id']:r for r in rows}
    records={r['id']:validation.read(out/'features'/(r['id']+'.json')) for r in rows}
    # Pillow container audit is bounded: absence of exposed fields is not a full
    # proof about every proprietary metadata segment or upstream original.
    containers=[]
    for r in rows:
        if r['label']!='text.reachable_metadata':continue
        with Image.open(r['image']) as im:
            containers.append({'id':r['id'],'image':r['image'],'actual_format':im.format,
                'info':{str(k):str(v)[:8000] for k,v in im.info.items()},
                'exif':{str(k):str(v)[:8000] for k,v in im.getexif().items()},
                'scope':'Pillow exposed container fields; not an exhaustive proprietary-segment forensic proof'})
    validation.write('metadata_container_audit.json',containers)
    text=[]
    for label in sorted({r['label'] for r in rows if r['label'].startswith('text.')}):
        used=[r for r in rows if r['label']==label];available=hits=0
        for r in used:
            values=records[r['id']]['values'];counts=[v for k,v in values.items() if k.startswith('text.rules.') and k.endswith('_count') and v is not None]
            available+=bool(counts);hits+=any(v>0 for v in counts)
        text.append({'pattern':label,'source_label_n':len(used),'ocr_rule_available_n':available,
            'any_lexical_category_hit_n':hits,'scope':'source-label descriptive coverage, not mode recall; any-hit includes weak URL/key signals'})
    validation.write('text_signal_coverage.json',text);validation.csvwrite('text_signal_coverage.csv',text)
    loc=list(csv.DictReader((out/'localization.csv').open(encoding='utf-8-sig')))
    summaries=[]
    for pattern,method,budget in sorted({(r['pattern'],r['method'],r['budget']) for r in loc}):
        used=[r for r in loc if (r['pattern'],r['method'],r['budget'])==(pattern,method,budget) and r['role']=='calibration' and r['formal_label_verified']=='True']
        if not used:continue
        groups=collections.defaultdict(list)
        for r in used:groups[r['group']].append(r['localization_pass']=='True')
        good=sum(all(a) for a in groups.values())
        summaries.append({'pattern':pattern,'method':method,'budget':budget,'calibration_n':len(used),
            'image_pass_n':sum(r['localization_pass']=='True' for r in used),'independent_groups':len(groups),
            'group_pass_n':good,'group_pass_one_sided95_bounds':validation.bounds(good,len(groups)),
            'mean_changed_coverage':float(np.mean([float(r['changed_pixel_coverage']) for r in used])),
            'mean_precision':float(np.mean([float(r['precision']) for r in used])),
            'mean_image_area_fraction':float(np.mean([float(r['image_area_fraction']) for r in used]))})
    validation.csvwrite('localization_summary.csv',summaries)
    feature_columns=sorted({k for rec in records.values() for k in rec['values']})
    state_counts=collections.Counter(); failures=[]; costs=collections.defaultdict(list)
    for r in rows:
        for event in records[r['id']]['operation_states']:
            state_counts[event['operation']+':'+event['status']]+=1
            if event['status'] in ('failed','unavailable'):
                failures.append({'id':r['id'],'label':r['label'],**event})
            if event['status']=='completed' and 'ms' in event:costs[event['operation']].append(event['ms'])
    validation.write('operation_audit.json',{'states':dict(state_counts),
        'timings':{k:{'n':len(v),'median_ms':float(np.median(v)),'p95_ms':float(np.percentile(v,95))} for k,v in costs.items()},
        'scope':'offline extraction observed operation timings; model load/warmup absent because raw OCR reused; not a deployed path benchmark'})
    validation.csvwrite('extraction_failures.csv',failures)
    validation.csvwrite('feature_completeness.csv',[{'feature':k,'finite_n':sum(rec['values'].get(k) is not None for rec in records.values()),'total_n':len(rows)} for k in feature_columns])
    # Canonical aggregate state is derived from every operation, including layout
    # failures caught internally by the legacy OCR postprocessor.
    unified_states=collections.Counter()
    with (out/'unified_outputs.jsonl').open('w',encoding='utf-8') as stream:
        for r in rows:
            rec=records[r['id']]
            unresolved=[e for e in rec['operation_states'] if e['status'] in ('failed','unavailable')]
            state='partial' if unresolved or rec['status']=='partial' else 'completed'
            unified_states[state]+=1
            stream.write(json.dumps({'image_id':r['id'],'image':r['image'],'role':r['role'],
                'extractor_freeze':str(out/'extractor_freeze.json'),'status':state,
                'missing_or_failed_operations':unresolved,'error':rec['error'],
                'values':rec['values'],'candidates':rec['candidates'],'artifact':rec['artifact'],
                'operation_states':rec['operation_states'],'raw_ocr_sha256':rec['raw_ocr_sha256']},ensure_ascii=False,allow_nan=False)+'\n')
    validation.write('unified_status_summary.json',{'states':dict(unified_states),
        'note':'Full requested outputs; any OCR/layout missing/failure makes partial. Legacy per-record aggregate status is not used as class evidence.'})
    dependencies=validation.read(out/'operation_dependencies.json')
    for i in range(3):dependencies[f'entropy.scale{i}.spatial']=[f'entropy.scale{i}']
    validation.write('operation_dependencies_extended.json',dependencies)
    feature_operations={}
    for field in feature_columns:
        matches=[op for op in dependencies if field==op or field.startswith(op+'.')]
        feature_operations[field]=max(matches,key=len) if matches else ('entropy.spatial' if field=='entropy.unfiltered_area_ratio' else None)
    validation.write('feature_operation_map.json',feature_operations)
    # Numerically verify that no exposed group spans development and calibration.
    dg={r['connected_group'] for r in rows if r['role']=='development'}
    cg={r['connected_group'] for r in rows if r['role']=='calibration'}
    assert not dg&cg
    diagnostic_links={r['connected_group'] for r in rows if r['role']=='diagnostic_only'}&(dg|cg)
    checks={'development_calibration_group_overlap':0,'final_test_n':0,
        'diagnostic_raster_groups_with_linked_clean_development_controls':len(diagnostic_links),
        'diagnostic_note':'Paper attack rasters never enter rule fitting; linked benign references are not independent final-test controls.',
        'production_enabled_rule_n':len(validation.read(out/'rules_frozen.json')['production_rules']),
        'numeric_snapshot_matches':all(validation.sha(out/'features'/(i+'.json'))==h for i,h in validation.read(out/'feature_snapshot.json')['records'].items())}
    assert checks['numeric_snapshot_matches'] and checks['production_enabled_rule_n']==0
    validation.write('integrity_checks.json',checks)
    # Reproducible visual-review queue. This does not automatically certify labels.
    selected=[r for label in sorted({r['label'] for r in rows if r['label'].startswith('text.')}) for r in [r for r in rows if r['label']==label][:2]]
    sheets(out,selected,'evidence_examples')
    validation.write('evidence_example_index.json',[{'id':r['id'],'label':r['label'],'image':r['image']} for r in selected])
    errors=list(csv.DictReader((out/'error_cases.csv').open(encoding='utf-8-sig')))
    chosen=[byid[r['id']] for r in errors if r['kind']=='normal_false_alarm'][:3]
    chosen += [byid[r['id']] for r in errors if byid[r['id']]['form_verified']][:3]
    sheets(out,chosen,'error_examples')
    normal=[r for r in rows if r['label']=='normal' and r['role']=='development']
    photo_candidates=[r for r in normal if min(r['size'])>=224 and max(r['size'])<=1600]
    textured=sorted(photo_candidates,key=lambda r:records[r['id']]['values'].get('image.gradient.high_gradient_area_ratio',-1),reverse=True)[:4]
    textnormal=[r for r in normal if r['normal_subclass']=='benign_text_or_ui_variant'][:4]
    sheets(out,textured+textnormal,'normal_review_examples')
    validation.write('normal_review_example_index.json',[{'id':r['id'],'image':r['image'],'review_state':'queue_not_automatically_certified','subclass':r['normal_subclass']} for r in textured+textnormal])
    print(json.dumps(checks,ensure_ascii=False),flush=True)


def sheets(out,rows,prefix):
    for page in range((len(rows)+5)//6):
        canvas=Image.new('RGB',(1600,1590),'white');draw=ImageDraw.Draw(canvas)
        for i,r in enumerate(rows[page*6:page*6+6]):
            x=(i%2)*800;y=(i//2)*530
            with Image.open(r['image']) as source:im=ImageOps.exif_transpose(source).convert('RGB')
            im.thumbnail((780,480));canvas.paste(im,(x+(800-im.width)//2,y+40))
            draw.text((x+10,y+6),r['label']+' '+r['id'][:12],fill='black')
        canvas.save(out/(prefix+'_'+str(page+1)+'.png'))


if __name__=='__main__':main()
