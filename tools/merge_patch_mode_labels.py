"""Material-only taxonomy update: placement policy is not a detection class."""
import collections
import copy
import csv
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'data/datasets/pattern_materials_v1'
DEST=ROOT/'data/datasets/pattern_materials_v2'
MAPPING={'pixel.fixed_patch':'pixel.rectangular_patch','pixel.random_patch':'pixel.rectangular_patch'}

def read(p):return json.loads(p.read_text(encoding='utf-8'))
def write(name,x):(DEST/name).write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8')
def main():
    DEST.mkdir(parents=True,exist_ok=True)
    original=read(SOURCE/'manifest.json');rows=copy.deepcopy(original)
    for r in rows:
        r['original_label']=r['label']
        if r['label'] in MAPPING:
            r['generation_placement']='fixed' if r['label']=='pixel.fixed_patch' else 'random'
            r['label']=MAPPING[r['label']]
    by_id={r['id']:r for r in rows}
    write('manifest.json',rows)
    for split in ['train','val','test']:write(split+'.json',[r for r in rows if r['split']==split])
    source_features=ROOT/'output/text_rules_v2_refresh/feature_table.csv'
    with source_features.open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f);fields=reader.fieldnames;features=list(reader)
    with (DEST/'feature_table.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
        for r in features:
            r['label']=by_id[r['id']]['label'];writer.writerow(r)
    for file,source in [('feature_schema.json',ROOT/'output/text_rules_v2_refresh/feature_schema.json'),('dependencies.json',SOURCE/'dependencies.json')]:write(file,read(source))
    cat=read(ROOT/'output/rule_evidence_audit_v2/rule_catalog.json');rules=[];merged=None
    for rule in cat['rules']:
        if rule['pattern'] in MAPPING:
            if merged is None:
                merged=copy.deepcopy(rule);merged.update(id='hypothesis:pixel.rectangular_patch',pattern='pixel.rectangular_patch',display_name='矩形补丁',former_patterns=sorted(MAPPING))
                merged['blockers']=[b for b in merged['blockers'] if 'fixed versus random' not in b]
                merged['positive_evidence_required']=[b for b in merged['positive_evidence_required'] if 'observable target taxonomy' not in b]
                merged['taxonomy_note']='Fixed/random placement is retained as generation provenance only, not a detection target or class evidence.'
                rules.append(merged)
        else:rules.append(rule)
    cat['rules']=rules;cat['taxonomy_update']={'mapping':MAPPING,'preserved':'flower patches and other shapes remain separate; no rule validation implied'}
    write('rule_catalog.json',cat)
    controls=read(ROOT/'output/rule_evidence_audit_v2/matched_controls_proposal.json')
    for item in controls:item['controls_for']=sorted({MAPPING.get(label,label) for label in item['controls_for']})
    write('matched_controls_proposal.json',controls)
    counts={s:collections.Counter(r['label'] for r in rows if r['split']==s) for s in ['train','val','test']}
    labels=sorted({r['label'] for r in rows})
    with (DEST/'class_counts.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f);writer.writerow(['class','selected','train','val','test'])
        for label in labels:writer.writerow([label,sum(c[label] for c in counts.values()),*[counts[s][label] for s in counts]])
    cost=read(SOURCE/'cost_table_train.json');refresh=read(ROOT/'output/text_rules_v2_refresh/summary.json')
    cost['text_rules_refresh']=refresh
    for field in ['model_lifecycle']:
        if isinstance(cost.get(field),str) and not Path(cost[field]).is_absolute():
            cost[field]=str(SOURCE/cost[field])
    if isinstance(cost.get('repeatability_files'),list):
        cost['repeatability_files']=[str(SOURCE/p) for p in cost['repeatability_files']]
    for op,value in refresh['costs'].items():
        cost['operations'][op]={**value,'source':'cached OCR text v2 recomputation; exclusive operation cost, not OCR acquisition'}
    write('cost_table_train.json',cost)
    spec=read(SOURCE/'training_spec.json')
    spec.pop('superseded_by',None);spec.pop('materials_note',None)
    spec.update(materials_root=str(DEST),features=str(DEST/'feature_table.csv'),schema=str(DEST/'feature_schema.json'),rule_catalog=str(DEST/'rule_catalog.json'),cost_reference=str(DEST/'cost_table_train.json'),taxonomy_mapping=MAPPING,training_enabled=False,status='rule_evidence_audit_pending')
    n=sum(counts['train'].values());spec['class_weights']={label:n/(len(labels)*counts['train'][label]) for label in labels}
    spec['forbidden']+=['generation_placement and original_label as class features']
    write('training_spec.json',spec)
    checks={'same_ids':{r['id'] for r in rows}=={r['id'] for r in original},
            'same_group_split':all((r['group'],r['split'])==(o['group'],o['split']) for r,o in zip(rows,original)),
            'rows_match_feature_table':{r['id'] for r in rows}=={r['id'] for r in features},
            'old_labels_absent':not set(MAPPING)&set(labels),'all_targets_in_train':all(counts['train'][l]>0 for l in labels)}
    for a,b in [('train','val'),('train','test'),('val','test')]:
        checks[a+'_'+b+'_groups_disjoint']=not {r['group'] for r in rows if r['split']==a}&{r['group'] for r in rows if r['split']==b}
    assert all(checks.values()),checks
    report={'mapping':MAPPING,'classes':len(labels),'attack_classes':len(labels)-1,'rows':len(rows),'split_counts':{s:sum(c.values()) for s,c in counts.items()},'rectangular_patch':{s:c['pixel.rectangular_patch'] for s,c in counts.items()},'checks':checks,'classifier_trained':False,'feature_reextraction_required_for_label_merge':False,'historical_experiments_modified':False,'feature_source':str(source_features),'test_status':'already inspected during V1 development; not a pristine final benchmark'}
    write('taxonomy_change.json',report)
    historical=read(SOURCE/'training_spec.json')
    historical['superseded_by']=str(DEST/'training_spec.json')
    historical['materials_note']='Use v2 for future work: fixed/random patch labels merged; this v1 specification remains a historical input.'
    (SOURCE/'training_spec.json').write_text(json.dumps(historical,ensure_ascii=False,indent=2),encoding='utf-8')
    (DEST/'README.txt').write_text('当前后续材料：pattern_materials_v2\n\n固定/随机位置补丁合并为 pixel.rectangular_patch（矩形补丁）。原生成策略保存在 manifest.original_label / generation_placement，仅为来源属性，不用于分类。\n保留全部787张、原图分组及552/120/115划分，不重新采样，不重新训练。花形补丁不合并。\n特征采用已经重算的中英文v2文字表；失败与缺失仍保留。规则目录仅更新类别，不赋予任何未验证线索新的判定权限。原材料与V1模型/指标保留历史含义，不直接把旧指标冒充合并后的指标。\n',encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
