import { useEffect, useRef, useState } from 'react'
import { CloseOutlined, CodeOutlined, FolderOpenOutlined, HistoryOutlined, LeftOutlined, RightOutlined, SettingOutlined, SwapOutlined } from '@ant-design/icons'
import { Alert, Button, Checkbox, Drawer, Input, Select, Space, Spin, Tag, Tree } from 'antd'
import useRecentImageRecords from '../../hooks/useRecentImageRecords'
import { detectionApi, requestJson } from '../../utils/imageSecurityApi'
import { fileMatchesSample, ocrEvidenceRows, selectedEvidence } from '../../utils/detectionEvidence'
import styles from '../../pages/ImageSecurity.module.css'
import DetectionEvidenceImage, { PendingDetectionImage } from './DetectionEvidenceImage'
import RecentImageRecords from './RecentImageRecords'
import TreeOrderEditor from './TreeOrderEditor'

const statuses = {
  matched: ['orange', '命中'], unmatched: ['default', '未匹配'],
  incomplete: ['warning', '执行不完整'], visited: ['blue', '已进入'],
  completed: ['green', '已计算'], skipped: ['default', '已跳过'],
  blocked: ['warning', '依赖缺失'], failed: ['error', '计算失败'],
  unresolved: ['warning', '未决'],
  no_ocr_text: ['warning', '未读到文字'],
}
const operators = { gt: '>', gte: '≥', lt: '<', lte: '≤', eq: '=' }
const nodeTypes = { group: '分组', compute: '计算', pattern: '模式判断' }
const registryStatuses = {
  selected_for_current_experiments: '用于当前实验',
  conditional_experimental_threshold: '实验阈值有适用条件',
  exploratory_limited_support_not_frozen: '探索性规则',
  retained_for_current_experiments: '保留作实验验证',
  limited_support_not_formally_passed: '现有证据有限，尚未通过正式验证',
}
const availabilityLabels = { pending: '待接入', partial: '部分接入',
  input_required: '需补充输入', reference_check: '口径待对照' }
const validationScopes = {
  'exploratory replay on previously inspected material': '用已检查过的样本做探索性回放',
  'Previously inspected samples': '已检查过的样本',
  'report.json': '已有实验报告',
  'Existing DeepSeek OCR replay on previously viewed source-labelled samples': '用 DeepSeek OCR 回放已检查且标注来源的样本',
  'Previously inspected samples from four source groups': '来自四组来源的已检查样本',
  'Previously used project samples; all target codes decoded successfully': '已使用过的样本，目标二维码均成功解码',
}
const runningDetection = '正在检测，首次加载 OCR 可能需要等待'
const readingScaling = '正在读取两张图的 OCR'
const ocrEngineLabels = { deepseek: 'DeepSeek OCR', 'pp-ocrv6-small': 'PP-OCRv6-small' }
const defaultOcrEngine = 'deepseek'
const ocrEngineOptions = Object.entries(ocrEngineLabels).map(([value, label]) => ({ value, label }))

function Status({ value, compact = false }) {
  if (!value) return null
  const [color, label] = statuses[value] ?? ['default', value]
  if (compact) {
    const emphasize = ['matched', 'unresolved', 'failed', 'blocked', 'no_ocr_text'].includes(value)
    return <span className={styles.treeStatus} data-tone={color} title={label}>
      <span className={styles.statusDot} aria-hidden="true" />
      <span className={emphasize ? undefined : styles.visuallyHidden}>{label}</span>
    </span>
  }
  return <Tag color={color}>{label}</Tag>
}

function nodeLabel(node, catalog) {
  return node.label ?? catalog.get(node.operation)?.label ?? (node.type === 'group' ? '开始检测' : node.id)
}

function displayNote(note) {
  // Saved runs can still include the earlier wording.
  return note?.replaceAll('待与学长的实验提取结果对照', '测量口径待验证')
    .replaceAll('待与学长的回放实现对照', '该判断仍需通过回放验证')
}

function NodeDetails({ node, record, catalog, ocr, ocrRows, evidence, activeBox, onBoxSelect }) {
  const operation = catalog.get(node.operation)
  const conditions = record?.evidence ?? node.rule?.conditions
  const dependencies = record?.reads ?? node.reads ?? operation?.dependencies
  const observations = Object.entries(record?.observations ?? {})
  const metrics = observations.filter(([, value]) => value === null || typeof value !== 'object')
  const structured = observations.filter(([, value]) => value !== null && typeof value === 'object')
  const reason = displayNote(record?.reason)
  const availabilityNote = displayNote(node.availability_note)
  const status = ocr && !ocr.text.trim() ? 'no_ocr_text' : record?.status
  const summaryNote = reason || availabilityNote
  return (
    <div className={styles.stack}>
      {status && <div><Status value={status} /></div>}
      {summaryNote && <p className={styles.nodeReason}>{summaryNote}</p>}
      {ocr?.text.trim() && (
        <div className={styles.ocrReadout}>
          {ocrRows.length > 0 && <ol className={styles.ocrRows} aria-label="OCR 文字框">
            {ocrRows.map(({ key, text }, index) => (
              <li key={key}>
                <button type="button" data-ocr-box={key} aria-pressed={activeBox === key} onClick={() => onBoxSelect(key)}>
                  <span className={styles.ocrIndex}>{index + 1}</span>
                  <span>{text || '查看文字框'}</span>
                </button>
              </li>
            ))}
          </ol>}
          <details open={!ocrRows.length}>
            <summary>完整识别文本</summary>
            <pre className={styles.observations}>{ocr.text}</pre>
          </details>
        </div>
      )}
      {record?.blocked_by?.length > 0 && <p>缺少结果 {record.blocked_by.join('、')}</p>}
      {record?.error && <Alert type="error" showIcon message={record.error.message} />}
      <details className={styles.secondaryDetails}>
        <summary>技术详情</summary>
        <div className={styles.secondaryBody}>
          <dl className={styles.metrics}>
            <div><dt>节点类型</dt><dd>{nodeTypes[node.type]}</dd></div>
            {node.registry_status && <div><dt>规则状态</dt><dd>{registryStatuses[node.registry_status] ?? node.registry_status}</dd></div>}
            {node.validation_status && <div><dt>验证状态</dt><dd>{registryStatuses[node.validation_status] ?? node.validation_status}</dd></div>}
            {node.validation_scope && <div><dt>验证范围</dt><dd>{validationScopes[node.validation_scope] ?? node.validation_scope}</dd></div>}
            {availabilityLabels[node.availability] && <div><dt>规则接入</dt><dd>{availabilityLabels[node.availability]}</dd></div>}
            {record && <div><dt>执行耗时</dt><dd>第 {record.sequence} 步 · {record.elapsed_ms.toFixed(1)} ms{record.reused ? ' · 复用' : ''}</dd></div>}
          </dl>
          {reason && availabilityNote && availabilityNote !== reason && <p>{availabilityNote}</p>}
          {dependencies?.length > 0 && <p>依赖 {dependencies.map((id) => catalog.get(id)?.label ?? id).join('、')}</p>}
          {conditions && (
            <div>
              <p>{node.rule?.combine === 'any' ? '满足任一条件' : '满足全部条件'}</p>
              <ul className={styles.detail}>
                {conditions.map((condition, index) => (
                  <li key={index}>
                    <code>{condition.operation}.{condition.field} {operators[condition.operator]} {condition.value}</code>
                    {'passed' in condition && <span> · 实测 {condition.actual ?? '缺失'} · {
                      condition.passed === null ? '未知' : condition.passed ? '满足' : '未满足'
                    }</span>}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {metrics.length > 0 && <dl className={styles.metrics}>
            {metrics.map(([label, value]) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{typeof value === 'boolean' ? value ? '是' : '否' : value ?? '缺失'}</dd>
              </div>
            ))}
          </dl>}
          {node.operation && <p>计算标识 <code>{node.operation}</code></p>}
          {evidence.boxes.length > 0 && <div>
            <strong>{evidence.label}</strong>
            <pre className={styles.observations}>{evidence.boxes.map((box) => box.join(', ')).join('\n')}</pre>
          </div>}
          {structured.map(([label, value]) => (
            <div key={label}>
              <strong>{label}</strong>
              <pre className={styles.observations}>{JSON.stringify(value, null, 2)}</pre>
            </div>
          ))}
        </div>
      </details>
    </div>
  )
}

function ReadoutCards({ pair }) {
  return (
    <div className={styles.pair}>
      {[['原图', pair.native], ['下游视图', pair.downstream]].map(([label, view]) => (
        <section key={label} className={styles.readoutSheet} aria-label={`${label} OCR`}>
          <header><strong>{label}</strong><span>{view.image_size.join(' × ')}</span></header>
          <pre className={styles.observations}>{view.text.trim() || '未识别到文字'}</pre>
        </section>
      ))}
    </div>
  )
}

export default function DetectionTreePanel({ onHandoff }) {
  const [definition, setDefinition] = useState(null)
  const [treePlan, setTreePlan] = useState(null)
  const [editingOrder, setEditingOrder] = useState(false)
  const [catalog, setCatalog] = useState(null)
  const [ocrEngine, setOcrEngine] = useState(defaultOcrEngine)
  const [loadError, setLoadError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [run, setRun] = useState(null)
  const [selected, setSelected] = useState(null)
  const [expanded, setExpanded] = useState(null)
  const [activeBox, setActiveBox] = useState(null)
  const [file, setFile] = useState(null)
  const [downstreamFile, setDownstreamFile] = useState(null)
  const [readoutPair, setReadoutPair] = useState(null)
  const [readoutsConfirmed, setReadoutsConfirmed] = useState(false)
  const [runImage, setRunImage] = useState(null)
  const [ruleInputs, setRuleInputs] = useState('')
  const [runId, setRunId] = useState('')
  const [historyOpen, setHistoryOpen] = useState(false)
  const [historyError, setHistoryError] = useState('')
  const [recentRuns, rememberRun] = useRecentImageRecords('runs')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const advancedRef = useRef(null)
  const scalingRef = useRef(null)
  const ruleInputsRef = useRef(null)
  const imageRef = useRef(null)
  const treeRef = useRef(null)
  const detailsRef = useRef(null)
  const fileInputRef = useRef(null)

  useEffect(() => {
    const controller = new AbortController()
    const get = (path) => requestJson(detectionApi + path, { signal: controller.signal })
    Promise.all([get('/trees/experimental'), get('/capabilities')])
      .then(([tree, capabilities]) => {
        setDefinition(tree)
        setCatalog(new Map(capabilities.operations.map((item) => [item.id, item])))
      })
      .catch((problem) => {
        if (!controller.signal.aborted) setLoadError(problem.message)
      })
    return () => controller.abort()
  }, [attempt])

  const tree = run?.tree ?? treePlan?.tree ?? definition
  const selectedId = selected ?? tree?.root_id
  const records = new Map(run?.records.map((record) => [record.node_id, record]))
  const nodes = new Map(tree?.nodes.map((node) => [node.id, node]))
  const completion = tree?.completion_operations?.map((operation, index) => ({
    id: `completion:${index}`, type: 'compute', operation, children: [],
  })) ?? []
  const selectedNode = nodes.get(selectedId) ?? completion.find(({ id }) => id === selectedId)
  const selectedRecord = records.get(selectedId)
  const ocr = run?.results?.['ocr.structured']
  const selectedOcr = selectedNode?.operation === 'ocr.structured' && selectedRecord?.status === 'completed' ? ocr : null
  const ocrRows = selectedOcr?.text.trim() ? ocrEvidenceRows(selectedOcr) : []
  const currentBox = activeBox ?? ocrRows[0]?.key
  const runOcrLabel = ocrEngineLabels[run?.ocr_engine] ?? ocr?.source
  const evidence = selectedEvidence(run, selectedNode, selectedRecord)
  const original = run ? (runImage?.id === run.run_id ? runImage.file : null) : file
  const resultName = original?.name || recentRuns.find((item) => item.id === run?.run_id)?.title
  const pendingFile = !run || original !== file ? file : null
  const branchKeys = tree?.nodes.filter((node) => node.children?.length).map((node) => node.id) ?? []
  const unresolvedNodes = (run?.unresolved_patterns ?? run?.records.filter((record) => record.status === 'unresolved')
    .map((record) => record.node_id) ?? []).map((id) => nodes.get(id)).filter(Boolean)
  const inputSections = {
    'text.scaling_revealed_text': { label: '补充双图 OCR', ref: scalingRef },
    'pixel.local_patch': { label: '补充边界测量', ref: ruleInputsRef },
  }

  function selectResultNode(id) {
    setSelected(id)
    setActiveBox(null)
  }

  function visitPanel(ref) {
    ref.current?.focus({ preventScroll: true })
    ref.current?.scrollIntoView({ block: 'start' })
  }

  function selectBoxFromImage(key) {
    setActiveBox(key)
    const row = detailsRef.current?.querySelector(`[data-ocr-box="${key}"]`)
    const list = row?.closest('ol')
    if (!list) return
    const itemBounds = row.getBoundingClientRect()
    const listBounds = list.getBoundingClientRect()
    if (itemBounds.top < listBounds.top) list.scrollTop += itemBounds.top - listBounds.top
    else if (itemBounds.bottom > listBounds.bottom) list.scrollTop += itemBounds.bottom - listBounds.bottom
  }

  function jumpToNode(id) {
    const expandedKeys = new Set(expanded ?? branchKeys)
    let parent = tree.nodes.find((node) => node.children?.includes(id))
    while (parent) {
      expandedKeys.add(parent.id)
      parent = tree.nodes.find((node) => node.children?.includes(parent.id))
    }
    setExpanded(Array.from(expandedKeys))
    setEditingOrder(false)
    selectResultNode(id)
    requestAnimationFrame(() => detailsRef.current?.focus())
  }

  function openInput(section) {
    advancedRef.current.open = true
    section.current.open = true
    section.current.querySelector('summary')?.focus()
  }

  function treeEntry(node) {
    const record = records.get(node.id)
    const status = record?.status === 'completed' && node.operation === 'ocr.structured' && ocr && !ocr.text.trim()
      ? 'no_ocr_text'
      : record?.status
    return {
      key: node.id,
      title: <span className={styles.treeTitle}>
        <span>{nodeLabel(node, catalog)}</span><Status value={status} compact />
      </span>,
      children: (node.children ?? []).map((id) => treeEntry(nodes.get(id))),
    }
  }

  async function showRun(label, action, sourceFile = null) {
    setBusy(label)
    const setRequestError = sourceFile ? setError : setHistoryError
    setRequestError('')
    try {
      const report = await action()
      setRun(report)
      setEditingOrder(false)
      setRunImage((previous) => sourceFile
        ? { id: report.run_id, file: sourceFile }
        : previous?.id === report.run_id ? previous : null)
      setRunId(report.run_id)
      rememberRun({ id: report.run_id, title: sourceFile?.name, detail: statuses[report.status]?.[1] })
      if (!sourceFile) setHistoryOpen(false)
      setExpanded(null)
      selectResultNode(report.records[0]?.node_id ?? report.tree.root_id)
    } catch (problem) {
      setRequestError(problem.message)
    } finally {
      setBusy('')
    }
  }

  function openRun(id) {
    showRun('正在读取运行记录', () => requestJson(`${detectionApi}/tree-runs/${encodeURIComponent(id)}`))
  }

  async function attachOriginal(selectedFile) {
    setBusy('正在核对历史运行的原图')
    setError('')
    try {
      if (!await fileMatchesSample(selectedFile, run.sample_id)) {
        throw new Error('该图片与这次运行的原文件不一致，请选择当时上传的图片。')
      }
      setRunImage({ id: run.run_id, file: selectedFile })
      rememberRun({ id: run.run_id, title: selectedFile.name })
    } catch (problem) {
      setError(problem.message)
    } finally {
      setBusy('')
    }
  }

  function clearReadouts() {
    setReadoutPair(null)
    setReadoutsConfirmed(false)
  }

  function selectOcrEngine(engine) {
    setOcrEngine(engine)
    setError('')
    clearReadouts()
  }

  function selectUpload(nextFile) {
    setFile(nextFile)
    setError('')
    clearReadouts()
  }

  function clearUpload() {
    const input = fileInputRef.current
    input.value = ''
    input.focus()
    selectUpload(null)
  }

  async function readScalingViews() {
    const form = new FormData()
    form.set('file', file)
    form.set('downstream_file', downstreamFile)
    form.set('ocr_engine', ocrEngine)
    setBusy(readingScaling)
    setError('')
    clearReadouts()
    try {
      setReadoutPair(await requestJson(`${detectionApi}/scaling-readouts`, { method: 'POST', form }))
    } catch (problem) {
      setError(problem.message)
    } finally {
      setBusy('')
    }
  }

  function startRun(event) {
    event.preventDefault()
    const form = new FormData()
    form.set('file', file)
    form.set('ocr_engine', ocrEngine)
    if (treePlan) form.set('tree', JSON.stringify(treePlan.tree))
    else form.set('strategy', definition.strategy_id)
    let inputs = {}
    if (ruleInputs.trim()) {
      try {
        inputs = JSON.parse(ruleInputs)
        if (!inputs || typeof inputs !== 'object' || Array.isArray(inputs)) throw new Error()
      } catch {
        setError('补充规则输入须使用有效的 JSON 对象。')
        return
      }
    }
    if (readoutPair) {
      if ('scaling' in inputs) {
        setError('双图 OCR 与 JSON 中的 scaling 只能使用其中一种。')
        return
      }
      const { native, downstream } = readoutPair
      form.set('ocr_input', native.raw)
      form.set('format', native.format)
      inputs.scaling = {
        native_text: native.text,
        downstream_text: downstream.text,
        native_reliable: readoutsConfirmed,
        downstream_reliable: readoutsConfirmed,
        comparable: readoutsConfirmed,
        transform_verified: readoutsConfirmed,
        views: {
          native: { sample_id: native.sample_id, image_size: native.image_size },
          downstream: { sample_id: downstream.sample_id, image_size: downstream.image_size },
        },
      }
    }
    if (Object.keys(inputs).length) form.set('rule_inputs', JSON.stringify(inputs))
    showRun(runningDetection, () =>
      requestJson(`${detectionApi}/tree-runs`, { method: 'POST', form }), file)
  }

  if (loadError) return <Alert type="error" showIcon message={loadError}
    action={<Button onClick={() => {
      setLoadError('')
      setAttempt((count) => count + 1)
    }}>重试</Button>} />
  if (!tree || !catalog) return <Spin aria-label="加载检测树" />

  return (
    <div className={styles.stack} aria-busy={Boolean(busy)}>
      <section className={`${styles.surface} ${styles.uploadPanel}`} aria-label="运行实验判定树">
        <form className={styles.uploadForm} onSubmit={startRun}>
          <div className={styles.commandRow}>
            <label className={styles.filePicker} data-disabled={Boolean(busy)}>
              <input ref={fileInputRef} type="file" accept="image/*" aria-label="待检测图片" className={styles.visuallyHidden}
                required disabled={Boolean(busy)}
                onChange={(event) => selectUpload(event.target.files[0] ?? null)} />
              <FolderOpenOutlined aria-hidden="true" />
              {file ? '更换图片' : '选择图片'}
            </label>
            {pendingFile && <div className={styles.uploadFile}>
              {run ? <PendingDetectionImage file={pendingFile} /> :
                <span className={styles.uploadName}>{pendingFile.name}</span>}
              <Button type="text" size="small" icon={<CloseOutlined />} title="清除待检测图片"
                aria-label="清除待检测图片" disabled={Boolean(busy)} onClick={clearUpload} />
            </div>}
            <div className={styles.ocrChooser}>
              <label htmlFor="detection-ocr-engine">OCR</label>
              <Select id="detection-ocr-engine" value={ocrEngine} disabled={Boolean(busy)}
                options={ocrEngineOptions} onChange={selectOcrEngine} />
            </div>
            <div className={styles.commandActions}>
              <Button type="text" icon={<HistoryOutlined />} aria-label="历史运行" disabled={Boolean(busy)}
                onClick={() => setHistoryOpen(true)}>历史</Button>
              <Button type="primary" htmlType="submit" loading={busy === runningDetection}
                title={busy === runningDetection ? runningDetection : undefined}
                disabled={Boolean(busy) || !file}>{busy === runningDetection ? '正在检测' : '运行检测'}</Button>
            </div>
          </div>
          <details ref={advancedRef} className={styles.advancedInputs}>
            <summary><SettingOutlined aria-hidden="true" />高级输入<RightOutlined className={styles.disclosureArrow} aria-hidden="true" /></summary>
            <div className={styles.advancedItems}>
              <details ref={scalingRef} className={styles.advancedItem}>
                <summary>
                  <SwapOutlined className={styles.advancedIcon} aria-hidden="true" />
                  <span className={styles.advancedTitle}>缩放显字 · 双图 OCR</span>
                  {readoutPair && <span className={styles.advancedTag} data-confirmed={readoutsConfirmed}>
                    {readoutsConfirmed ? '已确认' : '待确认'}
                  </span>}
                  <RightOutlined className={styles.disclosureArrow} aria-hidden="true" />
                </summary>
                <div className={styles.advancedContent}>
                  <div className={styles.row}>
                    <label className={styles.field}>实际下游视图
                      <input type="file" accept="image/*" disabled={Boolean(busy)}
                        onChange={(event) => {
                          setDownstreamFile(event.target.files[0] ?? null)
                          clearReadouts()
                        }} />
                    </label>
                    <Button htmlType="button" loading={busy === readingScaling}
                      disabled={Boolean(busy) || !file || !downstreamFile} onClick={readScalingViews}>
                      读取两张图的 OCR
                    </Button>
                    {readoutPair && <Button type="text" htmlType="button" disabled={Boolean(busy)}
                      onClick={clearReadouts}>清除结果</Button>}
                  </div>
                  {readoutPair && <>
                    <ReadoutCards pair={readoutPair} />
                    <Checkbox checked={readoutsConfirmed} disabled={Boolean(busy)}
                      onChange={(event) => setReadoutsConfirmed(event.target.checked)}>
                      下游图来自实际变换，两份 OCR 可靠且可比较
                    </Checkbox>
                  </>}
                </div>
              </details>
              <details ref={ruleInputsRef} className={styles.advancedItem}>
                <summary>
                  <CodeOutlined className={styles.advancedIcon} aria-hidden="true" />
                  <span className={styles.advancedTitle}>研究输入 JSON</span>
                  <span className={styles.advancedTag}>可选</span>
                  <RightOutlined className={styles.disclosureArrow} aria-hidden="true" />
                </summary>
                <div className={styles.advancedContent}>
                  <Input.TextArea aria-label="研究输入 JSON" className={styles.researchInput} spellCheck={false}
                    value={ruleInputs} rows={4} disabled={Boolean(busy)}
                    placeholder="例如已提取的贴片 RGB 边界测量"
                    onChange={(event) => setRuleInputs(event.target.value)} />
                </div>
              </details>
            </div>
          </details>
        </form>
      </section>
      {error && <Alert type="error" showIcon message={error} />}
      {busy && busy !== runningDetection && busy !== readingScaling && !historyOpen && <Alert type="info" showIcon message={busy} />}
      {run && <section className={`${styles.surface} ${styles.runSummary}`} aria-label="检测结果">
        <div className={styles.summaryIdentity}>
          <div className={styles.summaryTitle}>
            <h2>检测结果</h2>
            <Status value={run.status} />
            {run.demo && <Tag>历史演示记录</Tag>}
          </div>
          {resultName && <p className={styles.runFile}>{resultName}</p>}
          <div className={styles.runFindings}>
            {(run.matched_patterns ?? [run.matched_pattern]).filter(Boolean).map((id) => (
              <Button key={id} type="link" size="small" onClick={() => jumpToNode(id)}>{nodeLabel(nodes.get(id), catalog)}</Button>
            ))}
          </div>
        </div>
        <div className={styles.summaryActions}>
          <Space.Compact>
            <Button icon={<LeftOutlined />} title="上一步" aria-label="上一步"
              disabled={!selectedRecord || selectedRecord.sequence === 1}
              onClick={() => selectResultNode(run.records[selectedRecord.sequence - 2].node_id)} />
            <Button icon={<RightOutlined />} title="下一步" aria-label="下一步"
              disabled={!selectedRecord || selectedRecord.sequence >= run.records.length}
              onClick={() => selectResultNode(run.records[selectedRecord.sequence].node_id)} />
          </Space.Compact>
          <Button disabled={Boolean(busy)} onClick={() => onHandoff({
            runId: run.run_id, file: original,
          })}>用于干预验证</Button>
        </div>
        <div className={styles.summaryDisclosures} key={run.run_id}>
          {unresolvedNodes.length > 0 && <details className={styles.unresolved}>
            <summary>{unresolvedNodes.length} 项未决</summary>
            {unresolvedNodes.some((node) => inputSections[node.id]) && (!file || file !== original) &&
              <p className={styles.inputReminder}>补充输入将用于待检测图片。要复核这条记录，请选择当时的原图。</p>}
            <ul className={styles.unresolvedList}>
              {unresolvedNodes.map((node) => {
                const section = inputSections[node.id]
                const reason = displayNote(records.get(node.id)?.reason || node.availability_note)
                return (
                  <li key={node.id}>
                    <Button type="link" size="small" onClick={() => jumpToNode(node.id)}>{nodeLabel(node, catalog)}</Button>
                    {reason && <p className={styles.muted}>{reason}</p>}
                    {section && <Button size="small" disabled={Boolean(busy)} onClick={() => openInput(section.ref)}>
                      {section.label}
                    </Button>}
                  </li>
                )
              })}
            </ul>
          </details>}
          <details>
            <summary>运行信息</summary>
            <p className={`${styles.identifier} ${styles.runId}`}>运行 ID {run.run_id}</p>
            {runOcrLabel && <p className={styles.muted}>OCR {runOcrLabel}{run.ocr_input_source === 'provided' ? ' · 复用输入' : ''}</p>}
            {run.has_errors && <p className={styles.muted}>部分计算失败或受阻</p>}
          </details>
        </div>
      </section>}
      <div className={styles.analysisGrid}>
        <nav className={styles.workspaceNav} aria-label="分析工作区">
          <Button type="text" size="small" onClick={() => visitPanel(imageRef)}>原图</Button>
          <Button type="text" size="small" onClick={() => visitPanel(treeRef)}>检测顺序</Button>
          <Button type="text" size="small" disabled={!selectedNode} onClick={() => visitPanel(detailsRef)}>判定详情</Button>
        </nav>
        <section ref={treeRef} tabIndex={-1} className={styles.analysisTree} aria-label="检测顺序">
          <div className={styles.surfaceHeading}>
            <h2>{editingOrder ? '下次检测顺序' : '检测顺序'}</h2>
            <Button size="small" type="text" disabled={Boolean(busy)} onClick={() => setEditingOrder(!editingOrder)}>
              {editingOrder ? (run ? '查看本次记录' : '完成调整') : (run ? '调整下次顺序' : '调整顺序')}
            </Button>
          </div>
          {treePlan && <p className={styles.planName}>
            {run && !editingOrder ? '下次使用 ' : ''}{treePlan.name ?? '自定义顺序'}{treePlan.dirty ? ' · 未保存' : ''}
          </p>}
          <div hidden={editingOrder}>
            <Tree key={run?.run_id ?? 'initial'} blockNode className={styles.tree}
              expandedKeys={expanded ?? branchKeys} onExpand={setExpanded}
              selectedKeys={[selectedId]} onSelect={([id]) => { if (id) selectResultNode(id) }}
              treeData={[treeEntry(nodes.get(tree.root_id)), ...completion.map(treeEntry)]} />
          </div>
          <div hidden={!editingOrder}>
            <TreeOrderEditor definition={definition} plan={treePlan} onPlan={setTreePlan}
              catalog={catalog} labelNode={(node) => nodeLabel(node, catalog)} busy={busy} onBusy={setBusy} />
          </div>
        </section>
        <DetectionEvidenceImage file={original} run={run} size={ocr?.image_size} evidence={evidence}
          onAttach={attachOriginal} busy={Boolean(busy)} panelRef={imageRef} activeBox={currentBox} ocrRows={ocrRows}
          onBoxSelect={selectBoxFromImage} />
        {selectedNode && <section ref={detailsRef} tabIndex={-1}
          className={styles.analysisDetails} aria-label="判定详情">
          <div className={styles.surfaceHeading}><h2>{nodeLabel(selectedNode, catalog)}</h2></div>
          <NodeDetails node={selectedNode} record={selectedRecord} catalog={catalog} evidence={evidence}
            ocr={selectedOcr} ocrRows={ocrRows} activeBox={currentBox} onBoxSelect={(key) => {
              setActiveBox(key)
              if (original) imageRef.current?.scrollIntoView({ block: 'nearest' })
            }} />
        </section>}
      </div>
      <Drawer title="历史运行" open={historyOpen} width="min(420px, 100vw)"
        rootClassName={styles.imageOverlay} className={styles.history}
        onClose={() => setHistoryOpen(false)}>
        <div className={styles.stack}>
          {historyError && <Alert type="error" showIcon message={historyError} />}
          <RecentImageRecords items={recentRuns} label="检测运行" busy={Boolean(busy)} onOpen={openRun}
            empty="暂无最近运行" />
          <details open={!recentRuns.length}>
            <summary>按 ID 打开</summary>
            <form className={styles.row} onSubmit={(event) => {
              event.preventDefault()
              openRun(runId.trim())
            }}>
              <label className={styles.field}>运行 ID
                <Input value={runId} maxLength={32} required disabled={Boolean(busy)}
                  onChange={(event) => setRunId(event.target.value)} />
              </label>
              <Button htmlType="submit" loading={Boolean(busy)} disabled={Boolean(busy) || !runId.trim()}>打开记录</Button>
            </form>
          </details>
        </div>
      </Drawer>
    </div>
  )
}
