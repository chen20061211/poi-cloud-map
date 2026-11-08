import test from 'node:test'
import assert from 'node:assert/strict'
import { createRequestGate } from '../src/utils/requestGate.js'

test('旧请求被新请求失效', () => {
  const gate = createRequestGate()
  const oldSeq = gate.next()
  const newSeq = gate.next()
  assert.equal(gate.isCurrent(oldSeq), false, '旧序号应已失效')
  assert.equal(gate.isCurrent(newSeq), true, '新序号应保持有效')
  assert.equal(gate.current(), newSeq)
})

test('卸载 invalidate 后在途响应失效', () => {
  const gate = createRequestGate()
  const inFlight = gate.next()
  gate.invalidate()
  assert.equal(gate.isCurrent(inFlight), false, 'invalidate 后在途序号应失效')
  assert.equal(gate.current(), inFlight + 1)
})

test('相同序号仍有效', () => {
  const gate = createRequestGate()
  const seq = gate.next()
  assert.equal(gate.isCurrent(seq), true, '未被新请求或 invalidate 覆盖的序号仍有效')
  assert.equal(gate.current(), seq)
  assert.equal(gate.isCurrent(seq), true, '重复判断不改变当前序号')
})
