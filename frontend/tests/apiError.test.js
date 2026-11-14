import assert from 'node:assert/strict'
import test from 'node:test'

import { describeError } from '../src/utils/apiError.js'

test('后端 detail 字符串优先展示', () => {
  const err = { response: { status: 429, data: { detail: '一句话查过于频繁（30 次/60秒），请 8 秒后再试' } } }
  assert.equal(describeError(err), '一句话查过于频繁（30 次/60秒），请 8 秒后再试')
})

test('没有 detail 时按状态码给出中文提示', () => {
  assert.match(describeError({ response: { status: 401, data: {} } }), /令牌/)
  assert.match(describeError({ response: { status: 409, data: {} } }), /抓取/)
  assert.match(describeError({ response: { status: 502, data: {} } }), /后端/)
})

test('未知状态码回退到带状态码的通用文案', () => {
  assert.equal(describeError({ response: { status: 418, data: {} } }), '请求失败（HTTP 418）')
})

test('Pydantic 校验错误数组拼成一句可读的话', () => {
  const err = {
    response: {
      status: 422,
      data: {
        detail: [
          { loc: ['body', 'q'], msg: 'String should have at most 120 characters' },
          { loc: ['body', 'lng'], msg: 'Input should be a valid number' },
        ],
      },
    },
  }
  const text = describeError(err)
  assert.match(text, /q：String should have at most 120 characters/)
  assert.match(text, /lng：Input should be a valid number/)
  assert.ok(!text.includes('body'), 'body 这类内部层级不该出现在提示里')
})

test('超时与断连分别给出可操作的提示', () => {
  assert.equal(describeError({ code: 'ECONNABORTED', message: 'timeout of 30000ms exceeded' }), '请求超时，请稍后重试')
  assert.match(describeError({ message: 'Network Error' }), /无法连接后端服务/)
})

test('异常输入不抛错，返回兜底文案', () => {
  assert.equal(describeError(null, '兜底'), '兜底')
  assert.equal(describeError(undefined, '兜底'), '兜底')
  assert.equal(describeError({}, '兜底'), '兜底')
  const circular = {}
  circular.response = { status: 500, data: { detail: circular } }
  assert.equal(typeof describeError(circular, '兜底'), 'string')
})
