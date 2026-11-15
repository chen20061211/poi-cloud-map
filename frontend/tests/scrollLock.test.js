import test from 'node:test'
import assert from 'node:assert/strict'
import { createScrollLock } from '../src/utils/scrollLock.js'

// 两个抽屉（编辑 / 任务详情）现在共用一把引用计数锁。这组用例锁死最容易
// 出错的交错场景：A 开 → B 开 → A 关，背景必须仍保持锁定。

const fakeDoc = () => ({
  body: { style: { overflow: '' } },
  html: { style: { overflow: '' } },
})

test('加锁写入 hidden，归零后精确还原原值', () => {
  const doc = fakeDoc()
  doc.body.style.overflow = 'auto' // 站点原本的值必须原样还回来，不能一律清空
  doc.html.style.overflow = 'scroll'
  const lock = createScrollLock(doc)

  lock.lock()
  assert.equal(doc.body.style.overflow, 'hidden')
  assert.equal(doc.html.style.overflow, 'hidden')

  lock.unlock()
  assert.equal(doc.body.style.overflow, 'auto')
  assert.equal(doc.html.style.overflow, 'scroll')
  assert.equal(lock.depth, 0)
})

test('两个浮层交错：A 开 → B 开 → A 关，背景仍 locked', () => {
  const doc = fakeDoc()
  const a = createScrollLock(doc)
  const b = createScrollLock(doc)
  // 注意：真实场景两处共用同一单例，这里用同一个 lock 实例模拟
  const shared = createScrollLock(doc)

  shared.lock() // A 打开
  assert.equal(doc.body.style.overflow, 'hidden')
  shared.lock() // B 打开
  assert.equal(shared.depth, 2)

  shared.unlock() // A 先关
  assert.equal(doc.body.style.overflow, 'hidden', 'B 还开着，背景不能解锁')
  assert.equal(shared.depth, 1)

  shared.unlock() // B 后关
  assert.equal(doc.body.style.overflow, '', '都关完了才还原')
  assert.equal(shared.depth, 0)

  // a / b 未使用，仅为说明两个组件最终共享同一实例
  assert.equal(a.depth, 0)
  assert.equal(b.depth, 0)
})

test('重复解锁不会把别人的锁清掉（未加锁时 unlock 是空操作）', () => {
  const doc = fakeDoc()
  const lock = createScrollLock(doc)
  lock.lock()
  assert.equal(lock.unlock(), 0)
  assert.equal(lock.unlock(), 0, '多余的 unlock 不应变成负数')
  assert.equal(doc.body.style.overflow, '')

  lock.lock()
  assert.equal(lock.unlock(), 0)
  assert.equal(lock.depth, 0)
})

test('多次加锁只在第一次保存原始值', () => {
  const doc = fakeDoc()
  doc.body.style.overflow = 'auto'
  const lock = createScrollLock(doc)
  lock.lock()
  // 第二次加锁时原值已是 hidden，若再保存一次就会把 hidden 当成原值
  lock.lock()
  lock.unlock()
  lock.unlock()
  assert.equal(doc.body.style.overflow, 'auto')
})
