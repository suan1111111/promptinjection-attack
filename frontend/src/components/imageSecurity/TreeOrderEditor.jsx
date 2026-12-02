import { useState } from 'react'
import { HolderOutlined } from '@ant-design/icons'
import { Alert, Button, Input, Select, Space, Tree } from 'antd'
import { detectionApi, requestJson } from '../../utils/imageSecurityApi'
import { reorderSiblingBranch } from '../../utils/detectionOrder'
import styles from '../../pages/ImageSecurity.module.css'

const configsUrl = `${detectionApi}/tree-configs`

export default function TreeOrderEditor({ definition, plan, onPlan, catalog, labelNode, busy, onBusy }) {
  const [items, setItems] = useState(null)
  const [configId, setConfigId] = useState('')
  const [loaded, setLoaded] = useState(null)
  const [name, setName] = useState('')
  const [error, setError] = useState('')
  const [saved, setSaved] = useState('')
  const [selected, setSelected] = useState(null)
  const [dragged, setDragged] = useState(null)
  const [dropTarget, setDropTarget] = useState(null)
  const tree = plan?.tree ?? definition
  const nodes = new Map(tree.nodes.map((node) => [node.id, node]))
  const parents = new Map(tree.nodes.flatMap((node) => node.children.map((childId) => [childId, node])))
  const siblings = parents.get(selected)?.children ?? []
  const selectedIndex = siblings.indexOf(selected)
  const selectedNode = nodes.get(selected)
  const selectedLabel = selectedNode ? labelNode(selectedNode) : ''

  async function validate(candidate) {
    await requestJson(`${detectionApi}/trees/validate`, { method: 'POST', json: candidate })
  }

  async function perform(label, action) {
    onBusy(label)
    setError('')
    setSaved('')
    try {
      await action()
    } catch (problem) {
      const details = problem.data?.error
      if (details?.issues?.length) {
        setError(details.issues.map((issue) => {
          const node = nodes.get(issue.node_id)
          const dependency = catalog.get(issue.dependency_operation_id)?.label ?? issue.dependency_operation_id
          return `${node ? labelNode(node) : issue.node_id} 必须排在 ${dependency} 之后。`
        }).join(' '))
      } else if (details?.code === 'version_conflict') {
        setError('这份配置已更新，请重新载入后再保存。')
      } else {
        setError(problem.message)
      }
    } finally {
      onBusy('')
    }
  }

  function refreshList() {
    perform('正在读取检测树配置', async () => {
      const data = await requestJson(configsUrl)
      setItems(data.items.filter((item) => item.published_strategy_id === definition.strategy_id &&
        item.published_tree_version === definition.version))
    })
  }

  function loadConfig() {
    perform('正在载入检测树配置', async () => {
      const data = await requestJson(`${configsUrl}/${encodeURIComponent(configId)}`)
      await validate(data.published_tree)
      setLoaded(data)
      setName(data.name)
      setSelected(null)
      onPlan({ tree: data.published_tree, name: data.name, dirty: false })
    })
  }

  function move(sourceId, targetId, placement) {
    if (busy) return
    const candidate = reorderSiblingBranch(tree, sourceId, targetId, placement)
    if (!candidate) return
    perform('正在校验分支顺序', async () => {
      await validate(candidate)
      onPlan({ tree: candidate, name: loaded?.name, dirty: true })
    })
  }

  function clearDrag() {
    setDragged(null)
    setDropTarget(null)
  }

  function targetAt(event, sourceId) {
    const row = document.elementFromPoint(event.clientX, event.clientY)?.closest('[data-order-branch]')
    const id = row?.dataset.orderBranch
    if (!id || id === sourceId || parents.get(id) !== parents.get(sourceId)) return null
    const { top, height } = row.getBoundingClientRect()
    return { id, placement: event.clientY < top + height / 2 ? 'before' : 'after' }
  }

  function treeEntry(node) {
    const { id } = node
    const parent = parents.get(id)
    const movable = parent?.children.length > 1
    const placement = dropTarget?.id === id ? dropTarget.placement : null
    return {
      key: id,
      title: <span className={styles.orderNode} data-order-branch={id} data-placement={placement}>
        {movable && <span className={styles.orderGrip} aria-hidden="true" data-grabbing={dragged === id || undefined}
          data-disabled={Boolean(busy) || undefined}
          onPointerDown={(event) => {
            if (busy || !event.isPrimary || event.button !== 0) return
            event.preventDefault()
            event.currentTarget.setPointerCapture(event.pointerId)
            setDragged(id)
            setSelected(id)
          }}
          onPointerMove={(event) => {
            if (!event.currentTarget.hasPointerCapture(event.pointerId)) return
            const target = targetAt(event, id)
            setDropTarget((previous) => previous?.id === target?.id && previous?.placement === target?.placement
              ? previous : target)
          }}
          onPointerUp={(event) => {
            if (!event.currentTarget.hasPointerCapture(event.pointerId)) return
            const target = targetAt(event, id)
            if (target) move(id, target.id, target.placement)
            clearDrag()
          }}
          onLostPointerCapture={clearDrag} onClick={(event) => event.stopPropagation()}>
          <HolderOutlined />
        </span>}
        <span>{labelNode(node)}</span>
      </span>,
      children: node.children.map((childId) => treeEntry(nodes.get(childId))),
    }
  }

  function saveConfig() {
    perform('正在保存检测树配置', async () => {
      const payload = { name: name.trim(), status: 'published', tree }
      if (loaded) payload.expected_version = loaded.version
      const result = await requestJson(loaded ? `${configsUrl}/${loaded.id}` : configsUrl, {
        method: loaded ? 'PUT' : 'POST', json: payload,
      })
      setItems((previous) => [result, ...(previous ?? []).filter((item) => item.id !== result.id)])
      setLoaded(result)
      setConfigId(result.id)
      setName(result.name)
      onPlan({ tree: result.published_tree, name: result.name, dirty: false })
      setSaved(`已保存 ${result.name}`)
    })
  }

  return (
    <div className={styles.orderEditor}>
      <p className={styles.orderHint}>拖动同组分支调整顺序</p>
      {error && <Alert type="error" showIcon message={error} />}
      {saved && <Alert type="success" showIcon message={saved} />}
      <Tree showLine blockNode defaultExpandAll className={styles.tree} treeData={[treeEntry(nodes.get(tree.root_id))]}
        selectedKeys={selected ? [selected] : []} onSelect={([id]) => setSelected(id ?? null)} />
      <Space wrap>
        <Button size="small" aria-label={selectedLabel ? `上移 ${selectedLabel}` : '上移'}
          disabled={Boolean(busy) || selectedIndex < 1}
          onClick={() => move(selected, siblings[selectedIndex - 1], 'before')}>上移</Button>
        <Button size="small" aria-label={selectedLabel ? `下移 ${selectedLabel}` : '下移'}
          disabled={Boolean(busy) || selectedIndex < 0 || selectedIndex >= siblings.length - 1}
          onClick={() => move(selected, siblings[selectedIndex + 1], 'after')}>下移</Button>
      </Space>
      <details className={styles.secondaryDetails} onToggle={(event) => {
        if (event.currentTarget.open && items === null && !busy) refreshList()
      }}>
        <summary>顺序配置</summary>
        <div className={styles.secondaryBody}>
          <div className={styles.row}>
            <label htmlFor="saved-detection-order" className={styles.field}>已保存的配置
              <Select id="saved-detection-order" placeholder="选择配置"
                value={configId || null} disabled={Boolean(busy)} onChange={setConfigId}
                options={(items ?? []).map((item) => ({ value: item.id, label: item.name }))} />
            </label>
            <Button disabled={Boolean(busy) || !configId} onClick={loadConfig}>载入配置</Button>
            <Button disabled={Boolean(busy)} onClick={refreshList}>刷新列表</Button>
          </div>
          <div className={styles.row}>
            <label className={styles.field}>配置名称
              <Input value={name} maxLength={200} disabled={Boolean(busy)}
                onChange={(event) => setName(event.target.value)} />
            </label>
            <Button type="primary" disabled={Boolean(busy) || !name.trim()} onClick={saveConfig}>保存配置</Button>
            <Button disabled={Boolean(busy) || !plan} onClick={() => {
              onPlan(null)
              setLoaded(null)
              setConfigId('')
              setName('')
              setSelected(null)
              setError('')
              setSaved('')
            }}>恢复默认</Button>
          </div>
        </div>
      </details>
    </div>
  )
}
