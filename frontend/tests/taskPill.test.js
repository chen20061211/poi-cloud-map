import test from 'node:test'
import assert from 'node:assert/strict'
import { activeTasks, clampProgress, taskPillLabel } from '../src/utils/taskPill.js'

// 进度胶囊常驻在界面上，一旦把已完成任务算成「进行中」，它会永远挂着不消失。
// 这组用例锁死状态白名单与百分比夹紧行为。

test('只把 pending / running / cancelling 视为进行中', () => {
  const list = [
    { id: 1, status: 'done' },
    { id: 2, status: 'running' },
    { id: 3, status: 'failed' },
    { id: 4, status: 'pending' },
    { id: 5, status: 'cancelled' },
    { id: 6, status: 'cancelling' },
  ]
  assert.deepEqual(activeTasks(list).map((t) => t.id), [2, 4, 6])
})

test('空值/非数组/脏条目返回空数组，不抛异常', () => {
  assert.deepEqual(activeTasks(null), [])
  assert.deepEqual(activeTasks(undefined), [])
  assert.deepEqual(activeTasks('running'), [])
  assert.deepEqual(activeTasks([null, undefined, {}]), [])
})

test('百分比夹紧到 0~100 整数，脏数据不显示 NaN%', () => {
  assert.equal(clampProgress(0), 0)
  assert.equal(clampProgress(45.6), 46)
  assert.equal(clampProgress(100), 100)
  assert.equal(clampProgress(160), 100)
  assert.equal(clampProgress(-20), 0)
  assert.equal(clampProgress(null), 0)
  assert.equal(clampProgress(undefined), 0)
  assert.equal(clampProgress('abc'), 0)
  assert.equal(clampProgress('37'), 37)
})

test('步骤文案：优先用后端 current_step，缺省时按状态兜底', () => {
  assert.equal(taskPillLabel({ status: 'running', current_step: '抓取第 3/5 页' }), '抓取第 3/5 页')
  assert.equal(taskPillLabel({ status: 'running', current_step: '   ' }), '准备中')
  assert.equal(taskPillLabel({ status: 'pending' }), '排队中')
  assert.equal(taskPillLabel({ status: 'cancelling' }), '正在停止')
  assert.equal(taskPillLabel(null), '')
})
