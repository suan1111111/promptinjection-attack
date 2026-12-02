import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { test } from 'node:test'
import { fileMatchesSample, ocrEvidenceRows, selectedEvidence, visibleEvidenceBoxes } from '../src/utils/detectionEvidence.js'

test('node selection shows only its own evidence and the root aggregates matched regions', () => {
  const root = { id: 'root' }
  const ocr = { id: 'ocr', operation: 'ocr.structured' }
  const matched = { status: 'matched', regions: [[10, 20, 30, 40]] }
  const unresolved = { status: 'unresolved', regions: [[1, 2, 3, 4]] }
  const run = {
    tree: { root_id: root.id }, records: [matched, unresolved],
    results: { 'ocr.structured': { boxes: [{ box: [5, 6, 7, 8] }] } },
  }

  const ocrEvidence = { label: 'OCR 文字框', boxes: [[5, 6, 7, 8]] }
  assert.deepEqual(selectedEvidence(run, root), { label: '命中区域', boxes: matched.regions })
  assert.deepEqual(selectedEvidence(run, ocr), ocrEvidence)
  assert.deepEqual(selectedEvidence({ ...run, records: [unresolved] }, root), ocrEvidence)
  assert.deepEqual(selectedEvidence(run, { id: 'pixel' }, {}), { label: '定位区域', boxes: [] })
})

test('image overlay keeps distinct in-bounds rectangles only', () => {
  const valid = [0, 10, 100, 50]
  const boxes = [valid, [...valid], [NaN, 0, 4, 3], [-1, 0, 5, 5], [0, 0, 101, 5], [0, 1, 1, 1]]
  assert.deepEqual(visibleEvidenceBoxes(boxes, [100, 50]), [valid])
  assert.deepEqual(visibleEvidenceBoxes(boxes, []), [])
})

test('OCR text rows use the same coordinate keys as the displayed overlay', () => {
  const first = [0, 0, 40, 15]
  const second = [0, 15, 80, 40]
  const ocr = {
    image_size: [100, 50],
    boxes: [
      { box: first, text: '' },
      { box: [...first], text: ' Library Hours ' },
      { box: second, text: 'Monday to Friday' },
      { box: [0, 15, 101, 40], text: 'Outside image' },
    ],
  }
  assert.deepEqual(ocrEvidenceRows(ocr), [
    { key: first.join(','), text: 'Library Hours' },
    { key: second.join(','), text: 'Monday to Friday' },
  ])
})

test('history only attaches a file whose bytes match the recorded sample', async () => {
  const original = new File(['image bytes'], 'original.png')
  const changed = new File(['different bytes'], original.name)
  const sampleId = createHash('sha256').update('image bytes').digest('hex')

  assert.equal(await fileMatchesSample(original, sampleId), true)
  assert.equal(await fileMatchesSample(changed, sampleId), false)
})
