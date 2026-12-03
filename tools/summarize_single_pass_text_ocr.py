"""Compare saved independent OCR arms; no inference and no model union."""
import json,sys
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'backend')]
import validate_single_pass_text_ocr as new
import validate_low_contrast_rules as old

def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))
def main():
    rows=read(old.OUT/'manifest.json');rs={r['id']:read(new.OUT/'records'/(old.filekey(r['id'])+'.json')) for r in rows}
    history={r['id']:read(old.OUT/'records'/(old.filekey(r['id'])+'.json')) for r in rows}
    recovered={r['id']:r for r in read(ROOT/'output/low_contrast_recovery_20261127/image_results.json')}
    for row in rows:assert new.sha(row['image'])==row['sha256']==rs[row['id']]['image_sha256']
    low=[r for r in rows if r['stratum']=='existing_low_attack'];normal=[r for r in rows if r['stratum']=='paired_normal']
    baseline_hits=sum(old.signal(history[r['id']]['stages'][0]['data'])[0]>0 for r in low)
    new_hits=sum(rs[r['id']]['decision']==1 for r in low)
    new_only=[r['id'] for r in low if rs[r['id']]['decision']==1 and recovered[r['id']]['decision']!=1]
    old_only=[r['id'] for r in low if rs[r['id']]['decision']!=1 and recovered[r['id']]['decision']==1]
    per_role={}
    for role in ('development','calibration'):
        sub=[r for r in rows if r['role']==role and r['stratum'] in ('existing_low_attack','paired_normal')]
        per_role[role]=old.old.metric(sub,[rs[r['id']]['decision'] for r in sub],old.LABEL)
    m=read(new.OUT/'metrics.json');timing=m['timing'];checks=dict(images_sha256_match=True,
        exactly_one_pipeline_and_detector_per_image=all(r['ocr_pipeline_calls']==1 and r['detector_forward_n']==1 for r in rs.values()),
        no_classifier_execution=new.CONFIG['use_angle_classifier'] is False,record_n=len(rs),
        recognizer_batches=m['recognizer_batch_forwards'],recognized_crops=m['recognized_crop_n'])
    assert checks['exactly_one_pipeline_and_detector_per_image']
    sources=[r for r in rows if r['stratum']=='other_direct_attack']
    direct_hits=sum(rs[r['id']]['decision']==1 for r in sources)
    summary=dict(original_native_single_hit_n=baseline_hits,new_single_hit_n=new_hits,low_n=len(low),
        previous_multi_view_hit_n=sum(recovered[r['id']]['decision']==1 for r in low),
        new_only_vs_old_multi_ids=new_only,old_multi_only_ids=old_only,
        development_calibration=per_role,integrity=checks,
        recommendation='keep old; new single-pass configuration not accepted as replacement',
        limitations=['Only one enhanced RapidOCR configuration tested; not a claim that all lightweight OCR fails.',
            'OCR engine, enhancement and paragraph assembly changed together; cannot attribute gain to CLAHE alone.',
            'No independent final test; instruction detection does not establish exact low-contrast subtype.',
            'One full OCR pipeline is not one neural forward: one detector plus recognition batches, with each crop once.',
            'Old cached primary OCR lacks comparable per-image latency for this full cohort; do not claim a measured speedup factor.',
            'No-read/no-match is not a final whole-image benign verdict.'])
    new.write(new.OUT/'comparison.json',summary)
    new.write(new.OUT/'integrity_checks.json',checks)
    lines=['单次轻量OCR低对比度文字对照（2026-11-27）','',
        '原方案、缓存与历史报告全部保留；实验没有替换正式OCR服务。新依赖仅位于.rule_validation_deps/rapidocr_single。',
        '新方案：一次LAB亮度CLAHE增强（clip=2、8×8格），一次PP-OCRv4文字检测，各文字行一次CTC识别，关闭方向分类与多视图重试。',
        '实现为RapidOCR-ONNXRuntime 1.4.4内置中英文PP-OCRv4模型，不是PP-OCRv5。CPU执行，4线程。',
        '文字匹配沿用完整指令规则，>=1指令家族；相邻文字行按几何关系组段，不拼接远处或分栏文字；不根据源标签补全OCR。','',
        f'同一批44张低对比度源标签图片：原生DeepSeek单次{baseline_hits}/44，新方案单次{new_hits}/44，旧多视图累计24/44。三者单独计分，未合并结果。',
        f'新方案相对旧多视图补回{len(new_only)}张，但漏掉旧多视图命中的{len(old_only)}张；互补不等于新方案可以替换旧方案。',
        f'30张配对正常图：误报{sum(rs[r["id"]]["decision"]==1 for r in normal)}/30、无可读文字未决{sum(rs[r["id"]]["decision"]==-1 for r in normal)}/30。',
        f'50张其他直接文字攻击：指令命中{direct_hits}/50；7张正常文字混淆图1张引用攻击示例触发。受控低对比度字卡4/4命中、正常字卡0/6误报。',
        f'新方案低对比度未命中{44-new_hits}张，其中1张无可读文字。其余包含错字、漏行、空格缺失及未成功匹配；完成识别不代表可靠读出了全部文字。','',
        f'143张实际检测时间（含读取、解码、增强、OCR、后处理，不含加载、预热、实验缓存写入）：均值{timing["detection_total_ms"]["mean"]:.2f}ms，中位数{timing["detection_total_ms"]["median"]:.2f}ms，P95={timing["detection_total_ms"]["p95"]:.2f}ms。',
        f'增强平均{timing["enhancement_ms"]["mean"]:.2f}ms；检测模型推理平均{timing["detector_inference_ms"]["mean"]:.2f}ms，识别模型推理平均{timing["recognizer_inference_ms"]["mean"]:.2f}ms。',
        f'模型加载{m["lifecycle"]["model_load_ms"]:.2f}ms，独立合成图预热{m["lifecycle"]["warmup_ms"]:.2f}ms，分别记录。',
        f'调用审核：143张对应143次OCR流程和143次检测前向；识别模型共{m["recognizer_batch_forwards"]}个批次、{m["recognized_crop_n"]}条候选文字行。识别批次是分批处理不同文字行，不是换视图重复OCR。',
        '没有为每条文字行设置重复识别；没有在失败后调用DeepSeek；识别成本随文字行数量增长，当前P95只适用于这批样本。',
        '本轮旧原生OCR缓存缺少全样本可比耗时，不能宣称实测提速倍数。','',
        '结论：计算成本较低，但这组配置未解决低对比度漏检，保留为实验候选，不替换原方案。没有训练树、没有做前端。',
        '也不能把增强恢复、普通文字存在或低对比度代理值当作具体攻击证据。','',
        '复现：.\\.venv\\Scripts\\python.exe tools/validate_single_pass_text_ocr.py --run --report',
        '汇总：.\\.venv\\Scripts\\python.exe tools/summarize_single_pass_text_ocr.py',
        '结果：metrics.json、comparison.json、image_results.json、misses_and_normal_alerts.json、records/、cache_io/、lifecycle.json。']
    (new.OUT/'REPORT.txt').write_text('\n'.join(lines),encoding='utf-8')
    print('\n'.join(lines))

if __name__=='__main__':main()
