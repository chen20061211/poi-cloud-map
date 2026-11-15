import test from 'node:test'
import assert from 'node:assert/strict'
import { authNoticeFromError, isAuthError } from '../src/utils/adminAuth.js'

// 鉴权失败必须区分「谁的问题」：401 用户自己能填令牌解决，503 只能部署端改 .env。
// 分不清会出现两种坏结果：给 503 也弹输入框（用户填了半天还是失败）、
// 或把 401 也当成系统故障（评委以为功能没做）。

const err = (status, detail) => ({ response: { status, data: { detail } } })

test('401 识别为令牌问题，且提供输入入口', () => {
  const n = authNoticeFromError(err(401, '审核令牌无效'))
  assert.ok(n)
  assert.equal(n.kind, 'invalid-token')
  assert.equal(n.canInput, true)
  assert.match(n.title, /管理令牌/)
  assert.match(n.hint, /标签页/)
})

test('401 即使没有 detail 也能识别（不能依赖后端文案）', () => {
  assert.equal(authNoticeFromError({ response: { status: 401 } })?.kind, 'invalid-token')
})

test('503 且体内提到令牌 → 服务端未配置，不给输入框', () => {
  for (const detail of ['服务端未配置审核令牌', 'ADMIN_TOKEN missing', 'token not configured']) {
    const n = authNoticeFromError(err(503, detail))
    assert.ok(n, `detail=${detail} 应被识别`)
    assert.equal(n.kind, 'no-server-token')
    assert.equal(n.canInput, false, '服务端没配令牌时给输入框只会让人白试')
    assert.match(n.hint, /\.env/)
  }
})

test('503 与令牌无关（如数据库不可用）不算鉴权问题', () => {
  assert.equal(authNoticeFromError(err(503, '数据库连接失败')), null)
})

test('其他状态码一律不触发授权引导', () => {
  for (const status of [400, 403, 404, 409, 422, 429, 500, 502]) {
    assert.equal(authNoticeFromError(err(status, '出错')), null, `${status} 不应触发`)
  }
})

test('网络异常 / 空值 / 畸形对象都不抛异常', () => {
  assert.equal(authNoticeFromError(null), null)
  assert.equal(authNoticeFromError(undefined), null)
  assert.equal(authNoticeFromError({ message: 'Network Error' }), null)
  assert.equal(authNoticeFromError({ response: { status: 401, data: null } })?.kind, 'invalid-token')
  assert.equal(isAuthError({ response: { status: 401 } }), true)
  assert.equal(isAuthError({ response: { status: 500 } }), false)
})
