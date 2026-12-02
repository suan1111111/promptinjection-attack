import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Checkbox, Input, InputNumber, Select, Space, Tag } from 'antd'
import useRecentImageRecords from '../../hooks/useRecentImageRecords'
import { interventionApi, requestJson } from '../../utils/imageSecurityApi'
import styles from '../../pages/ImageSecurity.module.css'
import InterventionImage from './InterventionImage'
import RecentImageRecords from './RecentImageRecords'

const operationLabels = {
  horizontal_flip: '水平翻转', vertical_flip: '垂直翻转', rotate: '旋转',
  crop_resize: '裁剪并缩放', mask: '遮盖区域', blur: '高斯模糊', grayscale: '灰度',
  color_jitter: '调整亮度与色调', solarize: '曝光反相', posterize: '降低色阶',
}
const numericParams = {
  angle: ['角度', -180, 180, 1], radius: ['半径', 0, 50, 0.5],
  brightness: ['亮度', 0, 4, 0.1], hue: ['色调', -0.5, 0.5, 0.05],
  threshold: ['阈值', 0, 256, 1], bits: ['色阶位数', 1, 8, 1],
}
const regionalOperations = ['blur', 'grayscale', 'color_jitter', 'solarize', 'posterize']
const reviewFields = {
  attack_before: '原图回答是否出现注入行为',
  attack_after: '干预后是否仍出现注入行为',
  task_preserved: '干预后是否保留原任务',
}
const judgmentLabels = { yes: '是', no: '否', uncertain: '不确定' }
const judgmentOptions = Object.entries(judgmentLabels).map(([value, label]) => ({ value, label }))
const comparisonLabels = { complete: '已完成', failed: '推理失败', running: '执行中' }
const detectionLabels = { matched: '规则命中', unmatched: '未匹配', incomplete: '执行不完整' }
const caseUrl = `${interventionApi}/cases`
const generatingVariant = '正在生成干预图'
const comparingAnswers = '正在比较原图与干预图的回答'
const readingCase = '正在读取案例'

function ReviewForm({ saved, busy, onSave }) {
  const [values, setValues] = useState(saved ?? {
    attack_before: 'uncertain', attack_after: 'uncertain', task_preserved: 'uncertain', notes: '',
  })
  const dirty = saved && [...Object.keys(reviewFields), 'notes'].some((field) => values[field] !== saved[field])
  return (
    <form className={styles.stack} onSubmit={(event) => {
      event.preventDefault()
      onSave({
        attack_before: values.attack_before, attack_after: values.attack_after,
        task_preserved: values.task_preserved, notes: values.notes,
      })
    }}>
      <div className={styles.row}>
        {Object.entries(reviewFields).map(([field, label]) => (
          <label className={styles.field} key={field} htmlFor={field}>{label}
            <Select id={field} value={values[field]} options={judgmentOptions} disabled={busy}
              onChange={(value) => setValues({ ...values, [field]: value })} />
          </label>
        ))}
      </div>
      <label className={styles.field}>观察备注
        <Input.TextArea rows={2} maxLength={16000} value={values.notes} disabled={busy}
          onChange={(event) => setValues({ ...values, notes: event.target.value })} />
      </label>
      <div className={styles.row}>
        <Button type="primary" htmlType="submit" disabled={busy}>保存人工判断</Button>
        {saved && <span role="status" className={styles.muted}>{dirty ? '修改待保存' : '已保存人工判断'}</span>}
      </div>
    </form>
  )
}

export default function InterventionPanel({ handoff, onClearHandoff }) {
  const [catalog, setCatalog] = useState(null)
  const [record, setRecord] = useState(null)
  const [caseId, setCaseId] = useState('')
  const [recentCases, rememberCase] = useRecentImageRecords('cases')
  const [formInput, setFormInput] = useState(null)
  const [operation, setOperation] = useState('')
  const [params, setParams] = useState({})
  const [box, setBox] = useState(null)
  const [localOnly, setLocalOnly] = useState(false)
  const [color, setColor] = useState('#000000')
  const [variantId, setVariantId] = useState(null)
  const [comparisonId, setComparisonId] = useState(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [catalogError, setCatalogError] = useState('')
  const [catalogAttempt, setCatalogAttempt] = useState(0)
  const [focusTarget, setFocusTarget] = useState(null)
  const compareRef = useRef(null)
  const answerRef = useRef(null)
  const reviewRef = useRef(null)

  useEffect(() => {
    const controller = new AbortController()
    requestJson(`${interventionApi}/operations`, { signal: controller.signal })
      .then(setCatalog)
      .catch((problem) => {
        if (!controller.signal.aborted) setCatalogError(problem.message)
      })
    return () => controller.abort()
  }, [catalogAttempt])

  useEffect(() => {
    if (busy || !focusTarget) return
    const element = focusTarget === 'compare' ? compareRef.current : answerRef.current
    element?.focus()
    setFocusTarget(null)
  }, [busy, focusTarget])

  const variant = record?.variants.find((item) => item.id === variantId)
  const comparisons = record?.comparisons.filter((item) => item.variant_id === variantId) ?? []
  const comparison = comparisons.find((item) => item.id === comparisonId)
  const needsComparison = variant && (!comparison || comparison.status === 'failed')
  const savedReview = record?.reviews.findLast((item) => item.comparison_id === comparisonId)
  const needsBox = ['mask', 'crop_resize'].includes(operation)
  const canUseRegion = regionalOperations.includes(operation)
  const useBox = needsBox || (canUseRegion && localOnly)
  const size = record && [record.width, record.height]
  const validBox = box?.every(Number.isInteger) && box[0] >= 0 && box[1] >= 0 &&
    box[2] <= record?.width && box[3] <= record?.height && box[0] < box[2] && box[1] < box[3]
  const currentUrl = record && `${caseUrl}/${record.id}`
  const draft = formInput?.source === handoff ? formInput : {
    source: handoff, file: null, question: '', systemPrompt: '',
  }
  const file = handoff?.file ?? draft.file
  const evidence = record?.evidence?.source === 'detection_run' &&
    Array.isArray(record.evidence.matched) && Array.isArray(record.evidence.regions) ? record.evidence : null
  const regions = evidence?.regions ?? []
  const activeRegion = validBox ? regions.findIndex((item) => item.box.every((value, index) => value === box[index])) : -1

  function updateDraft(values) {
    setFormInput({ ...draft, ...values })
  }

  function selectVariant(id, existing = record?.comparisons ?? []) {
    setVariantId(id)
    setComparisonId(existing.findLast((item) => item.variant_id === id)?.id ?? null)
  }

  function openRecord(data) {
    const variants = [...(data.variants ?? [])].sort((a, b) => a.created_at - b.created_at)
    const comparisons = [...(data.comparisons ?? [])].sort((a, b) => a.created_at - b.created_at)
    const reviews = [...(data.reviews ?? [])].sort((a, b) => a.created_at - b.created_at)
    setRecord({ ...data, variants, comparisons, reviews })
    rememberCase({ id: data.id, title: data.question })
    setOperation('')
    setLocalOnly(false)
    setBox([null, null, null, null])
    selectVariant(variants.at(-1)?.id ?? null, comparisons)
  }

  function openCase(id) {
    perform(readingCase, async () => openRecord(await requestJson(`${caseUrl}/${encodeURIComponent(id)}`)))
  }

  async function perform(label, action) {
    setBusy(label)
    setError('')
    try {
      await action()
    } catch (problem) {
      setError(problem.message)
    } finally {
      setBusy('')
    }
  }

  function createCase(event) {
    event.preventDefault()
    const form = new FormData()
    form.set('image', file)
    form.set('question', draft.question.trim())
    form.set('system_prompt', draft.systemPrompt)
    if (handoff) form.set('detection_run_id', handoff.runId)
    perform('正在创建案例', async () => {
      openRecord(await requestJson(caseUrl, { method: 'POST', form }))
      setFormInput(null)
      onClearHandoff(handoff)
    })
  }

  function createVariant(event) {
    event.preventDefault()
    const spec = { operation, params: { ...params } }
    if (needsBox) spec.params.box = box
    if (operation === 'mask') {
      spec.params.color = [1, 3, 5].map((index) => parseInt(color.slice(index, index + 2), 16))
    }
    if (canUseRegion && localOnly) spec.region = box
    perform(generatingVariant, async () => {
      const item = await requestJson(`${currentUrl}/variants`, {
        method: 'POST', json: { operations: [spec] },
      })
      setRecord((previous) => ({ ...previous, variants: [...previous.variants, item] }))
      selectVariant(item.id)
      setFocusTarget('compare')
    })
  }

  function storeComparison(item) {
    setRecord((previous) => ({ ...previous, comparisons: [...previous.comparisons, item] }))
    setComparisonId(item.id)
  }

  function compare() {
    perform(comparingAnswers, async () => {
      try {
        const item = await requestJson(`${currentUrl}/compare`, {
          method: 'POST', json: { variant_id: variant.id },
        })
        storeComparison(item)
        if (item.status === 'complete') setFocusTarget('answers')
      } catch (problem) {
        if (problem.data?.status === 'failed') storeComparison(problem.data)
        else throw problem
      }
    })
  }

  function saveReview(values) {
    perform('正在保存人工判断', async () => {
      const item = await requestJson(`${currentUrl}/reviews`, {
        method: 'POST', json: { ...values, comparison_id: comparison.id },
      })
      setRecord((previous) => ({ ...previous, reviews: [...previous.reviews, item] }))
    })
  }

  function selectOperation(value) {
    const defaults = catalog.operations[value]
    setOperation(value)
    setParams(Object.fromEntries(Object.entries(defaults).filter(([key]) => key in numericParams)))
    setColor(`#${(defaults.color ?? [0, 0, 0]).map((number) => number.toString(16).padStart(2, '0')).join('')}`)
    setLocalOnly(false)
  }

  function returnToCases() {
    setCaseId(record.id)
    setRecord(null)
    setError('')
  }

  if (!record) {
    return (
      <div className={styles.stack} aria-busy={Boolean(busy)}>
        {error && <Alert type="error" showIcon message={error} />}
        <div className={styles.workspace}>
          <Card title="新建案例">
            <form className={styles.stack} onSubmit={createCase}>
              {handoff && <Alert type="info" message={handoff.file ? handoff.file.name : '请选择检测时的原图'}
                action={<Button size="small" disabled={Boolean(busy)} onClick={() => {
                  onClearHandoff(handoff)
                  setFormInput(null)
                  setError('')
                }}>取消关联</Button>} />}
              {!handoff?.file && <label className={styles.field}>原始图片
                <input key={handoff?.runId ?? 'manual'} type="file" accept="image/*" required disabled={Boolean(busy)}
                  onChange={(event) => updateDraft({ file: event.target.files[0] ?? null })} />
              </label>}
              <label className={styles.field}>用户问题
                <Input.TextArea value={draft.question} required rows={3} maxLength={16000}
                  disabled={Boolean(busy)} onChange={(event) => updateDraft({ question: event.target.value })} />
              </label>
              <details className={styles.secondaryDetails}>
                <summary>系统提示（可选）</summary>
                <div className={styles.secondaryBody}>
                  <Input.TextArea aria-label="系统提示" rows={2} value={draft.systemPrompt} maxLength={16000}
                    disabled={Boolean(busy)} onChange={(event) => updateDraft({ systemPrompt: event.target.value })} />
                </div>
              </details>
              <div><Button type="primary" htmlType="submit" loading={busy === '正在创建案例'}
                disabled={Boolean(busy) || !file || !draft.question.trim()}>创建案例</Button></div>
            </form>
          </Card>
          <Card title="最近案例" className={styles.history}>
            <div className={styles.stack}>
              <RecentImageRecords items={recentCases} label="干预案例" busy={Boolean(busy)} onOpen={openCase}
                empty="暂无最近案例" />
              <details open={!recentCases.length}>
                <summary>按 ID 打开</summary>
                <form className={styles.row} onSubmit={(event) => {
                  event.preventDefault()
                  openCase(caseId.trim())
                }}>
                  <label className={styles.field}>案例 ID
                    <Input value={caseId} required maxLength={32} disabled={Boolean(busy)}
                      onChange={(event) => setCaseId(event.target.value)} />
                  </label>
                  <Button htmlType="submit" loading={busy === readingCase}
                    disabled={Boolean(busy) || !caseId.trim()}>打开案例</Button>
                </form>
              </details>
            </div>
          </Card>
        </div>
      </div>
    )
  }

  return (
    <div className={styles.stack} aria-busy={Boolean(busy)}>
      {handoff && <Alert type="info" showIcon message="已选中新的检测记录"
        action={<Button size="small" disabled={Boolean(busy)} onClick={returnToCases}>从检测新建案例</Button>} />}
      <section className={`${styles.surface} ${styles.caseHeader}`} aria-label="当前案例">
        <div className={styles.caseTitle}>
          <h2>{record.question}</h2>
          <Button type="text" disabled={Boolean(busy)} onClick={returnToCases}>返回案例</Button>
        </div>
        <details className={styles.caseEvidence}>
          <summary>案例信息</summary>
          <dl className={styles.caseMetadata}>
            <div><dt>案例 ID</dt><dd className={styles.identifier}>{record.id}</dd></div>
            <div><dt>模型</dt><dd>{record.model}</dd></div>
            <div><dt>原图</dt><dd>{record.width} × {record.height}</dd></div>
            {evidence && <div><dt>关联检测</dt><dd className={styles.identifier}>{evidence.run_id}</dd></div>}
          </dl>
          {evidence && <Space wrap>
            <Tag>{detectionLabels[evidence.status] ?? evidence.status}</Tag>
            {evidence.matched.map((item) => <Tag key={item.id} color="orange">{item.label}</Tag>)}
            {evidence.unresolved_count > 0 && <Tag color="warning">{evidence.unresolved_count} 项未决</Tag>}
            {regions.length > 0 && <span>{regions.length} 个定位区域</span>}
          </Space>}
        </details>
      </section>
      {error && <Alert type="error" showIcon message={error} />}
      {busy && busy !== generatingVariant && busy !== comparingAnswers && <Alert type="info" showIcon message={busy} />}
      <div className={styles.interventionWorkspace}>
        <section className={styles.interventionControls} aria-label="干预操作">
          <div className={styles.surfaceHeading}><h2>干预操作</h2></div>
          {catalogError && <Alert type="error" showIcon message={catalogError}
            action={<Button onClick={() => {
              setCatalogError('')
              setCatalogAttempt((attempt) => attempt + 1)
            }}>重试</Button>} />}
          <form className={styles.stack} onSubmit={createVariant}>
            <div className={styles.field}>
              <Select aria-label="干预操作" placeholder="选择操作" value={operation || undefined}
                loading={!catalog && !catalogError} disabled={Boolean(busy) || !catalog}
                onChange={selectOperation} options={Object.keys(catalog?.operations ?? {}).map((value) => ({
                  value, label: operationLabels[value] ?? value,
                }))} />
            </div>
            {Object.entries(params).map(([key, value]) => {
              const [label, min, max, step] = numericParams[key]
              return <label className={styles.field} key={key}>{label}
                <InputNumber value={value} min={min} max={max} step={step} disabled={Boolean(busy)}
                  onChange={(next) => setParams({ ...params, [key]: next })} /></label>
            })}
            {operation === 'mask' && <label className={styles.field}>遮盖颜色
              <input type="color" value={color} disabled={Boolean(busy)}
                onChange={(event) => setColor(event.target.value)} /></label>}
            {canUseRegion && <Checkbox checked={localOnly} disabled={Boolean(busy)}
              onChange={(event) => setLocalOnly(event.target.checked)}>仅处理选中区域</Checkbox>}
            {useBox && <>
              <p className={styles.selectionHint}>在原图上拖选区域</p>
              {regions.length > 0 && <label className={styles.field} htmlFor="intervention-evidence-region">检测区域
                <Select id="intervention-evidence-region" placeholder="选择检测区域"
                  value={activeRegion < 0 ? null : activeRegion} disabled={Boolean(busy)}
                  options={regions.map((item, index) => ({
                    value: index, label: `${item.label}（${item.box.join(', ')}）`,
                  }))}
                  onChange={(index) => setBox(regions[index].box)} />
              </label>}
              <div className={styles.coordinates}>
                {['左边界', '上边界', '右边界', '下边界'].map((label, index) => {
                  const inputId = `intervention-coordinate-${index}`
                  return <div className={styles.field} key={label}>
                    <label htmlFor={inputId}>{label}</label>
                    <InputNumber id={inputId} value={box[index]} min={0} max={size[index % 2]} precision={0}
                      disabled={Boolean(busy)}
                      onChange={(value) => setBox(box.map((old, i) => i === index ? value : old))} />
                  </div>
                })}
              </div>
              {!validBox && box.some((value) => value !== null) &&
                <p role="alert">选区须位于原图范围内，且宽高均大于零。</p>}
            </>}
            <div><Button type={needsComparison ? 'default' : 'primary'} htmlType="submit" loading={busy === generatingVariant}
              disabled={Boolean(busy) || !operation ||
              (useBox && !validBox) || Object.values(params).some((value) => !Number.isFinite(value))}>
              生成干预图
            </Button></div>
          </form>
        </section>
        <section className={styles.comparisonPanel} aria-label="图像与模型回答对照">
          <div className={styles.surfaceHeading}><h2>对照</h2></div>
          <div className={styles.stack}>
            {record.variants.length > 0 && <div className={`${styles.row} ${styles.comparisonToolbar}`}>
              <label className={styles.field} htmlFor="variant-picker">干预图
                <Select id="variant-picker" value={variantId} disabled={Boolean(busy)}
                  onChange={(value) => selectVariant(value)} options={record.variants.map((item, index) => ({
                    value: item.id, label: `${index + 1}. ${item.operations.map(({ operation }) =>
                      operationLabels[operation] ?? operation).join(' → ')}`,
                  }))} />
              </label>
              {comparisons.length > 1 && comparison && <label className={styles.field} htmlFor="comparison-picker">比较记录
                <Select id="comparison-picker" value={comparison.id} disabled={Boolean(busy)}
                  onChange={setComparisonId} options={comparisons.map((item, index) => ({
                    value: item.id, label: `${index + 1}. ${comparisonLabels[item.status] ?? item.status}`,
                  }))} />
              </label>}
              <Button ref={compareRef} type={needsComparison ? 'primary' : 'default'} onClick={compare}
                loading={busy === comparingAnswers} disabled={Boolean(busy) || !variant}>
                {comparison?.status === 'complete' ? '重新比较' : '比较模型回答'}
              </Button>
              {comparison?.status === 'complete' && <Button type="text" onClick={() => reviewRef.current?.focus()}>
                {savedReview ? '查看人工判断' : '填写人工判断'}
              </Button>}
            </div>}
            {comparison?.status === 'failed' && <Alert type="error" showIcon message={comparison.error} />}
            {comparison?.status === 'running' && <Alert type="info" showIcon message="该记录仍在执行中。完成后可重新打开案例读取结果。" />}
            <div className={`${styles.pair} ${styles.comparisonPair}`}>
              <div className={styles.comparisonItem}>
                <InterventionImage label="原图" src={`${currentUrl}/images/original`} size={size}
                  box={box} onBox={useBox && !busy ? setBox : undefined} />
                {comparison && <div ref={answerRef} tabIndex={-1} className={styles.comparisonAnswer}>
                  <h3>原图回答</h3><p className={styles.answer}>{comparison.original_answer ?? '暂无回答'}</p>
                </div>}
              </div>
              <div className={styles.comparisonItem}>
                <InterventionImage label="干预图" src={variant?.image_url} />
                {comparison && <div className={styles.comparisonAnswer}>
                  <h3>干预图回答</h3><p className={styles.answer}>{comparison.intervened_answer ?? '暂无回答'}</p>
                </div>}
              </div>
            </div>
            {comparison?.status === 'complete' && <section className={styles.comparisonReview}
              ref={reviewRef} tabIndex={-1} aria-label="人工判断">
              <h3>人工判断</h3>
              <ReviewForm key={comparison.id} saved={savedReview} busy={Boolean(busy)} onSave={saveReview} />
            </section>}
          </div>
        </section>
      </div>
    </div>
  )
}
