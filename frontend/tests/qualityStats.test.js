import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import {
  TREND_W, TREND_H, TREND_PAD,
  trendGeometry, trendPaths, trendDots,
  pctRatio, fmtTime, freshLabel, priorityText, topDistricts, parsePriceRange,
} from '../src/utils/qualityFormat.js'

const src = (p) => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8')

const trend = [
  { date: '2026-11-10', success_crawls: 0, new_records: 0, approved_corrections: 0 },
  { date: '2026-11-11', success_crawls: 2, new_records: 30, approved_corrections: 1 },
  { date: '2026-11-12', success_crawls: 1, new_records: 5, approved_corrections: 0 },
  { date: '2026-11-13', success_crawls: 0, new_records: 0, approved_corrections: 3 },
]

test('百分比只做展示换算，异常值一律 0% 不产生 NaN', () => {
  assert.equal(pctRatio(0.6667), '67%')
  assert.equal(pctRatio(1), '100%')
  assert.equal(pctRatio(0), '0%')
  assert.equal(pctRatio(null), '0%')
  assert.equal(pctRatio(undefined), '0%')
  assert.equal(pctRatio('abc'), '0%')
  assert.equal(pctRatio(Infinity), '0%')
})

test('时间格式化：空值写「从未」，非法值写占位符，不编造时间', () => {
  assert.equal(fmtTime(null), '从未')
  assert.equal(fmtTime(''), '从未')
  assert.equal(fmtTime('not-a-date'), '—')
  assert.match(fmtTime('2026-11-12T10:00:00Z'), /^\d{2}-\d{2} \d{2}:\d{2}$/)
})

test('新鲜度标签区分新鲜 / 过期 / 从未抓取', () => {
  assert.equal(freshLabel({ stale: false }), '新鲜')
  assert.equal(freshLabel({ stale: true, stale_days: 12 }), '12 天')
  assert.equal(freshLabel({ stale: true, stale_days: null }), '从未抓取')
  assert.equal(freshLabel(null), '新鲜')
})

test('下一轮优先级为空时如实说明，不显示伪造的区县', () => {
  assert.equal(priorityText(null), '暂无（各区县均新鲜且无查询热点）')
  assert.equal(priorityText({ next_crawl_priority: [] }), '暂无（各区县均新鲜且无查询热点）')
  assert.equal(priorityText({ next_crawl_priority: [{ district: '福田区' }, { district: '南山区' }] }), '福田区、南山区')
})

test('区县明细只列有真实数据的区县，且限制条数', () => {
  const snapshot = { districts: [
    { district: '光明区', record_count: 0, priority: 0.3 },
    { district: '福田区', record_count: 2, priority: 1.3 },
    { district: '南山区', record_count: 3, priority: 0.4 },
  ] }
  assert.deepEqual(topDistricts(snapshot).map((d) => d.district), ['福田区', '南山区'])
  assert.equal(topDistricts(snapshot, 1).length, 1)
  assert.deepEqual(topDistricts(null), [])
  assert.deepEqual(topDistricts({ districts: 'oops' }), [])
})

test('折线坐标共用纵轴，峰值归一化且不超出画布', () => {
  const g = trendGeometry(trend)
  assert.equal(g.max, 3) // 当日纠错采纳 3 次是最大值
  assert.equal(g.x(0), TREND_PAD)
  assert.equal(g.x(trend.length - 1), TREND_W - TREND_PAD)
  assert.equal(g.y(g.max), TREND_PAD)
  assert.equal(g.y(0), TREND_H - TREND_PAD)
  assert.ok(g.y(1) > g.y(2), '数值越大越靠上')
})

test('折线只画真实事件，没有事件的日子为 0 值、不插点', () => {
  const p = trendPaths(trend)
  assert.match(p.crawls, /^M4\.0,/)
  assert.equal((p.crawls.match(/L/g) || []).length, 3)
  assert.match(p.fixes, /^M4\.0,/)
  const dots = trendDots(trend)
  assert.equal(dots.length, 2) // 只有 success_crawls>0 的两天打点
  assert.equal(trendDots([]).length, 0)
  assert.deepEqual(trendPaths([]), { crawls: '', fixes: '' })
  assert.deepEqual(trendDots(null), [])
})

test('全 0 趋势不产生除零、不产生 NaN 坐标', () => {
  const flat = [
    { date: '2026-11-12', success_crawls: 0, approved_corrections: 0 },
    { date: '2026-11-13', success_crawls: 0, approved_corrections: 0 },
  ]
  assert.equal(trendGeometry(flat).max, 1)
  assert.doesNotMatch(trendPaths(flat).crawls, /NaN|Infinity/)
  assert.equal(trendDots(flat).length, 0)
})

test('api 层暴露两个只读统计接口，且注释说明与旧接口解耦', () => {
  const api = src('../src/api/poi.js')
  assert.match(api, /export function fetchFreshness\(city\)/)
  assert.match(api, /export function fetchClosedLoop\(\)/)
  assert.match(api, /\/poi\/stats\/freshness/)
  assert.match(api, /\/poi\/stats\/closed-loop/)
  assert.match(api, /旧版后端没有这两个路径时不影响原有图表/)
})

test('统计页两张新卡片具备独立三态，且不把完整率说成准确率', () => {
  const view = src('../src/views/StatsView.vue')
  assert.match(view, /数据质量与新鲜度/)
  assert.match(view, /业务闭环量化指标/)
  assert.match(view, /qualityLoading/)
  assert.match(view, /qualityError/)
  assert.match(view, /loadQuality/)
  assert.match(view, /不代表准确率/)
  assert.match(view, /不做插值/)
  assert.match(view, /stale 优先，其次热点/)
  // 新指标失败不得清空原有三张图的数据
  assert.doesNotMatch(view, /qualityError[\s\S]{0,200}bankDensity\.value = \[\]/)
})

test('parsePriceRange 正确解析小区价格区间标签，供图数联动筛选使用', () => {
  assert.deepEqual(parsePriceRange('3万以下'), { priceMin: '', priceMax: '30000' })
  assert.deepEqual(parsePriceRange('3-5万'), { priceMin: '30000', priceMax: '50000' })
  assert.deepEqual(parsePriceRange('5~8万/㎡'), { priceMin: '50000', priceMax: '80000' })
  assert.deepEqual(parsePriceRange('10万以上'), { priceMin: '100000', priceMax: '' })
  assert.deepEqual(parsePriceRange(''), { priceMin: '', priceMax: '' })
  assert.deepEqual(parsePriceRange('未知区间'), { priceMin: '', priceMax: '' })
})
