export function selectedEvidence(run, node, record) {
  const ocrBoxes = () => (run?.results?.['ocr.structured']?.boxes ?? []).map((entry) => entry.box).filter(isBox)
  if (node?.operation === 'ocr.structured') return { label: 'OCR 文字框', boxes: ocrBoxes() }
  if (run && node?.id === run.tree.root_id) {
    const boxes = run.records.flatMap((item) => item.status === 'matched' ? item.regions ?? [] : []).filter(isBox)
    return boxes.length ? { label: '命中区域', boxes } : { label: 'OCR 文字框', boxes: ocrBoxes() }
  }
  return { label: '定位区域', boxes: (record?.regions ?? []).filter(isBox) }
}

function isBox(box) {
  return Array.isArray(box) && box.length === 4 && box.every(Number.isFinite)
}

export function ocrEvidenceRows(ocr) {
  const entries = (ocr?.boxes ?? []).filter((entry) => isBox(entry.box))
  const visible = ocr?.image_size
    ? visibleEvidenceBoxes(entries.map((entry) => entry.box), ocr.image_size)
    : entries.map((entry) => entry.box)
  const rows = new Map(visible.map((box) => [box.join(','), '']))
  for (const { box, text } of entries) {
    const key = box.join(',')
    if (rows.get(key) === '' && typeof text === 'string') rows.set(key, text.trim())
  }
  return Array.from(rows, ([key, text]) => ({ key, text }))
}

export function visibleEvidenceBoxes(boxes, size) {
  if (!Array.isArray(size) || size.length !== 2 || !size.every((value) => Number.isFinite(value) && value > 0)) return []
  const [width, height] = size
  const seen = new Set()
  return boxes.filter((box) => {
    if (!isBox(box)) return false
    const [left, top, right, bottom] = box
    if (left < 0 || top < 0 || right > width || bottom > height || right <= left || bottom <= top) return false
    const key = box.join(',')
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

export async function fileMatchesSample(file, sampleId) {
  if (!globalThis.crypto?.subtle) throw new Error('当前页面无法计算原图校验值。请通过本地测试地址访问。')
  const hash = await globalThis.crypto.subtle.digest('SHA-256', await file.arrayBuffer())
  const actual = Array.from(new Uint8Array(hash), (byte) => byte.toString(16).padStart(2, '0')).join('')
  return actual === sampleId
}
