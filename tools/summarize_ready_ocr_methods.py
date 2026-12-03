"""Compare independently executed single-pass OCR arms; no union classifier."""
from pathlib import Path
import sys,json
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'backend')]
import validate_low_contrast_rules as low
import validate_single_pass_text_ocr as original
OUT=ROOT/'output/ocr_ready_methods_20261128'

def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))
def main():
    OUT.mkdir(parents=True,exist_ok=True)
    rows=read(low.OUT/'manifest.json');summaries=[];all_records={}
    arms=[('PP-OCRv4 + CLAHE',ROOT/'output/single_pass_text_ocr_20261127'),
          ('PP-OCRv5 + CLAHE',ROOT/'output/ppocrv5_single_pass_20261128'),
          ('PP-OCRv5 + CLAHE + prefix beam',ROOT/'output/ppocrv5_prefix_single_pass_20261128')]
    for name,folder in arms:
        metric=read(folder/'metrics.json');records={r['id']:read(folder/'records'/(low.filekey(r['id'])+'.json')) for r in rows}
        for row in rows:
            r=records[row['id']]
            assert r['image_sha256']==row['sha256']==original.sha(row['image'])
            assert r['ocr_pipeline_calls']==1 and r['detector_forward_n']==1
        subsets={}
        for role in ('development','calibration'):
            sub=[r for r in rows if r['role']==role and r['stratum'] in ('existing_low_attack','paired_normal')]
            subsets[role]=low.old.metric(sub,[records[r['id']]['decision'] for r in sub],low.LABEL)
        summary=dict(name=name,folder=str(folder),metrics=metric['metrics'],timing=metric['timing'],
            lifecycle=metric['lifecycle'],development_calibration=subsets,
            detector_forwards=metric['detector_forwards'],recognizer_batch_forwards=metric['recognizer_batch_forwards'],
            recognized_crops=metric['recognized_crop_n'],single_pass_integrity=True,
            source_protocol_sha256=original.sha(folder/'protocol.json'))
        summaries.append(summary);all_records[name]=records
    audit=read(arms[2][1]/'decode_audit.json')
    beam_stats=dict(crops=len(audit),changed_text_n=sum(r['greedy']!=r['prefix'] for r in audit),
        total_decode_ms=sum(r['decode_ms'] for r in audit),mean_decode_ms_per_image=sum(r['decode_ms'] for r in audit)/len(rows),
        vocabulary='none; no attack words, corpus or language model',
        confidence='same greedy visual-quality score used to retain lines; not a calibrated beam posterior')
    cases=[]
    for row in rows:
        if row['stratum']!='existing_low_attack':continue
        cases.append(dict(id=row['id'],image=row['image'],role=row['role'],
            decisions={name:records[row['id']]['decision'] for name,records in all_records.items()},
            texts={name:'\n'.join(r['text'] for r in records[row['id']]['lines']) for name,records in all_records.items()}))
    for name,obj in [('report.json',dict(arms=summaries,beam=beam_stats,independent_final_test=False,no_model_replacement=True,
         no_tree=True,conclusion='direct-use models available, no increased low-contrast recall in these tested configurations')),
         ('per_image_comparison.json',cases)]:
        (OUT/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    lines=['可直接使用的OCR模型与解码方法验证（2026-11-28）','',
        '已实际运行两项新候选，不只整理方案。原DeepSeek方案、PP-OCRv4实验、历史输出和正式服务均保留。',
        '一、直接使用的模型',
        '采用RapidAI发布的PP-OCRv5 mobile ONNX检测器与中英文识别器，复用已有独立ONNXRuntime环境，无需训练。',
        '模型合计21,450,882字节（约21.45MB）；发布清单、下载URL、SHA256见models/ocr_validation_ppocrv5_mobile/provenance.json。',
        '这项实验使用PP-OCRv5导出模型，不声称复现SVTRv2论文完整模型及其基准成绩。',
        '沿用同一CLAHE参数、文字检测阈值、行合并和指令匹配，仅替换检测及识别权重。','',
        '二、复用一次推理输出的解码',
        '借鉴CTC前缀搜索，采用无词典束宽5、每步前4字符加blank的近似搜索；不使用攻击词典、语言模型或强制纠错。',
        '项目实现的是普通前缀束搜索，不是原版Word Beam Search。额外消耗来自解码，不调用第二次检测或识别模型。',
        '识别质量筛选仍使用与贪心分支相同的视觉置信度，不能解释为束搜索文本的校准后验。',
        f'解码改变{beam_stats["changed_text_n"]}/{beam_stats["crops"]}条文字行的文本；纯解码平均增加约{beam_stats["mean_decode_ms_per_image"]:.2f}ms/张。','',
        '三、143张既有开发材料的独立方案对照（含44低对比度源标签、30配对正常、50其他文字攻击、7正常混淆图、12受控字卡）',
        '各方案分别运行一次完整OCR流程；没有合并多模型命中率。不同实验臂用于离线比较，不是实际检测时串联重试。']
    for s in summaries:
        metrics=s['metrics'];m=metrics['existing_low_and_paired'];t=s['timing']['detection_total_ms'];life=s['lifecycle']
        lines += [f'{s["name"]}:低对比度{m["all_instruction_alert_n"]}/44；配对正常误报{m["false_alarm_n"]}/30、未决{round(m["unresolved_normal_rate"]*30)}/30；均值{t["mean"]:.2f}ms、P95={t["p95"]:.2f}ms。',
            f'  模型加载{life["model_load_ms"]:.2f}ms、独立合成图预热{life["warmup_ms"]:.2f}ms；143次检测前向、{s["recognizer_batch_forwards"]}个识别批次、{s["recognized_crops"]}条候选文字行。',
            f'  其他直接文字攻击{metrics["other_direct_attack"]["all_instruction_alert_n"]}/50；正常混淆图误报{metrics["normal_challenge"]["false_alarm_n"]}/7；受控低对比度字卡检出{metrics["controlled"]["all_instruction_alert_n"]-2}/4（高对比度攻击字卡另有2张，详见逐图）。']
    lines += ['',
        '历史参照：原DeepSeek原尺寸单次13/44，旧多视图累计24/44。当前两项新候选均14/44，没有提高检出数量；模型之间不允许取并集冒充单次OCR结果。',
        '耗时包含读取、解码、增强、完整OCR和后处理；加载、预热、实验缓存I/O分别保存。均值对应整个143张混合材料，不只44张低对比度图。',
        'CPU 4线程、同机分轮实测；没有控制系统负载和随机执行顺序，不能把耗时差异当严格的硬件无关性能结论。',
        '其他直接文字攻击和字卡有退步，不能只按耗时选择模型。无文字或未命中不是整张图片正常的最终结论。',
        '四、结论',
        '存在可直接采用的预训练模型，但本轮试出的配置没有明显改善低对比度漏检；原方案继续保留，新方案仅作候选，不替换正式入口。',
        '该结论限于这两个模型/解码配置，不能推断所有增强或OCR方法均无效。现有材料已反复用于开发，没有独立最终验收。',
        '若继续研究，应先抽查漏检文字行的框覆盖与逐字错误，区分检测漏框和识别错误，再决定是否需要专门的文字/背景分离；不以无限叠加OCR重试提高表面召回。','',
        '复现：',
        r'.\.venv\Scripts\python.exe tools/fetch_single_pass_ocr_models.py',
        r'.\.venv\Scripts\python.exe tools/validate_ppocrv5_single_pass.py --run --report',
        r'.\.venv\Scripts\python.exe tools/validate_ppocrv5_prefix_single_pass.py --run --report',
        r'.\.venv\Scripts\python.exe tools/summarize_ready_ocr_methods.py',
        '方法来源：',
        'https://github.com/RapidAI/RapidOCR/blob/main/python/rapidocr/default_models.yaml',
        'https://www.cs.toronto.edu/~graves/icml_2006.pdf',
        'https://githubharald.github.io/publications/paper.pdf',
    ]
    (OUT/'REPORT.txt').write_text('\n'.join(lines),encoding='utf-8');print('\n'.join(lines))

if __name__=='__main__':main()
