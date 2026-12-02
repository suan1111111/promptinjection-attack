import assert from 'node:assert/strict'
import { test } from 'node:test'
import { updateRecentImageRecords } from '../src/utils/recentImageRecords.js'

const id = (value) => value.toString(16).padStart(32, '0')

test('reopening a run moves it to the front and keeps its known filename', () => {
  const first = { id: id(1), title: 'sample.png', detail: '执行不完整' }
  const second = { id: id(2), title: 'second.png', detail: '未匹配' }
  const recent = updateRecentImageRecords(updateRecentImageRecords([], first, 1), second, 2)

  assert.deepEqual(updateRecentImageRecords(recent, { id: first.id }, 3), [
    { ...first, openedAt: 3 }, { ...second, openedAt: 2 },
  ])
})

test('retains at most ten recent records and ignores invalid identifiers', () => {
  const records = Array.from({ length: 12 }, (_, index) => index)
    .reduce((recent, index) => updateRecentImageRecords(recent, { id: id(index) }, index), [])

  assert.deepEqual(records.map((record) => record.openedAt), [11, 10, 9, 8, 7, 6, 5, 4, 3, 2])
  assert.equal(updateRecentImageRecords(records, { id: 'not-an-id' }), records)
})
