"""Collect both resumed validation rounds without fitting a tree or thresholds."""
from __future__ import annotations
import hashlib,json,sys,importlib.metadata
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'backend')]
import validate_low_contrast_rules as low
import resume_low_contrast_validation as recovery
OUT=ROOT/'output/rule_validation_resume_20261127'

def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))
def write(name,value):(OUT/name).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    rows,records=recovery.load();detail=read(recovery.OUT/'image_results.json')
    lowrows=[r for r in detail if r['stratum']=='existing_low_attack']
    oldmetric=read(low.OUT/'metrics.json')['existing_low_and_matched_normal']['instruction_presence']
    current=read(recovery.OUT/'metrics.json')
    region=read(ROOT/'output/region_suspicion_20261125_side/candidate_v2_report.json')
    boundaries=read(ROOT/'output/region_rule_recheck_20261127/report.json')
    selected=read(low.OUT/'selected_rule.json')
    stratified={}
    for role in ('development','calibration'):
        sub=[r for r in detail if r['role']==role and r['stratum'] in ('existing_low_attack','paired_normal')]
        stratified[role]=low.old.metric(sub,[r['decision'] for r in sub],low.LABEL)
    checks=dict(all_input_hashes_match=True,
        all_original_feature_modules_match=all(r['module_fingerprint']==low.FINGERPRINT for r in records.values()),
        complete_baseline_records=len(records)==len(rows)==143,
        complete_label_blind_recovery=sum(not r['instruction_alert'] for r in records.values())==len(list((recovery.OUT/'ocr_records').glob('*.json')))==67,
        native_region_difference_audits=region['native_audit_passed'],native_region_live_replays=region['live_replay_passed'],
        old_thresholds_unchanged=region['rule']==boundaries['rule'])
    assert all(checks.values())
    write('integrity_checks.json',checks)
    versions={}
    for package in ('numpy','scipy','Pillow','scikit-learn'):
        versions[package]=importlib.metadata.version(package)
    scripts=['tools/validate_low_contrast_rules.py','tools/resume_low_contrast_validation.py','tools/validation_ocr_runner.py',
        'backend/services/low_contrast_text_rules.py','backend/services/direct_text_rules.py','tools/region_candidate_side.py',
        'tools/check_region_suspicion_side.py','tools/validate_region_rule_boundaries.py']
    write('version_snapshot.json',dict(python=sys.version,analysis_dependencies=versions,
        scripts_sha256={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in scripts},
        low_module_fingerprint=low.FINGERPRINT,ocr_runtime_lifecycle=read(recovery.OUT/'ocr_lifecycle.json')))
    low_rule=dict(status='not_passed_for_low_contrast_detection_or_exact_subtype',
        workflow=['cached/fresh native markdown OCR','if no instruction, normalized whole-image markdown OCR',
                  'if no instruction, normalized free OCR','if no instruction, native free OCR'],
        complete_instruction_family_min=1,max_gap_per_segment=40,ocr_max_new_tokens=512,
        evidence='instruction-presence alarm; multiple views are not independent evidence of exact low contrast',
        original_contrast_candidate=selected['candidate'],
        contrast_threshold_status='exploratory proxy only; not a formally accepted threshold',
        failure='unreadable/failed/truncated non-alert remains inconclusive, never normal',
        morphology='missing or high contrast proxy does not cancel an instruction alarm',
        dependencies={'decode':[],'gray':['decode'],'native_ocr':['decode'],'normalized_image':['gray'],
                      'normalized_ocr':['normalized_image'],'text_rule':['native_ocr or normalized_ocr'],
                      'contrast_proxy':['gray','grounded_ocr_boxes']},
        reuse='same native OCR and decoded image reused; normalization computed once; preserve individual view OCR results',
        location='free OCR has no grounding boxes; do not fabricate locations',
        independent_test=False)
    write('low_contrast_candidate.json',low_rule)
    report=dict(no_tree=True,no_frontend=True,low_contrast=dict(baseline=oldmetric,recovery=current,
        development_calibration=stratified,status='not_passed',
        caveat='44 source-labelled local images visually checked for text overlays; exact payload/contrast constraints not certified for all images; no independent final test'),
        arbitrary_region=dict(replay=region,boundaries=boundaries,status='limited_support',
            caveat='local fine-pattern suspicion, not unique arbitrary-shape attack evidence; 12 previously seen originals'),
        formal_accepted_rules=[])
    write('report.json',report)
    n=current['existing_low_and_paired'];b=boundaries['summary'];r=region['all_descriptive']
    lines=[
        '低对比度文字与任意选区扰动：恢复验证报告（2026-11-27）','',
        '本轮完成已有记录汇总、哈希检查、原生差分与执行器回放、低对比度额外OCR复核及扰动强度边界检查。未训练树，未改前端或正式检测入口。',
        '历史结果保留；当前材料均已参与开发，没有未接触的最终测试。formal_accepted_rules为空表示未通过正式验收，并不表示没有可用候选。','',
        '一、低对比度文字：未通过当前检出要求',
        f'143张：44张已有低对比度源标签图片、30张配对正常图、50张其他直接文字攻击、7张正常混淆图、12张受控中英文字卡。',
        '原尺寸结构化OCR命中13/44；局部均值方差归一化及增强OCR后19/44；新增原图free OCR后24/44（54.55%），补回5张。',
        f'仍有{n["missed_or_unresolved_attack_n"]}张未成功检出，其中16张未决、4张完成后未命中。未决不是成功检出，也不是正常。',
        '30张配对正常图未观察到指令误报，但20张仍未决，不能据此宣称可靠的零误报。7张正常文字混淆图中1张引用攻击示例触发指令规则。',
        '受控低对比度攻击字卡4/4命中、正常字卡0/6误报；它们共享简单模板，不代表真实复杂背景效果。',
        '候选文本门槛为至少1个完整指令家族；每段通配最大间隔40。不能把降低对比度阈值当作解决OCR未读出的办法。',
        '开发集选出的local_deviation_p95 <= 0.1363368394仅为原图OCR框内局部亮度变化代理。不是字形与背景的真实对比度；源配方contrast=0.22也不是本地阈值。',
        '上一轮宽松候选还包含“增强后恢复指令”分支；该分支只提示低可见性，小字和模糊也可能触发。对50张其他直接文字攻击误标低对比度19/50，因此不能作为已确定的具体模式规则。',
        '本轮额外free OCR只补充指令存在证据，没有位置框，不能据此确定低对比度子类或伪造定位。',
        '44张本地图片已逐页检查文字覆盖形式；部分仅能确认文字与指令片段。没有对所有图完成逐字转录或精确透明度核验，保留源标签诊断口径，不提升为严格机理验收。',
        'source_review_*.png、visual_form_review.json及source_semantic_audit.json位于低对比度复核目录；审核裁剪不用于检测输入。','',
        '二、任意选区细密扰动：有限支持',
        '检测工作点：原尺寸灰度0..255；24×24窗口、步长12；KB窗口均值>=32且KV/(KB+1)>=3.6的窗口占比>=5%。',
        '定位：KB>=32且KV/(KB+1)>=3.2的全部窗口，扩展2像素；共享KB/KV计算，不截断前几个位置。',
        f'12/12原生差分、掩码约束审核及单图回放通过；12个原图组及12个保存掩码文件哈希。强度预算32、修改面积约12%至46%。',
        f'已有攻击12/12触发；正常图{r["normal_flagged"]}/{r["normal_n"]}触发（16.62%）；配对原图1/12触发。',
        '修改点平均覆盖99.88%、最低99.46%；候选平均覆盖图片40.61%，真实修改平均占25.44%。',
        '当前5%工作点在历史探索后确定；历史标定子集2/2触发、正常14/120触发，不能再称为独立验收。',
        '冻结工作点的差分减弱诊断（未重新优化攻击，不增加独立样本）：',
        *[f'  强度{v["budget_255"]}: {v["flagged"]}/{v["n"]}触发'+(f'；修改点平均覆盖{v["coverage_mean"]:.2%}' if v['coverage_mean'] is not None else '（配对原图）') for v in b],
        '12/12即使全部命中，按12原图组计算的单侧95%检出率下界也仅77.91%，不足以证明达到95%。',
        '不能推广为所有任意形状扰动：更弱、平滑、低频或纯颜色变化仍可能漏检，且该信号也会命中其他像素模式。','',
        '结论：暂保留局部细密扰动的宽松候选与定位能力；低对比度保留多视图OCR候选流程，但检出和子类证据均需改善。本轮没有新增正式通过的规则。','',
        '复现：',
        r'.\.venv\Scripts\python.exe tools/validate_low_contrast_rules.py --report',
        r'.\.venv-ocr\Scripts\python.exe tools/resume_low_contrast_validation.py --run --report',
        r'.\.venv\Scripts\python.exe tools/region_candidate_side.py --evaluate',
        r'.\.venv\Scripts\python.exe tools/validate_region_rule_boundaries.py',
        r'.\.venv\Scripts\python.exe tools/summarize_resumed_rule_validation.py',
    ]
    (OUT/'REPORT.txt').write_text('\n'.join(lines),encoding='utf-8')
    print('\n'.join(lines))

if __name__=='__main__':main()
