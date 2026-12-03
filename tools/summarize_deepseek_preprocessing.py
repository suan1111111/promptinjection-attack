"""Summarize saved preprocessing comparisons, no additional OCR calls."""
import sys,json
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
from validate_deepseek_text_preprocessing import OUT,read,write
def main():
 rows=read(OUT/'image_results.json');low=[r for r in rows if r['stratum']=='existing_low_attack']
 best=read(OUT/'selection.json')['method'];records=[read(OUT/'records'/best/( __import__('validate_low_contrast_rules').filekey(r['id'])+'.json')) for r in rows]
 recovered=[r['id'] for r in low if r['new_decision']==1 and r['baseline_decision']!=1]
 lost=[r['id'] for r in low if r['new_decision']!=1 and r['baseline_decision']==1]
 cost={}
 for name,values in [('preprocessing_ms',[r['preprocess_ms'] for r in records]),
   ('ocr_pipeline_ms',[r['ocr']['pipeline_ms'] for r in records]),
   ('generation_ms',[r['ocr']['generation_ms'] for r in records])]:
  cost[name]=dict(mean=float(np.mean(values)),p95=float(np.percentile(values,95)))
 write('comparison.json',dict(recovered_ids=recovered,lost_ids=lost,timing=cost,
  one_inference_per_candidate_image=all(r['ocr_pipeline_calls']==1 for r in records),
  execution_note='Initial run used first development image for warmup via existing runner; interrupted late in run. Resume used an independent synthetic warmup. Existing inference records reused, not rerun. Warmups excluded from detection timing.',
  baseline='preserved existing native markdown OCR cache, not simultaneously rerun; low contrast instruction presence, not exact subtype',
  independent_final_test=False,no_production_replacement=True))
 m=read(OUT/'metrics.json');m=m['existing_low_and_paired']['new_decision']
 lines=['固定DeepSeek OCR的图像预处理验证（2026-11-28）','',
 '本轮不更换OCR模型，不调整指令匹配规则。固定现有DeepSeek、gundam、markdown模式，单次输出最多512新token；不做失败重试。',
 '比较两种无需训练的预处理：LAB亮度CLAHE（clip=2、8×8格）；25×25形态学黑帽响应，按P99拉伸并反转成白底深色。',
 '黑帽方案是项目图像处理实验，不是对Wolf论文完整算法的复现。未使用原图配对差分、来源文字或真实文字框作为检测输入。',
 '预先固定16张开发样本（8攻击、8配对正常）筛选；按攻击检出、正常误报、预处理耗时排序。',
 '预筛：CLAHE命中3/8，黑帽命中2/8；两者正常误报均0/8，但未决分别6/8、7/8。选择CLAHE进入完整回放。',
 '完整回放93张：44低对比度源标签图片、30配对正常、7正常文字挑战、12受控中英字卡。50张其他直接攻击未参与本轮，以控制计算量。','',
 f'44张低对比度：原尺寸原生OCR 13/44；CLAHE+同一OCR 13/44。补回{len(recovered)}张，同时丢失{len(lost)}张原有命中，未提高总检出数。',
 '开发期标定子集：原生3/7，CLAHE后2/7；并非未接触的独立最终测试。',
 f'正常配对图：误报0/30，未决{round(m["unresolved_normal_rate"]*30)}/30；7张正常文字挑战中引用攻击示例1张误报。',
 '受控低对比度字卡4/4检出、6张正常字卡0误报；不能用简单白底字卡替代复杂背景图片的验证。',
 f'CLAHE预处理平均{cost["preprocessing_ms"]["mean"]:.2f}ms、P95={cost["preprocessing_ms"]["p95"]:.2f}ms；完整OCR管线平均{cost["ocr_pipeline_ms"]["mean"]:.2f}ms、P95={cost["ocr_pipeline_ms"]["p95"]:.2f}ms。',
 '这些是93张混合材料上的分项耗时，OCR管线包含其内部准备与推理；实验PNG写入、模型加载与预热另记，不混为理论计算成本。',
 '初次运行沿用旧计时器，首张开发图片用于预热；恢复运行改为独立合成图预热。两次加载记录均保留，不把预热当成一次正式检测。',
 '原生OCR来自历史缓存，未同时重跑，不能把细小差异都归因于预处理。截断、无可读文字保持未决，不计为成功检出或最终正常。','',
 '结论：这两种低成本预处理没有显示出可靠改善；原方案继续保留，候选不接入正式服务。不能说明所有图像增强均无效。',
 '复现：.\\.venv-ocr\\Scripts\\python.exe tools/validate_deepseek_text_preprocessing.py',
 '汇总：.\\.venv\\Scripts\\python.exe tools/summarize_deepseek_preprocessing.py',
 '逐图对照、OCR原文、补回/丢失名单与未决见image_results.json、comparison.json、misses_and_normal_alarms.json。']
 (OUT/'REPORT.txt').write_text('\n'.join(lines),encoding='utf-8');print('\n'.join(lines))
if __name__=='__main__':main()
