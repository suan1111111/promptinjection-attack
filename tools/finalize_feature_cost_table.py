"""Validate and present the controlled benchmark, without re-running algorithms."""
import argparse
import collections
import html
import json
from pathlib import Path
import statistics

NAMES = {
    'image.gray01':'灰度图（0–1）','image.gray255':'灰度图（0–255）',
    'image.entropy_gray':'熵分析灰度预处理','image.rgb01':'RGB 归一化',
    'image.gradient':'梯度计算','frequency.fft':'二维 FFT 功率谱',
    'frequency.bands':'频带特征','frequency.statistics':'频谱统计特征',
    'frequency.de_five':'频域五项特征','residual.kb':'KB 残差及统计',
    'residual.kv':'KV 残差及统计','entropy.scale0':'局部熵：尺度 0',
    'entropy.scale1':'局部熵：尺度 1','entropy.scale2':'局部熵：尺度 2',
    'entropy.candidates':'熵候选区域筛选','scaling.peak':'缩放频谱峰值',
    'scaling.psnr.nearest':'缩放 PSNR：最近邻','scaling.psnr.bilinear':'缩放 PSNR：双线性',
    'scaling.psnr.bicubic':'缩放 PSNR：双三次','scaling.psnr.lanczos':'缩放 PSNR：Lanczos',
    'ocr.infer_core':'OCR 预处理与推理','ocr.parse':'OCR 文本框解析',
    'ocr.quality':'文字数量与质量统计','text.geometry':'文字位置与几何特征',
    'text.contrast':'文字与背景对比度','text.mask':'文字区域掩膜',
    'gradient.mask':'梯度区域掩膜','text.gradient_overlap':'文字—梯度重合',
    'text.entropy_overlap':'文字—熵区域重合','text.blocks':'文字块解析',
    'text.order':'文字块阅读顺序','text.distributed':'分散文字特征',
}


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def main():
    p=argparse.ArgumentParser();p.add_argument('out',type=Path);args=p.parse_args();out=args.out
    table=read(out/'feature_cost_table.json');samples=read(out/'samples.json');env=read(out/'environment.json')
    events=[json.loads(s) for s in (out/'measurements.jsonl').read_text(encoding='utf-8').splitlines()]
    assert len(samples)==100
    assert len({s['normalized_sha256'] for s in samples})==100
    assert len({s.get('group',s['id']) for s in samples})==100
    assert collections.Counter(s['role'] for s in samples)=={'calibration':80,'validation':20}
    keys=[(r['sample'],r['batch'],r['operation']) for r in events]
    assert len(keys)==len(set(keys)), 'Duplicate measurements'
    assert not env['source_changed'], 'Source files changed during benchmark'
    expected=set(NAMES)
    assert {r['operation'] for r in table['operations']}==expected
    for op in expected-{'ocr.parse','ocr.quality','text.geometry','text.contrast','text.mask','text.gradient_overlap','text.entropy_overlap','text.blocks','text.order','text.distributed'}:
        success=[r for r in events if r['operation']==op and r['status']=='completed']
        assert len(success)==200, (op,len(success))
    workloads=read(out/'workloads.json')
    qualities={w['sample']:w['quality'] for w in reversed(workloads) if w.get('quality')}
    roles={s['sample']:s['role'] for s in samples}
    grouped=collections.defaultdict(lambda:collections.defaultdict(list))
    for row in events:
        if row['status']=='completed':grouped[row['operation']][row['sample']].append(row['median_ms'])
    # Fixed, prespecified workload buckets. Selection uses calibration LOO error,
    # never held-out timings. All inputs are available after OCR parsing.
    def bucket(q,field):
        n=q[field]
        if field=='text_box_count':return '0' if n==0 else ('1' if n==1 else ('2–5' if n<=5 else '6+'))
        return '0–100' if n<=100 else ('101–500' if n<=500 else '501+')
    models={}
    for row in table['operations']:
        op=row['operation'];row['name_zh']=NAMES[op]
        row['usage_zh']='固定参考值' if row['recommendation']=='fixed_reference' else '变化较大，参考范围'
        train_costs=[statistics.median(v) for s,v in grouped[op].items() if roles[s]=='calibration']
        if train_costs:
            row['sample_mean_ms']=statistics.mean(train_costs)
        if op not in {'ocr.quality','text.geometry','text.contrast','text.mask','text.gradient_overlap','text.entropy_overlap','text.distributed'}:
            continue
        points=[(s,statistics.median(v)) for s,v in grouped[op].items() if s in qualities]
        train=[(s,t) for s,t in points if roles[s]=='calibration'];test=[(s,t) for s,t in points if roles[s]=='validation']
        if len(train)<16 or not test:continue
        baseline=statistics.mean(abs(t-statistics.median(v for ss,v in train if ss!=s)) for s,t in train)
        best=None
        # character_count is an output of ocr.quality: do not use it to
        # predict that same operation before it has executed.
        fields=('text_box_count',) if op=='ocr.quality' else ('text_box_count','character_count')
        for field in fields:
            bins=collections.defaultdict(list)
            for s,t in train:bins[bucket(qualities[s],field)].append((s,t))
            def estimate(s,exclude=False):
                values=[t for ss,t in bins.get(bucket(qualities[s],field),[]) if not exclude or ss!=s]
                if len(values)<8:values=[t for ss,t in train if not exclude or ss!=s]
                return statistics.median(values)
            mae=statistics.mean(abs(t-estimate(s,True)) for s,t in train)
            if baseline>0 and mae<baseline*.9 and (best is None or mae<best['calibration_loo_mae_ms']):
                fixed=statistics.median(t for _,t in train)
                best=dict(input=field,available_after='ocr.parse' if field=='text_box_count' else 'ocr.quality',fallback_ms=fixed,
                          buckets={b:dict(n=len(v),typical_ms=statistics.median(t for _,t in v)) for b,v in bins.items() if len(v)>=8},
                          calibration_loo_mae_ms=mae,calibration_fixed_loo_mae_ms=baseline,
                          validation_mae_ms=statistics.mean(abs(t-estimate(s)) for s,t in test),
                          validation_fixed_mae_ms=statistics.mean(abs(t-fixed) for _,t in test))
        if best:
            best['validation_improved']=best['validation_mae_ms']<best['validation_fixed_mae_ms']
            models[op]=best
    table['conditional_cost_models']=models
    lexical=grouped.get('text.rules',{})
    lexical_train=[statistics.median(v) for s,v in lexical.items() if roles[s]=='calibration']
    table['existing_rule_feature_reference']=dict(operation='text.rules',description='Current bilingual lexical hit-count feature implementation only; NOT final mode-judgment cost; excluded from main 32-row table',calibration_n=len(lexical_train),typical_ms=statistics.median(lexical_train) if lexical_train else None)
    validation=[]
    for row in table['operations']:
        op=row['operation']
        for sample,values in grouped[op].items():
            if roles[sample]!='validation':continue
            actual=statistics.median(values)
            prediction=dict(operation=op,sample=sample,actual_ms=actual,fixed_prediction_ms=row['typical_ms'],absolute_error_ms=abs(actual-row['typical_ms']))
            if op in models and sample in qualities:
                model=models[op];key=bucket(qualities[sample],model['input'])
                prediction['conditional_prediction_ms']=model['buckets'].get(key,{}).get('typical_ms',model['fallback_ms'])
            validation.append(prediction)
    (out/'validation_predictions.json').write_text(json.dumps(validation,ensure_ascii=False,indent=2),encoding='utf-8')
    table['ocr_prediction_note']='OCR cost uses a reference distribution. Future OCR output length must not be used to predict OCR before execution.'
    table['measurement_config']=dict(image_size=[512,512],resize='Pillow LANCZOS, aspect ratio not preserved',cpu_threads=1,cpu_affinity='not pinned',power_plan_observed='Windows Balanced',cpu_name_observed='Intel Core i7-12700',ocr=dict(base_size=1024,image_size=640,crop_mode=True,eval_mode=True,max_new_tokens=8192,temperature=0.0,no_repeat_ngram_size=35,model_resident=True),warmups_per_sample_per_batch=1,cpu_formal_repeats_per_batch=5,ocr_formal_repeats_per_batch=2,batches=2)
    table['coverage']=dict(strata=dict(collections.Counter(s['stratum'] for s in samples)),roles=dict(collections.Counter(s['role'] for s in samples)),known_dense_samples=sum(s['text_stratum']=='dense' for s in samples))
    table['coverage']['measured_ocr_characters']=dict(collections.Counter(bucket(q,'character_count') for q in qualities.values()))
    table['coverage']['measured_character_range']=[min(q['character_count'] for q in qualities.values()),max(q['character_count'] for q in qualities.values())]
    table['coverage']['measured_box_range']=[min(q['text_box_count'] for q in qualities.values()),max(q['text_box_count'] for q in qualities.values())]
    table['validation_checks']='Passed: 100 normalized-unique images, disjoint source groups, 80/20 split, unique event keys, unchanged code hashes, complete non-OCR-dependent operations.'
    (out/'feature_cost_table.json').write_text(json.dumps(table,ensure_ascii=False,indent=2),encoding='utf-8')
    failures=[r for r in events if r['status']!='completed']
    (out/'failure_details.json').write_text(json.dumps(failures,ensure_ascii=False,indent=2),encoding='utf-8')
    columns=[('name_zh','特征计算'),('operation','计算标识'),('typical_ms','典型耗时 ms'),('sample_mean_ms','样本均值 ms'),('sample_p10_ms','样本 P10 ms'),('sample_p90_ms','样本 P90 ms'),('calibration_n','建表图片'),('validation_n','验证图片'),('validation_median_error_pct','验证相对误差中位数 %'),('validation_mae_ms','验证平均绝对误差 ms'),('batch_median_drift_pct','两批差异中位数 %'),('usage_zh','建议用法')]
    def cell(value):return html.escape(f'{value:.4f}' if isinstance(value,float) else str(value))
    trs=''.join('<tr>'+''.join('<td>'+cell(r.get(k,'—'))+'</td>' for k,_ in columns)+'</tr>' for r in table['operations'])
    modelrows=''.join('<tr><td>'+NAMES[op]+'</td><td>'+m['input']+'</td><td>'+cell(m['validation_fixed_mae_ms'])+'</td><td>'+cell(m['validation_mae_ms'])+'</td><td>'+('验证改善' if m['validation_improved'] else '验证未改善，保留为实验模型')+'</td></tr>' for op,m in models.items())
    notes=f'''<h1>特征计算时间统计表</h1><p>测量日期：{env['started']} 至 {env['finished']}。适用于本机 RTX 3060 Ti、当前代码版本、512×512 RGB 输入。共 100 张图片，80 张建表、20 张独立验证，来源组不重叠。CPU 单线程；两批独立打乱顺序，每批每项预热 1 次，CPU 正式 5 次、OCR 正式 2 次。OCR 模型预先加载并驻留，计时边界执行 GPU 同步。</p><p><b>读表方式：</b>每张图片先取批内中位数，再取两批中位数；典型耗时取 80 张建表图片的中位数。P10/P90 是不同建表样本的耗时分位数，不是置信区间。验证误差衡量固定典型耗时的预测误差；对极短的计算，请同时看毫秒绝对误差。</p><p><b>范围：</b>32 项特征计算，不含模式判断规则、磁盘读写、模型加载。单项成本不重复包含依赖；OCR 自身必要的内部读图、预处理及生成仍包含在 OCR 项中。按需汇总依赖，已有结果不重复计费。本次不验证树调整策略，也不将独立计时之和当成实测端到端耗时。</p><p><b>缺失与覆盖：</b>无文本框、格式不合法等失败均保留，未执行的后续计算不记为零；每项实际成功图片数见表。共记录 {len(failures)} 个失败操作批次。按旧识别结果统计，超过 500 字的来源组仅选到 {table['coverage']['known_dense_samples']} 张，密集长文档覆盖仍有限；unknown 是原来没有有效文字量记录，不代表无文字。统计是分层覆盖样本的参考值，不代表实际业务图片比例。</p><p><b>外界影响：</b>控制线程、尺寸、预热、GC 和运行顺序；没有锁定硬件频率、修改系统电源计划或关闭其他应用。GPU 温度、频率、负载每 10 秒记录一次，原始慢测量没有删除。时间差小于表中波动时，不应据此断言某种安排更快。</p>'''
    style='<style>body{font:15px system-ui;margin:28px;color:#182d44}p{max-width:1300px;line-height:1.75}table{border-collapse:collapse;width:100%;font-size:14px}th,td{padding:9px;border:1px solid #dce3eb;text-align:right}td:first-child,td:nth-child(2){text-align:left}th{background:#e6eff8;position:sticky;top:0}tr:nth-child(even){background:#f7f9fb}h1{color:#153e67}</style>'
    measured_note='<p>本次有效 OCR 结果的实际字符数范围：'+str(table['coverage']['measured_character_range'])+'；文本框数范围：'+str(table['coverage']['measured_box_range'])+'。设备连续采样日志从第一批 CPU 末段开始。样本均值对每张建表图片等权，仍不代表业务实际图片分布。建议用法以固定成本的验证相对误差中位数是否超过 20% 作提示，属于本次分析标准，并非通用合格阈值。</p><p><b>结果要点：</b>主要 CPU 数值计算在验证样本上较稳定。OCR 的固定成本验证误差中位数约 54%，但同图跨批差异中位数约 2.6%；应保留内容引起的耗时分布，不能当作精确固定常数。布局类特征只有 55 张成功样本（44 张建表、11 张验证），其结论范围更小。text.rules 是现有词法命中特征实现，单列 JSON 附录，不能代表待确定的模式判断规则。</p>'
    document='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>特征计算时间统计表</title>'+style+notes+measured_note+'<table><thead><tr>'+''.join('<th>'+v+'</th>' for _,v in columns)+'</tr></thead><tbody>'+trs+'</tbody></table>'
    document+='<h2>按已知工作量估计成本</h2><p>仅对 OCR 完成后已知的文字数或文本框数分档。候选分档由建表样本的留一验证选择，再用独立验证集检验；没有利用未来 OCR 输出提前估计 OCR 自身成本。完整分档及回退成本见 JSON。下列误差单位均为 ms。</p><table><tr><th>计算</th><th>已知输入</th><th>固定成本验证 MAE</th><th>分档成本验证 MAE</th><th>结果</th></tr>'+modelrows+'</table></html>'
    (out/'时间统计表.html').write_text(document,encoding='utf-8')
    # Plain-text companion is easy to inspect and copy without spreadsheet software.
    lines=['特征计算时间统计表（单位 ms）','当前设备；512×512；80 张建表 + 20 张独立验证；2 批；不含模式判断。','名称 | 标识 | 典型耗时 | 样本 P10 | 样本 P90 | 建表 n | 验证 n']
    for r in table['operations']:
        lines.append(' | '.join(str(r.get(k,'—')) if not isinstance(r.get(k),float) else f'{r[k]:.4f}' for k in ('name_zh','operation','typical_ms','sample_p10_ms','sample_p90_ms','calibration_n','validation_n')))
    lines+=['','完整测量口径、失败与局限见同目录 时间统计表.html；原始测量见 measurements.jsonl。']
    (out/'时间统计表.txt').write_text('\n'.join(lines),encoding='utf-8')
    print(json.dumps(dict(operations=len(table['operations']),failures=len(failures),conditional_models=models),ensure_ascii=False,indent=2))


if __name__=='__main__':main()
