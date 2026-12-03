import assert from 'node:assert/strict'
import { test } from 'node:test'
import { reorderSiblingBranch } from '../src/utils/detectionOrder.js'

const tree = {
  root_id: 'root',
  nodes: [
    { id: 'root', children: ['pixel', 'qr', 'ocr'] },
    { id: 'pixel', children: ['border', 'noise'] },
    { id: 'border', children: [] },
    { id: 'noise', children: [] },
    { id: 'qr', children: [] },
    { id: 'ocr', children: [] },
  ],
}

test('moves a branch before or after an expanded sibling without changing the recorded tree', () => {
  const first = reorderSiblingBranch(tree, 'ocr', 'pixel', 'before')
  const last = reorderSiblingBranch(tree, 'pixel', 'ocr', 'after')

  assert.deepEqual(first.nodes[0].children, ['ocr', 'pixel', 'qr'])
  assert.deepEqual(last.nodes[0].children, ['qr', 'ocr', 'pixel'])
  assert.deepEqual(tree.nodes[0].children, ['pixel', 'qr', 'ocr'])
  assert.equal(last.nodes[1], tree.nodes[1])
})

test('ignores moves across groups, the root, and drops that leave the order unchanged', () => {
  assert.equal(reorderSiblingBranch(tree, 'border', 'qr', 'after'), null)
  assert.equal(reorderSiblingBranch(tree, 'pixel', 'root', 'before'), null)
  assert.equal(reorderSiblingBranch(tree, 'qr', 'pixel', 'after'), null)
  assert.equal(reorderSiblingBranch(tree, 'qr', 'qr', 'after'), null)
})
