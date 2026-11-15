import test from 'node:test'
import assert from 'node:assert/strict'
import {
  DEFAULT_BATCH_SIZE, CONFLICT_TEXT,
  chunk, batchErrorText, progressLabel, summarizeBatch,
} from '../src/utils/batchOps.js'

test('chunk 按固定大小切批，最后一批允许不足额', () => {
  assert.equal(DEFAULT_BATCH_SIZE, 10)
  const parts = chunk(Array.from({ length: 25 }, (_, i) => i), 10)
  assert.deepEqual(parts.map((p) => p.length), [10, 10, 5])
  assert.deepEqual(parts[2], [20, 21, 22, 23, 24])
  assert.deepEqual(chunk([], 10), [])
})

test('chunk 遇到非法 size 退化为整组一批，绝不丢数据', () => {
  const list = [1, 2, 3]
  for (const bad of [0, -5, NaN, 'x', undefined]) {
    const parts = chunk(list, bad)
    assert.deepEqual(parts.flat(), list)
  }
  assert.deepEqual(chunk(null, 3), [])
})

test('汇总：全成功时只报成功条数，不给失败噪音', () => {
  const s = summarizeBatch([
    { id: 1, name: 'A', ok: true },
    { id: 2, name: 'B', ok: true },
  ])
  assert.equal(s.total, 2)
  assert.equal(s.ok, 2)
  assert.equal(s.failed, 0)
  assert.equal(s.headline, '成功 2 条')
  assert.equal(s.reasonText, '')
  assert.equal(s.conflict, false)
})

test('汇总：同原因合并计数，不同原因分别列出', () => {
  const s = summarizeBatch([
    { id: 1, name: 'A', ok: true },
    { id: 2, name: 'B', ok: false, status: 409, reason: CONFLICT_TEXT },
    { id: 3, name: 'C', ok: false, status: 409, reason: CONFLICT_TEXT },
    { id: 4, name: 'D', ok: false, status: 500, reason: '服务端内部错误，请查看后端日志' },
  ])
  assert.equal(s.ok, 1)
  assert.equal(s.failed, 3)
  assert.equal(s.headline, '成功 1 条，失败 3 条')
  assert.equal(s.reasons.length, 2)
  assert.deepEqual(s.reasons[0].names, ['B', 'C'])
  assert.equal(s.reasons[0].count, 2)
  assert.equal(
    s.reasonText,
    `${CONFLICT_TEXT}（2 条）；服务端内部错误，请查看后端日志（1 条）`,
  )
  assert.equal(s.conflict, true)
  assert.equal(s.failures.length, 3)
})

test('汇总对空输入 / 脏数据安全', () => {
  const empty = summarizeBatch(null)
  assert.equal(empty.total, 0)
  assert.equal(empty.headline, '成功 0 条')
  const dirty = summarizeBatch([null, { id: 1, ok: false }])
  assert.equal(dirty.total, 1)
  assert.equal(dirty.reasons[0].reason, '未知原因')
})

test('失败文案：409 说明被人改过，其余走 describeError 的中文提示', () => {
  assert.equal(batchErrorText({ response: { status: 409 } }), CONFLICT_TEXT)
  assert.match(batchErrorText({ response: { status: 500 } }), /服务端内部错误/)
  // 后端 detail 优先于状态码提示
  assert.equal(
    batchErrorText({ response: { status: 400, data: { detail: '期望版本号不匹配' } } }),
    '期望版本号不匹配',
  )
  assert.match(batchErrorText({ code: 'ECONNABORTED', message: 'timeout' }), /超时/)
})

test('进度文案给出「已处理/总数」，不越过总数', () => {
  assert.equal(progressLabel(0, 10), '正在处理 0/10')
  assert.equal(progressLabel(3, 10), '正在处理 3/10')
  assert.equal(progressLabel(12, 10), '正在处理 10/10')
  assert.equal(progressLabel(0, 0), '正在处理…')
})
