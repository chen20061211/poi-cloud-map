// 运营页分区定义 + 「当前滚到哪一区」的判定。
//
// 为什么单独抽出来：运营页 8 个功能区纵向堆在一页里，用户抱怨「找不到入口」。
// 分区导航的高亮逻辑最容易写错——粘性导航挡住的顶部区域、区块之间的 16px
// 间隙、滚到底时最后一区还没到顶、锚点顺序与 DOM 不一致，这些边界都在真实
// 滚动里出现过。把它做成纯函数（只吃数字、不碰 DOM），就能在 node:test 里
// 用几行数据覆盖掉，而不是靠在浏览器里手滚一遍碰运气。

/**
 * 分区清单。顺序即页面上的纵向顺序，也是导航 chips 的排列顺序。
 * key 同时作为 DOM 锚点：页面里 `<... data-section="key">`。
 * label 是导航上的中文短词，title 用于按钮的原生提示与读屏补充。
 */
export const ADMIN_SECTIONS = Object.freeze([
  { key: 'token', label: '令牌', title: '管理令牌（仅本次会话）' },
  { key: 'crawl', label: '采集', title: '数据采集控制台' },
  { key: 'price', label: '房价', title: '房价采集控制台' },
  { key: 'new', label: '新增', title: '新增 POI 申请' },
  { key: 'review', label: '审核', title: '纠错审核队列' },
  { key: 'version', label: '版本', title: '数据版本记录' },
  { key: 'edits', label: '编辑记录', title: '人工录入 / 直接编辑记录' },
  { key: 'inactive', label: '停用', title: '已停用记录（可恢复）' },
])

/** 分区 key 列表，渲染导航与断言锚点齐全时都用它，避免两处手写漂移。 */
export const ADMIN_SECTION_KEYS = Object.freeze(ADMIN_SECTIONS.map((s) => s.key))

/**
 * 管理工作台四分组：把 8 个分区按「用户要做的事」归拢，默认只展开一组，
 * 普通访客不必面对 8 块长面板。每个分区必须恰好属于一个分组（有单测钉住），
 * 否则会出现「某个功能在任何分组下都看不到」的静默丢功能。
 */
export const ADMIN_GROUPS = Object.freeze([
  { key: 'review', label: '纠错审核', desc: '审核用户提交的纠错与新增申请（业务闭环核心）', sections: ['review', 'new'] },
  { key: 'crawl', label: '数据采集', desc: '多源 POI 采集、房价采集与任务调度', sections: ['crawl', 'price'] },
  { key: 'maintain', label: '数据维护', desc: '字段编辑留痕与已停用记录恢复', sections: ['edits', 'inactive'] },
  { key: 'system', label: '授权与版本', desc: '管理令牌设置与数据版本留痕', sections: ['token', 'version'] },
])

export const ADMIN_GROUP_KEYS = Object.freeze(ADMIN_GROUPS.map((g) => g.key))
export const DEFAULT_ADMIN_GROUP = 'review'

/** 分区 → 所属分组；未知分区返回 null。 */
export function groupOfSection(sectionKey) {
  const g = ADMIN_GROUPS.find((x) => x.sections.includes(sectionKey))
  return g ? g.key : null
}

/**
 * 当前分组下某分区是否可见。'all' 为「全部展开」模式，兼容原 8 区滚动视图。
 * 非法分组退回默认分组，保证页面永远至少有一组内容可见。
 */
export function isSectionVisible(activeGroup, sectionKey) {
  if (activeGroup === 'all') return true
  const group = ADMIN_GROUP_KEYS.includes(activeGroup) ? activeGroup : DEFAULT_ADMIN_GROUP
  return groupOfSection(sectionKey) === group
}

/** 外部（进度胶囊 / 列表空态 / URL）传入的分组名清洗：只认已知分组与 'all'。 */
export function normalizeAdminGroup(value) {
  if (value === 'all' || ADMIN_GROUP_KEYS.includes(value)) return value
  return DEFAULT_ADMIN_GROUP
}

/**
 * 清洗外部传入的锚点数据：丢掉没有 key / top 不是有限数的项，按 top 升序排列。
 * 排序是必需的——IntersectionObserver 回调、querySelectorAll 的结果都可能乱序，
 * 而「当前区」的判定本质是一次按位置的前缀匹配。
 * 重复 key 只保留第一条，避免同一区块被挂两个锚点时高亮抖动。
 *
 * @param {{key: string, top: number, bottom?: number}[]} entries
 * @returns {{key: string, top: number, bottom: number}[]}
 */
export function normalizeSectionEntries(entries) {
  if (!Array.isArray(entries)) return []
  const seen = new Set()
  const out = []
  for (const entry of entries) {
    if (!entry || typeof entry !== 'object') continue
    const key = typeof entry.key === 'string' ? entry.key : ''
    const top = Number(entry.top)
    if (!key || !Number.isFinite(top)) continue
    if (seen.has(key)) continue
    seen.add(key)
    const bottom = Number(entry.bottom)
    out.push({ key, top, bottom: Number.isFinite(bottom) ? bottom : top })
  }
  // top 相同时用 key 兜底排序，保证同样的输入永远得到同样的结果（测试可重复）
  return out.sort((a, b) => a.top - b.top || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0))
}

/**
 * 选出「视线所在」的分区。
 *
 * 判定规则（刻意保守，宁可停在上一区也不跳区）：
 * 1. 顶部还有内容没滚过去 → 永远是最上面一区，不返回 null；
 * 2. 逐个比较 top，取最后一个 top 不大于视线上沿的分区；
 * 3. 落在两个区块的 16px 间隙里 → 仍算上一区；
 * 4. 已经滚到底 → 直接取最后一区（末区往往比视口矮，上沿永远到不了视线）。
 *
 * @param {{key: string, top: number, bottom?: number}[]} entries 各分区上沿相对滚动容器顶部的偏移
 * @param {number} viewportTop 视线上沿（同样相对滚动容器顶部；粘性导航下方可取导航高度）
 * @param {{atBottom?: boolean}} [options]
 * @returns {string|null} 分区 key；无有效锚点时返回 null
 */
export function pickActiveSection(entries, viewportTop, options = {}) {
  const list = normalizeSectionEntries(entries)
  if (!list.length) return null
  if (options && options.atBottom) return list[list.length - 1].key

  const line = Number(viewportTop)
  // 视线上沿非法（NaN / undefined）时退化成「最上面一区」，导航至少不会空白
  if (!Number.isFinite(line)) return list[0].key

  let active = list[0].key
  for (const item of list) {
    if (item.top <= line) active = item.key
    else break // 已按 top 升序，后面的只会更靠下
  }
  return active
}

/**
 * 是否已滚到容器底部。
 * 留 tolerance 是因为浏览器缩放 / 子像素会让 scrollTop 差 1~2px 到不了满值，
 * 严格相等会导致「永远差一点」，末区高亮就不生效。
 */
export function isScrolledToBottom(scrollTop, clientHeight, scrollHeight, tolerance = 2) {
  const top = Number(scrollTop)
  const view = Number(clientHeight)
  const full = Number(scrollHeight)
  if (!Number.isFinite(top) || !Number.isFinite(view) || !Number.isFinite(full)) return false
  // 内容没有超出容器时不存在「底部」概念，避免空页面被判定成已到底
  if (full <= view) return false
  return top + view >= full - Math.max(0, Number(tolerance) || 0)
}
