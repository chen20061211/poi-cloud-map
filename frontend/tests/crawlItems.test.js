import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { actionLabel, actionTone, changeSummary, itemReason } from '../src/utils/crawlItems.js'

describe('crawlItems 动作元数据', () => {
  it('四种动作都有中文标签与语义色', () => {
    assert.equal(actionLabel('inserted'), '新增')
    assert.equal(actionLabel('updated'), '更新')
    assert.equal(actionLabel('skipped'), '跳过')
    assert.equal(actionLabel('invalid'), '无效')
    assert.equal(actionTone('inserted'), 'ok')
    assert.equal(actionTone('invalid'), 'bad')
    assert.equal(actionTone('skipped'), 'warn')
  })

  it('未知动作原样透出而不是显示空白', () => {
    assert.equal(actionLabel('other'), 'other')
    assert.equal(actionLabel(''), '未知')
    assert.equal(actionTone('other'), 'warn')
  })
})

describe('changeSummary 字段级变更摘要', () => {
  it('空 / 非数组输入返回空串', () => {
    assert.equal(changeSummary(undefined), '')
    assert.equal(changeSummary(null), '')
    assert.equal(changeSummary([]), '')
    assert.equal(changeSummary('x'), '')
  })

  it('空值显示为「空」并保留 old → new 对照', () => {
    const text = changeSummary([{ field: 'telephone', label: '电话', old: '', new: '0755-12345678' }])
    assert.equal(text, '电话: 空 → 0755-12345678')
  })

  it('超过 max 条时收束为「等 N 项」', () => {
    const changes = [
      { label: '电话', old: '1', new: '2' },
      { label: '地址', old: 'a', new: 'b' },
      { label: '营业时间', old: 'c', new: 'd' },
    ]
    assert.equal(changeSummary(changes), '电话: 1 → 2；地址: a → b 等 3 项')
    assert.equal(changeSummary(changes, 1), '电话: 1 → 2 等 3 项')
  })
})

describe('itemReason 跳过 / 无效原因', () => {
  it('优先使用后端写入的中文 reason', () => {
    assert.equal(itemReason({ action: 'skipped', detail: { reason: '与既有记录重复' } }), '与既有记录重复')
  })

  it('没有 reason 时按动作给默认说明', () => {
    assert.match(itemReason({ action: 'skipped', detail: {} }), /去重/)
    assert.match(itemReason({ action: 'invalid', detail: {} }), /脏数据/)
  })

  it('新增 / 更新不附多余解释', () => {
    assert.equal(itemReason({ action: 'inserted', detail: {} }), '')
    assert.equal(itemReason(null), '')
  })
})
