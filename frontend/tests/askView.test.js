import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
  askChips, askNotes, askStatusText, askResultHint, askLatencyText,
} from '../src/utils/askView.js'

const payload = (over = {}) => ({
  query: '南山区均价5万以下的小区',
  source: 'rules',
  degraded: false,
  fallback: false,
  interpreted: {
    intent: 'community',
    filters: { intent: 'community', district: '南山区', price_max: 50000 },
    chips: ['住宅小区', '南山区', '均价 ≤ 5.0万/㎡', '最多 10 条'],
    notes: [],
  },
  results: { total: 12, items: [] },
  result_count: 10,
  latency_ms: 132,
  ...over,
})

test('非数组 / 缺字段的 chips 都返回空数组，不抛异常', () => {
  for (const bad of [undefined, null, {}, { interpreted: null }, { interpreted: { chips: 'x' } }]) {
    assert.deepEqual(askChips(bad), [])
    assert.deepEqual(askNotes(bad), [])
  }
})

test('chips 最多展示 8 个，且过滤空白项、不修改原数组', () => {
  const chips = ['a', '', '  ', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j']
  const r = askChips(payload({ interpreted: { chips } }))
  assert.equal(r.length, 8)
  assert.deepEqual(r, ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'])
  assert.equal(chips.length, 12)
})

test('notes 最多展示 3 条，用来解释被忽略的条件', () => {
  const notes = ['「两居室」不可检索', '大鹏并入龙岗', '价格未说明上下限', '第 4 条不该显示']
  assert.equal(askNotes(payload({ interpreted: { notes } })).length, 3)
})

test('来源与降级必须能区分，不能把规则引擎说成大模型', () => {
  assert.equal(askStatusText(payload({ source: 'llm' })), '大模型解析')
  assert.equal(askStatusText(payload({ source: 'rules' })), '本地规则解析')
  // 掉了大模型：如实说降级
  assert.equal(askStatusText(payload({ source: 'rules', degraded: true })), '大模型暂不可用，已用本地规则解析')
  // 连条件都没抓到：优先级最高，必须说兜底
  assert.equal(
    askStatusText(payload({ source: 'rules', degraded: true, fallback: true })),
    '未识别出结构化条件，已按整句关键词检索',
  )
  // 空对象不能抛
  assert.equal(typeof askStatusText(undefined), 'string')
})

test('命中总数与当前展示条数分开说，避免把 10 条说成全部', () => {
  assert.equal(askResultHint(payload()), '共命中 12 条，当前显示 10 条')
  assert.equal(askResultHint(payload({ result_count: 12 })), '共命中 12 条')
  assert.equal(askResultHint(payload({ results: { total: 0 }, result_count: 0 })), '没有匹配的数据，换个条件或说法再试')
  assert.equal(askResultHint(undefined), '没有匹配的数据，换个条件或说法再试')
})

test('耗时展示：<1s 用毫秒，>1s 用秒，非法值给空串', () => {
  assert.equal(askLatencyText(payload()), '132ms')
  assert.equal(askLatencyText(payload({ latency_ms: 2400 })), '2.4s')
  for (const bad of [undefined, null, { latency_ms: 'x' }, { latency_ms: -1 }]) {
    assert.equal(askLatencyText(bad), '')
  }
})

test('回归护栏：地图页必须真的接了一句话查，理解结果要渲染出来', () => {
  // 没有这段，前端就退化成「后端有这个接口但没人用」——AI 那 5 分拿不到。
  // 视图（模板 + 装配）与逻辑（views/map/useMapView.js）分开后，两处都要查。
  const vue = readFileSync(new URL('../src/views/MapView.vue', import.meta.url), 'utf8')
  const logic = readFileSync(new URL('../src/views/map/useMapView.js', import.meta.url), 'utf8')
  assert.match(logic, /fetchAsk/)
  assert.match(vue, /ask-interp/)
  assert.match(logic, /askStatusText/)
  assert.match(vue, /一句话查/)
  // 一句话查只在 Enter / 点按钮时提交，不能每敲一个字打一次大模型
  const watcher = logic.slice(
    logic.indexOf('watch(() => search.keyword'),
    logic.indexOf('async function doSearch'),
  )
  assert.match(watcher, /if \(ask\.enabled\) return/)
  assert.doesNotMatch(watcher, /setTimeout\(\(\) => doAsk/)
})

test('truncateAskQuery：120 字内原样通过，超长截断并标记', async () => {
  const { truncateAskQuery, ASK_MAX_LENGTH } = await import('../src/utils/askView.js')
  assert.equal(ASK_MAX_LENGTH, 120)
  assert.deepEqual(truncateAskQuery('南山区的小区'), { q: '南山区的小区', truncated: false })
  assert.deepEqual(truncateAskQuery('a'.repeat(120)), { q: 'a'.repeat(120), truncated: false })
  const over = truncateAskQuery('a'.repeat(121))
  assert.equal(over.q, 'a'.repeat(120))
  assert.equal(over.truncated, true)
  // astral 字符按码点切，不把代理对切成两半
  const emoji = truncateAskQuery('😀'.repeat(121))
  assert.equal([...emoji.q].length, 120)
  assert.equal(emoji.truncated, true)
})

test('在线实时检索与 AI 扩展回答的文案与来源标签', async () => {
  const { askAiAnswer, askResultSourceLabel } = await import('../src/utils/askView.js')
  const onlinePayload = payload({
    result_source: 'online',
    results: { total: 4, items: [] },
    result_count: 4,
    ai_answer: '  已为您在线定位杭州西湖区网点。  ',
  })
  assert.equal(askResultSourceLabel(onlinePayload), '高德实时检索')
  assert.equal(askResultHint(onlinePayload), '在线实时检索命中 4 条（非本地库）')
  assert.equal(askAiAnswer(onlinePayload), '已为您在线定位杭州西湖区网点。')

  const aiOnlyPayload = payload({
    result_source: 'ai_only',
    results: { total: 0, items: [] },
    result_count: 0,
    ai_answer: '上海浦东新区建议重点关注交通与配套。',
  })
  assert.equal(askResultSourceLabel(aiOnlyPayload), 'AI 知识参考')
  assert.equal(askResultHint(aiOnlyPayload), '本地暂无匹配点位，已由 AI 提供参考回答')
  assert.equal(askResultSourceLabel(payload()), '')
})
