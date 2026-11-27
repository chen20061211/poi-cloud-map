// 运营页分区导航的纯函数回归：滚动高亮最容易在边界上出错，
// 这里用固定数据把「顶部 / 中间 / 底部 / 空 / 乱序」全部钉住。
import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
  ADMIN_SECTIONS,
  ADMIN_SECTION_KEYS,
  ADMIN_GROUPS,
  ADMIN_GROUP_KEYS,
  DEFAULT_ADMIN_GROUP,
  groupOfSection,
  isSectionVisible,
  normalizeAdminGroup,
  normalizeSectionEntries,
  pickActiveSection,
  isScrolledToBottom,
} from '../src/utils/adminSections.js'

// 模拟页面：每区高约 400，区块之间有 16 间隙，第一区从 56 开始（粘性导航下方）
const ENTRIES = [
  { key: 'token', top: 56, bottom: 356 },
  { key: 'crawl', top: 372, bottom: 1372 },
  { key: 'price', top: 1388, bottom: 2188 },
  { key: 'new', top: 2204, bottom: 2504 },
]

describe('运营页分区定义', () => {
  it('8 个功能区，key 与中文短词都不重复', () => {
    assert.equal(ADMIN_SECTIONS.length, 8)
    assert.equal(new Set(ADMIN_SECTION_KEYS).size, ADMIN_SECTIONS.length)
    assert.equal(new Set(ADMIN_SECTIONS.map((s) => s.label)).size, ADMIN_SECTIONS.length)
    for (const s of ADMIN_SECTIONS) {
      assert.match(s.key, /^[a-z]+$/)
      assert.ok(s.label.length > 0 && s.label.length <= 4, `chip 文案要短：${s.label}`)
      assert.ok(s.title.length > s.label.length, `${s.key} 缺少完整标题`)
    }
  })

  it('key 顺序与页面纵向顺序一致（令牌 → 采集 → 房价 → … → 停用）', () => {
    assert.deepEqual(ADMIN_SECTION_KEYS, [
      'token', 'crawl', 'price', 'new', 'review', 'version', 'edits', 'inactive',
    ])
  })

  it('AdminView 为每个分区都挂了 data-section 锚点（防止导航点了没反应）', () => {
    const source = readFileSync(new URL('../src/views/AdminView.vue', import.meta.url), 'utf8')
    for (const key of ADMIN_SECTION_KEYS) {
      assert.ok(
        source.includes(`data-section="${key}"`),
        `AdminView 缺少 data-section="${key}" 锚点`,
      )
    }
  })
})

describe('pickActiveSection：滚动位置 → 当前区', () => {
  it('空数组返回 null（不能抛错，页面渲染前也要能跑）', () => {
    assert.equal(pickActiveSection([], 0), null)
    assert.equal(pickActiveSection(null, 0), null)
    assert.equal(pickActiveSection(undefined, 100), null)
  })

  it('顶部：视线在第一区上沿之前，仍高亮第一区而不是空', () => {
    assert.equal(pickActiveSection(ENTRIES, 0), 'token')
    assert.equal(pickActiveSection(ENTRIES, -400), 'token')
  })

  it('正好落在分区上沿：算这一区（边界包含）', () => {
    assert.equal(pickActiveSection(ENTRIES, 372), 'crawl')
    assert.equal(pickActiveSection(ENTRIES, 1388), 'price')
  })

  it('中间：视线在某区内部，返回该区', () => {
    assert.equal(pickActiveSection(ENTRIES, 56), 'token')
    assert.equal(pickActiveSection(ENTRIES, 900), 'crawl')
    assert.equal(pickActiveSection(ENTRIES, 2000), 'price')
  })

  it('落在区块间的 16px 间隙：停在上一区，不跳空', () => {
    assert.equal(pickActiveSection(ENTRIES, 360), 'token')
    assert.equal(pickActiveSection(ENTRIES, 1380), 'crawl')
  })

  it('乱序 entries：先按 top 排序再判定', () => {
    const shuffled = [ENTRIES[2], ENTRIES[0], ENTRIES[3], ENTRIES[1]]
    assert.equal(pickActiveSection(shuffled, 900), 'crawl')
    assert.equal(pickActiveSection(shuffled, 2250), 'new')
    assert.equal(pickActiveSection(shuffled, 0), 'token')
  })

  it('底部：末区上沿还没到视线，用 atBottom 兜到最后一区', () => {
    // 末区只有 300 高，滚到底时它的 top 仍在视线下方
    assert.equal(pickActiveSection(ENTRIES, 2100), 'price')
    assert.equal(pickActiveSection(ENTRIES, 2100, { atBottom: true }), 'new')
    assert.equal(pickActiveSection(ENTRIES, 0, { atBottom: true }), 'new')
  })

  it('脏数据（缺 top / 非数字 / 重复 key）被过滤掉，不影响判定', () => {
    const dirty = [
      { key: 'a', top: 0 },
      null,
      { key: 'b' },
      { key: 'c', top: '400' },
      { key: 'a', top: 900 },
      { top: 100 },
    ]
    assert.deepEqual(normalizeSectionEntries(dirty).map((e) => e.key), ['a', 'c'])
    assert.equal(pickActiveSection(dirty, 500), 'c')
  })

  it('viewportTop 非法时退化为第一区，导航不会整条空掉', () => {
    assert.equal(pickActiveSection(ENTRIES, Number.NaN), 'token')
    assert.equal(pickActiveSection(ENTRIES, undefined), 'token')
  })
})

describe('isScrolledToBottom：末区高亮的触发条件', () => {
  it('未到底 / 正好到底 / 差 1px 到底', () => {
    assert.equal(isScrolledToBottom(0, 800, 2400), false)
    assert.equal(isScrolledToBottom(1590, 800, 2400), false)
    assert.equal(isScrolledToBottom(1600, 800, 2400), true)
    assert.equal(isScrolledToBottom(1599, 800, 2400, 2), true) // 容差容忍子像素误差
  })

  it('内容不足一屏时不算到底（避免短页面把末区误高亮）', () => {
    assert.equal(isScrolledToBottom(0, 800, 800), false)
    assert.equal(isScrolledToBottom(0, 800, 600), false)
  })

  it('非法入参返回 false', () => {
    assert.equal(isScrolledToBottom(Number.NaN, 800, 2400), false)
    assert.equal(isScrolledToBottom(0, undefined, 2400), false)
  })
})

describe('管理工作台四分组：分区无遗漏、不重叠', () => {
  it('8 个分区恰好各归属 1 个分组（防止新增或重构后静默丢失入口）', () => {
    const mapped = ADMIN_GROUPS.flatMap((g) => g.sections)
    assert.equal(mapped.length, ADMIN_SECTION_KEYS.length)
    assert.deepEqual([...mapped].sort(), [...ADMIN_SECTION_KEYS].sort())
    for (const key of ADMIN_SECTION_KEYS) {
      assert.ok(ADMIN_GROUP_KEYS.includes(groupOfSection(key)), `${key} 缺少归属分组`)
    }
    assert.equal(groupOfSection('unknown'), null)
  })

  it('isSectionVisible 与 normalizeAdminGroup 行为正确', () => {
    assert.equal(isSectionVisible('all', 'token'), true)
    assert.equal(isSectionVisible('all', 'crawl'), true)
    assert.equal(isSectionVisible('review', 'review'), true)
    assert.equal(isSectionVisible('review', 'crawl'), false)
    assert.equal(isSectionVisible('invalid_group', 'review'), true) // 回退默认 review
    assert.equal(normalizeAdminGroup('crawl'), 'crawl')
    assert.equal(normalizeAdminGroup('all'), 'all')
    assert.equal(normalizeAdminGroup(''), DEFAULT_ADMIN_GROUP)
    assert.equal(normalizeAdminGroup('nope'), DEFAULT_ADMIN_GROUP)
  })
})
