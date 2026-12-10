import test from 'node:test'
import assert from 'node:assert/strict'
import {
  formatPriceSource, isExternal, FALLBACK_BADGE, FALLBACK_HINT,
} from '../src/utils/priceSource.js'

const sample = {
  baseline_id: 'shenzhen-plates-2026-10-v2',
  as_of: '2026-10',
  structure_as_of: '2024',
  period_label: '2026-10',
  badge: '来源 · 乐有家月报校准',
  headline: '以 2024 年 6.30 万/㎡ 与 2026-10 5.64 万/㎡ 双期公开锚点整体校准。',
  calibration_factor: 0.8952,
  price_kind: '二手住宅常见价格带（非成交均价、非实时挂牌价、非官方发布值）',
  doc_path: 'docs/房价数据口径与来源登记.md',
  anchors: [
    { period: '2024', value: '6.30 万元/㎡', source: '乐有家 2024 年报', url: 'https://example.org/a', role: '基准期锚点' },
    { period: '2026-10', value: '5.64 万元/㎡', source: '乐有家 11-01 月报', url: 'https://example.org/b', role: '最新期锚点' },
  ],
  sources: [
    { layer: 'L1', name: '住建局月度信息', url: 'https://example.org/c', provides: '网签量', not_provides: '不发布板块级均价' },
    { layer: 'L3', name: '本项目板块表', url: 'backend/app/data/shenzhen_plates.py', provides: '价格带', not_provides: '非官方发布' },
  ],
  caveats: ['住建部门月报不发布逐板块均价区间。', '非成交均价、非实时挂牌价。'],
}

test('登记视图被完整整理成 UI 结构，机构名与数值全部来自后端', () => {
  const r = formatPriceSource(sample)
  assert.equal(r.loaded, true)
  assert.equal(r.badge, '来源 · 乐有家月报校准')
  assert.equal(r.period, '2026-10')
  assert.equal(r.factor, '0.8952')
  assert.equal(r.baselineId, 'shenzhen-plates-2026-10-v2')
  assert.equal(r.anchors.length, 2)
  assert.equal(r.anchors[1].period, '2026-10')
  assert.equal(r.sources.length, 2)
  assert.equal(r.caveats.length, 2)
  assert.equal(r.docPath, 'docs/房价数据口径与来源登记.md')
  assert.match(r.headline, /双期公开锚点/)
})

test('本地源码路径与非 https 协议一律不当外链，避免打开可疑地址', () => {
  assert.equal(isExternal('https://example.org/x'), true)
  assert.equal(isExternal('backend/app/data/shenzhen_plates.py'), false)
  assert.equal(isExternal('javascript:alert(1)'), false)
  assert.equal(isExternal(null), false)

  const r = formatPriceSource(sample)
  assert.equal(r.sources[0].url, 'https://example.org/c')
  assert.equal(r.sources[1].url, '', 'L3 是本地文件，不能渲染成链接')
  assert.equal(r.anchors[0].url, 'https://example.org/a')
})

test('接口未就绪 / 异常类型时给出如实兜底，绝不编造来源', () => {
  for (const bad of [null, undefined, {}, [], 'oops', 42]) {
    const r = formatPriceSource(bad)
    assert.equal(r.loaded, false)
    assert.equal(r.badge, FALLBACK_BADGE)
    assert.equal(r.headline, FALLBACK_HINT)
    assert.deepEqual(r.anchors, [])
    assert.deepEqual(r.sources, [])
    assert.equal(r.period, '', '兜底时不能显示一个没有依据的期号')
  }
})

test('残缺字段被容错过滤，不会渲染出空条目或 undefined', () => {
  const r = formatPriceSource({
    baseline_id: 'x',
    badge: null,
    anchors: [{ value: '缺期号' }, { period: '2026-10', url: 'javascript:alert(1)' }, null],
    sources: [{ layer: 'L2' }, { name: '可用来源', url: 'http://insecure.example' }],
    caveats: ['有效边界', '', null],
  })
  assert.equal(r.loaded, true)
  assert.equal(r.badge, FALLBACK_BADGE)
  assert.equal(r.anchors.length, 1)
  assert.equal(r.anchors[0].url, '', 'http 与 javascript 都不放行')
  assert.equal(r.sources.length, 1)
  assert.equal(r.sources[0].url, '', 'http 不外链')
  assert.deepEqual(r.caveats, ['有效边界'])
  assert.equal(r.factor, '')
})

test('P2：staleness 透传——过期时带警告与下期刷新日，未过期时 stale 为 false', () => {
  const stale = formatPriceSource({
    baseline_id: 'x',
    staleness: {
      as_of: '2026-10', age_days: 62, stale: true, stale_after_days: 45,
      next_refresh_due: '2026-12-15',
      warning: '最新公开锚点为 2026-10，已过期 62 天（超过 45 天阈值），估算仍用旧锚点校准，请按月度刷新制度换数。',
      refresh_schedule: '每月 5 日前刷新',
    },
  })
  assert.equal(stale.staleness.stale, true)
  assert.equal(stale.staleness.ageDays, 62)
  assert.equal(stale.staleness.nextRefreshDue, '2026-12-15')
  assert.match(stale.staleness.warning, /已过期 62 天/)

  const fresh = formatPriceSource({
    baseline_id: 'x',
    staleness: { as_of: '2026-10', age_days: 40, stale: false, warning: '' },
  })
  assert.equal(fresh.staleness.stale, false)
  assert.equal(fresh.staleness.warning, '')

  // 老接口无 staleness 字段时不抛错，默认不过期
  const legacy = formatPriceSource({ baseline_id: 'x' })
  assert.equal(legacy.staleness.stale, false)
  assert.equal(legacy.staleness.ageDays, null)
})
