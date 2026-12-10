// B 端片区选址快评与网点客群画像纯计算模块。
// 所有指标直接从 /poi/bounds 或 /poi/bank/{id}/nearby-communities 返回的真实记录聚合，
// 遵循「不编数据、可复算」原则，无副作用，便于单测验证。

function csvCell(val) {
  let s = val == null ? '' : String(val)
  // 防 CSV 公式注入（Excel / WPS 打开时 = + - @ 开头会被当公式执行）
  if (/^[=+\-@\t\r]/.test(s)) s = `'${s}`
  if (/[",\r\n]/.test(s)) return `"${s.replace(/"/g, '""')}"`
  return s
}

function median(nums) {
  if (!nums.length) return null
  const sorted = [...nums].sort((a, b) => a - b)
  const mid = Math.floor(sorted.length / 2)
  if (sorted.length % 2 === 1) return Math.round(sorted[mid])
  return Math.round((sorted[mid - 1] + sorted[mid]) / 2)
}

function normalizeBrand(bank) {
  const raw = (bank?.bank_type || '').trim()
  if (raw) return raw
  const name = (bank?.name || '').trim()
  const m = name.match(/^([\u4e00-\u9fa5]{2,8}银行)/)
  return m ? m[1] : '其他银行'
}

/**
 * 三因子选址潜力评分的可调权重与公式参数。
 * 供给稀缺度 45% + 客群消费力 35% + 竞对分散度 20%（HHI）。
 * 拆成常量便于答辩时逐项复算，也便于单测锁定口径。
 */
export const POTENTIAL_WEIGHTS = Object.freeze({
  supply: 0.45,
  price: 0.35,
  competition: 0.20,
})

function clampScore(v) {
  if (!Number.isFinite(v)) return 0
  return Math.max(0, Math.min(100, v))
}

/**
 * 多因子可解释选址潜力评分（0–100）。
 *
 * 三个因子全部来自实库可复算指标：
 * - 供给稀缺度：框内小区/网点供需比相对全市均比，>=2 倍得满分；网点空白得满分。
 * - 客群消费力：框内均价相对全市均价，>=1.5 倍得满分；无均价时该项权重重分配。
 * - 竞对分散度：HHI = Σ(品牌网点占比²)，越接近 1 越垄断（低分），越分散越高分。
 *
 * 关键设计：任一项数据缺失不补 0 分冒充，而是把它的权重按比例重分配给可用项，
 * 保证「无均价 / 无银行 / 无全市基准」时评分依然有意义，且不编数据。
 *
 * @param {object} s summarizeBoxSelection 的返回值
 * @param {object} baseline { cityCommunityPerBank, cityAvgPrice } 全市真实基准（来自统计接口）
 * @returns {object|null} 评分拆解；样本为空时返回 null
 */
export function scoreSitePotential(s, baseline = {}) {
  if (!s || (!s.bankCount && !s.communityCount)) return null

  const cityRatio = Number(baseline.cityCommunityPerBank)
  const cityPrice = Number(baseline.cityAvgPrice)
  const hasCityRatio = Number.isFinite(cityRatio) && cityRatio > 0
  const hasCityPrice = Number.isFinite(cityPrice) && cityPrice > 0

  // ① 供给稀缺度：供需比越高说明网点相对越少、越值得布点。
  let supplyScore
  let supplyDetail
  if (s.bankCount === 0) {
    supplyScore = 100
    supplyDetail = '框内暂无银行网点，供给完全空白'
  } else if (hasCityRatio && s.communityPerBank != null) {
    supplyScore = clampScore((s.communityPerBank / cityRatio) * 50)
    supplyDetail = `供需比 ${s.communityPerBank} / 全市 ${cityRatio}，按 2 倍满分归一`
  } else if (s.communityPerBank != null) {
    // 无全市基准时用固定经验锚点 3（高潜阈值）归一，不宣称全市对比。
    supplyScore = clampScore((s.communityPerBank / 3) * 100)
    supplyDetail = `供需比 ${s.communityPerBank}（缺全市基准，按高潜阈值 3 归一）`
  } else {
    supplyScore = 0
    supplyDetail = '无有效供需比'
  }

  // ② 客群消费力：框内均价相对全市均价的分位（线性封顶 1.5 倍）。
  let priceScore = null
  let priceDetail
  if (Number.isFinite(s.avgPrice) && s.avgPrice > 0 && hasCityPrice) {
    priceScore = clampScore((s.avgPrice / cityPrice) / 1.5 * 100)
    priceDetail = `框内均价 ${s.avgPrice} / 全市 ${cityPrice}，按 1.5 倍满分归一`
  } else {
    priceDetail = Number.isFinite(s.avgPrice) && s.avgPrice > 0
      ? '框内有均价但缺全市基准，本项不参与、权重重分配'
      : '框内无可核验均价（如实留空，权重重分配）'
  }

  // ③ 竞对格局分：同时衡量「竞对拥挤度（随网点数衰减）」与「非垄断度（基于 HHI）」。
  // 避免「339 家银行分属 50 品牌」的红海区仅因 HHI 低而拿到满分 100（与 0 银行同分）。
  let competitionScore
  let hhi = null
  let competitionDetail
  if (s.bankCount > 0 && Number.isFinite(s.hhi)) {
    hhi = s.hhi
    const crowdingBase = 100 / (1 + s.bankCount / 8)
    const monopolyFactor = s.bankCount >= 2 ? (0.65 + 0.35 * (1 - hhi)) : 1
    competitionScore = clampScore(crowdingBase * monopolyFactor)
    competitionDetail = `竞对 ${s.bankCount} 家 / ${s.brandCount} 品牌（HHI=${hhi.toFixed(3)}），网点越少且非单一垄断分越高`
  } else if (s.bankCount === 0) {
    competitionScore = 100
    competitionDetail = '框内无竞对网点，无竞争与垄断压力'
  } else {
    competitionScore = 0
    competitionDetail = '竞对数据不足'
  }

  // 权重重分配：缺失项权重按比例分给可用项，不把缺失当 0 分。
  const active = [
    { key: 'supply', weight: POTENTIAL_WEIGHTS.supply, score: supplyScore, detail: supplyDetail },
    { key: 'price', weight: POTENTIAL_WEIGHTS.price, score: priceScore, detail: priceDetail },
    { key: 'competition', weight: POTENTIAL_WEIGHTS.competition, score: competitionScore, detail: competitionDetail },
  ].filter((f) => f.score != null)
  const activeWeight = active.reduce((acc, f) => acc + f.weight, 0)
  const total = active.reduce(
    (acc, f) => acc + f.score * (f.weight / activeWeight), 0,
  )

  const factors = {
    supply: { score: Math.round(supplyScore), weight: POTENTIAL_WEIGHTS.supply, detail: supplyDetail },
    price: priceScore == null
      ? { score: null, weight: POTENTIAL_WEIGHTS.price, detail: priceDetail }
      : { score: Math.round(priceScore), weight: POTENTIAL_WEIGHTS.price, detail: priceDetail },
    competition: {
      score: Math.round(competitionScore), weight: POTENTIAL_WEIGHTS.competition,
      hhi: hhi == null ? null : Number(hhi.toFixed(3)), detail: competitionDetail,
    },
  }

  return {
    total: Math.round(total),
    factors,
    redistributed: activeWeight < 1,
    formula: active.length === 3
      ? '供给45% + 消费力35% + 竞对20%（缺失项按可用权重重分配）'
      : `已按可用项重分配权重（有效权重合计 ${activeWeight.toFixed(2)}）`,
  }
}

/**
 * 聚合框选范围内的银行与小区，生成 B 端「片区选址快评」摘要。
 */
export function summarizeBoxSelection(banks = [], communities = []) {
  const bankList = Array.isArray(banks) ? banks : []
  const commList = Array.isArray(communities) ? communities : []
  const bankCount = bankList.length
  const communityCount = commList.length

  const brandMap = new Map()
  for (const b of bankList) {
    const brand = normalizeBrand(b)
    brandMap.set(brand, (brandMap.get(brand) || 0) + 1)
  }
  const topBrands = [...brandMap.entries()]
    .map(([name, count]) => ({ name, count }))
    .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name, 'zh-CN'))
    .slice(0, 4)
  // HHI 必须基于完整品牌分布（topBrands 只展示前 4，不能拿来算集中度）。
  const hhi = bankCount > 0
    ? [...brandMap.values()].reduce((acc, n) => acc + (n / bankCount) ** 2, 0)
    : null

  const prices = commList
    .map((c) => Number(c?.avg_price))
    .filter((v) => Number.isFinite(v) && v > 0)
  const years = commList
    .map((c) => Number(c?.built_year))
    .filter((v) => Number.isFinite(v) && v >= 1950 && v <= 2035)

  const avgPrice = prices.length ? Math.round(prices.reduce((s, v) => s + v, 0) / prices.length) : null
  const medianPrice = median(prices)
  const minPrice = prices.length ? Math.min(...prices) : null
  const maxPrice = prices.length ? Math.max(...prices) : null
  const avgBuiltYear = years.length ? Math.round(years.reduce((s, v) => s + v, 0) / years.length) : null
  const communityPerBank = bankCount > 0 ? Number((communityCount / bankCount).toFixed(2)) : null

  let diagnosis
  if (bankCount === 0 && communityCount === 0) {
    diagnosis = {
      code: 'empty',
      tone: 'neutral',
      label: '暂无评估样本',
      detail: '框选范围内暂无银行与小区记录，可扩大范围或切换区域',
    }
  } else if (communityCount > 0 && bankCount === 0) {
    diagnosis = {
      code: 'blank',
      tone: 'opportunity',
      label: '网点空白片区',
      detail: `框内覆盖 ${communityCount} 个小区但暂无银行网点，具备优先布点潜力`,
    }
  } else if (communityCount === 0 && bankCount > 0) {
    diagnosis = {
      code: 'commercial',
      tone: 'neutral',
      label: '商务/网点集聚区',
      detail: `框内含 ${bankCount} 家银行（${brandMap.size} 个品牌），暂无住宅小区入库`,
    }
  } else if (communityPerBank >= 3) {
    diagnosis = {
      code: 'opportunity',
      tone: 'opportunity',
      label: '高潜低饱和片区',
      detail: `平均每家网点对应 ${communityPerBank} 个小区，服务供给偏紧，适合新增网点或社区驻点`,
    }
  } else if (communityPerBank <= 1) {
    diagnosis = {
      code: 'saturated',
      tone: 'warn',
      label: '竞对密集区',
      detail: `网点密度高（${bankCount} 家 / ${brandMap.size} 品牌），新设网点需强调差异化服务`,
    }
  } else {
    diagnosis = {
      code: 'balanced',
      tone: 'ok',
      label: '供需相对均衡',
      detail: `平均每家网点对应 ${communityPerBank} 个小区，可结合客群均价与竞对品牌细化选址`,
    }
  }

  return {
    bankCount,
    communityCount,
    brandCount: brandMap.size,
    topBrands,
    pricedCount: prices.length,
    avgPrice,
    medianPrice,
    minPrice,
    maxPrice,
    avgBuiltYear,
    communityPerBank,
    hhi: hhi == null ? null : Number(hhi.toFixed(3)),
    diagnosis,
  }
}

/**
 * 聚合银行周边小区列表，生成「网点服务客群摘要」。
 */
export function summarizeNearbyCommunities(communities = []) {
  const list = Array.isArray(communities) ? communities : []
  const prices = list
    .map((c) => Number(c?.avg_price))
    .filter((v) => Number.isFinite(v) && v > 0)
  const years = list
    .map((c) => Number(c?.built_year))
    .filter((v) => Number.isFinite(v) && v >= 1950 && v <= 2035)
  const dists = list
    .map((c) => Number(c?.distance))
    .filter((v) => Number.isFinite(v) && v >= 0)

  return {
    count: list.length,
    pricedCount: prices.length,
    avgPrice: prices.length ? Math.round(prices.reduce((s, v) => s + v, 0) / prices.length) : null,
    minPrice: prices.length ? Math.min(...prices) : null,
    maxPrice: prices.length ? Math.max(...prices) : null,
    avgBuiltYear: years.length ? Math.round(years.reduce((s, v) => s + v, 0) / years.length) : null,
    nearestM: dists.length ? Math.round(Math.min(...dists)) : null,
  }
}

/**
 * 生成框选片区选址快评 CSV（带 UTF-8 BOM，兼容 Excel 直接打开）。
 */
export function buildBoxAssessmentCsv(summary, banks = [], communities = [], city = '', opts = {}) {
  const lines = []
  lines.push(['片区选址快评摘要', city || '当前城市'].map(csvCell).join(','))
  lines.push(['评估结论', summary.diagnosis?.label || '', summary.diagnosis?.detail || ''].map(csvCell).join(','))
  lines.push([
    '框内银行数', summary.bankCount,
    '竞对品牌数', summary.brandCount,
    '覆盖小区数', summary.communityCount,
    '供需比(小区/网点)', summary.communityPerBank == null ? '无网点' : summary.communityPerBank,
    '参考均价(元/㎡)', summary.avgPrice == null ? '暂无' : summary.avgPrice,
    '平均建成年', summary.avgBuiltYear == null ? '暂无' : summary.avgBuiltYear,
  ].map(csvCell).join(','))
  const potential = scoreSitePotential(summary, opts?.baseline || {})
  if (potential) {
    lines.push(['选址潜力分(0-100)', potential.total].map(csvCell).join(','))
    lines.push(['评分口径', potential.formula].map(csvCell).join(','))
    for (const [key, label] of [['supply', '供给稀缺度'], ['price', '客群消费力'], ['competition', '竞对分散度']]) {
      const f = potential.factors[key]
      lines.push([label, f.score == null ? '不参与(权重重分配)' : f.score, f.detail].map(csvCell).join(','))
    }
  }
  lines.push('')
  lines.push(['类型', '名称', '区县', '品牌/建成年', '参考均价(元/㎡)', '地址', '经度', '纬度'].map(csvCell).join(','))

  for (const b of banks || []) {
    lines.push([
      '银行网点', b.name || '', b.district || '', b.bank_type || '', '',
      b.address || '', b.lng ?? '', b.lat ?? '',
    ].map(csvCell).join(','))
  }
  for (const c of communities || []) {
    lines.push([
      '住宅小区', c.name || '', c.district || '', c.built_year ? `${c.built_year}年` : '',
      c.avg_price || '', c.address || '', c.lng ?? '', c.lat ?? '',
    ].map(csvCell).join(','))
  }
  return `\uFEFF${lines.join('\r\n')}`
}

function escapeHtml(val) {
  return String(val == null ? '' : val)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

/**
 * 生成可直接粘贴至工作群或项目协同工具的结构化选址调研简报。
 */
export function formatAssessmentBrief(summary, opts = {}) {
  const title = opts.title || '片区选址快评简报'
  const city = opts.city || '当前城市'
  const scopeText = opts.radiusM
    ? `意向坐标 (${Number(opts.lng || 0).toFixed(4)}°E, ${Number(opts.lat || 0).toFixed(4)}°N) 方圆 ${opts.radiusM >= 1000 ? `${(opts.radiusM / 1000).toFixed(1)}km` : `${opts.radiusM}m`}`
    : '地图框选评估区域'
  const ratioText = summary.communityPerBank == null ? '网点空白（暂无银行）' : `${summary.communityPerBank} 小区/网点`
  const priceText = summary.avgPrice ? `${(summary.avgPrice / 10000).toFixed(2)} 万/㎡（${summary.pricedCount} 个有价小区）` : '暂无小区均价'
  const yearText = summary.avgBuiltYear ? `${summary.avgBuiltYear} 年` : '暂无'
  const brandsText = summary.topBrands?.length
    ? summary.topBrands.map((b) => `${b.name}(${b.count})`).join('、')
    : '暂无银行竞对'
  const potential = scoreSitePotential(summary, opts.baseline || {})
  const scoreText = potential
    ? `选址潜力分：${potential.total}/100（供给 ${potential.factors.supply.score}/消费力 ${potential.factors.price.score ?? '重分配'}/竞对 ${potential.factors.competition.score}）`
    : '选址潜力分：样本不足，未评分'

  return [
    `【${title} · ${city}】`,
    `评估范围：${scopeText}`,
    `选址结论：${summary.diagnosis?.label || '—'} — ${summary.diagnosis?.detail || ''}`,
    scoreText,
    `核心指标：`,
    `- 银行网点：${summary.bankCount} 家（覆盖 ${summary.brandCount} 个品牌）`,
    `- 住宅小区：${summary.communityCount} 个（平均建成年：${yearText}）`,
    `- 供需比率：${ratioText}`,
    `- 客群均价：${priceText}`,
    `- 主要竞对：${brandsText}`,
    `口径说明：以上数据全部由 POI 云图合规实库实时聚合，非人工编造；可供项目立项与外勤复核参考。`,
  ].join('\n')
}

/**
 * 生成独立的 A4 可打印 HTML 选址评估单（严格 HTML 转义，可用于浏览器另存为 PDF 归档至云盘）。
 */
export function buildPrintableReportHtml(summary, banks = [], communities = [], opts = {}) {
  const title = escapeHtml(opts.title || '片区选址评估单')
  const city = escapeHtml(opts.city || '当前城市')
  const now = escapeHtml(new Date().toLocaleString('zh-CN'))
  const scopeText = opts.radiusM
    ? `意向坐标 (${Number(opts.lng || 0).toFixed(4)}°E, ${Number(opts.lat || 0).toFixed(4)}°N) · 半径 ${opts.radiusM}m`
    : '地图自定义框选区域'
  const potential = scoreSitePotential(summary, opts.baseline || {})
  const scoreBlock = potential
    ? `<div class="score">选址潜力分：<strong>${potential.total}</strong>/100 ｜ 供给 ${potential.factors.supply.score} · 消费力 ${potential.factors.price.score ?? '重分配'} · 竞对 ${potential.factors.competition.score}（${escapeHtml(potential.formula)}）</div>`
    : ''
  const bankRows = (banks || []).slice(0, 30).map((b) => `
    <tr>
      <td>${escapeHtml(b.name)}</td>
      <td>${escapeHtml(b.bank_type || '—')}</td>
      <td>${escapeHtml(b.district || '—')}</td>
      <td>${escapeHtml(b.phone || '—')}</td>
      <td>${b.distance != null ? `${Math.round(b.distance)}m` : '—'}</td>
    </tr>`).join('')
  const commRows = (communities || []).slice(0, 30).map((c) => `
    <tr>
      <td>${escapeHtml(c.name)}</td>
      <td>${escapeHtml(c.district || '—')}</td>
      <td>${c.avg_price ? `${(Number(c.avg_price) / 10000).toFixed(2)} 万/㎡` : '暂无'}</td>
      <td>${c.built_year ? `${escapeHtml(c.built_year)} 年` : '—'}</td>
      <td>${c.distance != null ? `${Math.round(c.distance)}m` : '—'}</td>
    </tr>`).join('')

  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>${title} - ${city}</title>
<style>
  body { font-family: "Microsoft YaHei", "PingFang SC", sans-serif; color: #0f172a; margin: 24px; line-height: 1.5; }
  h1 { font-size: 20px; margin: 0 0 6px; }
  .meta { font-size: 12px; color: #475569; margin-bottom: 16px; }
  .box { border: 1px solid #cbd5e1; border-radius: 8px; padding: 12px 16px; margin-bottom: 16px; background: #f8fafc; }
  .diag { font-size: 15px; font-weight: 700; color: #1d4ed8; margin-bottom: 4px; }
  .score { font-size: 13px; color: #0f172a; margin-top: 8px; padding: 8px 10px; background: #eff6ff; border-radius: 6px; }
  .score strong { font-size: 18px; color: #1d4ed8; }
  .kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin: 12px 0; }
  .kpi { border: 1px solid #e2e8f0; background: #fff; border-radius: 6px; padding: 8px 10px; }
  .kpi span { display: block; font-size: 11px; color: #64748b; }
  .kpi strong { font-size: 16px; }
  h2 { font-size: 14px; margin: 16px 0 8px; border-left: 3px solid #2563eb; padding-left: 8px; }
  table { width: 100%; border-collapse: collapse; font-size: 12px; margin-bottom: 12px; }
  th, td { border: 1px solid #e2e8f0; padding: 6px 8px; text-align: left; }
  th { background: #f1f5f9; }
  .foot { font-size: 11px; color: #64748b; margin-top: 18px; border-top: 1px solid #e2e8f0; padding-top: 8px; }
  @media print { body { margin: 10mm; } }
</style>
</head>
<body>
  <h1>POI 云图 · ${title}（${city}）</h1>
  <div class="meta">评估范围：${escapeHtml(scopeText)} ｜ 生成时间：${now}</div>
  <div class="box">
    <div class="diag">选址诊断：${escapeHtml(summary.diagnosis?.label || '—')}</div>
    <div>${escapeHtml(summary.diagnosis?.detail || '')}</div>
    ${scoreBlock}
    <div class="kpis">
      <div class="kpi"><span>银行网点</span><strong>${summary.bankCount} 家（${summary.brandCount} 品牌）</strong></div>
      <div class="kpi"><span>覆盖小区</span><strong>${summary.communityCount} 个</strong></div>
      <div class="kpi"><span>小区/网点供需比</span><strong>${summary.communityPerBank == null ? '网点空白' : summary.communityPerBank}</strong></div>
      <div class="kpi"><span>客群参考均价</span><strong>${summary.avgPrice ? `${(summary.avgPrice / 10000).toFixed(2)} 万/㎡` : '暂无'}</strong></div>
    </div>
  </div>
  <h2>范围内银行网点（共 ${banks.length} 家${banks.length > 30 ? '，展示前 30 条' : ''}）</h2>
  <table><thead><tr><th>网点名称</th><th>银行品牌</th><th>区县</th><th>联系电话</th><th>距离</th></tr></thead><tbody>${bankRows || '<tr><td colspan="5">范围内暂无银行网点</td></tr>'}</tbody></table>
  <h2>范围内住宅小区（共 ${communities.length} 个${communities.length > 30 ? '，展示前 30 条' : ''}）</h2>
  <table><thead><tr><th>小区名称</th><th>区县</th><th>参考均价</th><th>建成年份</th><th>距离</th></tr></thead><tbody>${commRows || '<tr><td colspan="5">范围内暂无住宅小区</td></tr>'}</tbody></table>
  <div class="foot">口径声明：本评估单由 POI 云图空间情报工作台基于合规入库数据实时计算，供企业选址调研与项目云盘归档使用。</div>
</body>
</html>`
}

export function openPrintableReport(summary, banks, communities, opts = {}) {
  const html = buildPrintableReportHtml(summary, banks, communities, opts)
  const win = window.open('', '_blank', 'width=920,height=740')
  if (!win) return false
  win.document.open()
  win.document.write(html)
  win.document.close()
  win.focus()
  // G16：旧实现 250ms 后无条件 print()，内容大时打印抢跑（空白/半截）。
  // 改为等新窗口文档就绪再打印，load 事件 + 1000ms 兜底双保险，只打一次。
  let printed = false
  const doPrint = () => {
    if (printed || win.closed) return
    printed = true
    try { win.print() } catch { /* 打印窗口已关 */ }
  }
  if (win.document.readyState === 'complete') {
    // document.close() 后通常已 complete；仍留一帧让渲染落定
    if (typeof win.requestAnimationFrame === 'function') {
      win.requestAnimationFrame(() => win.requestAnimationFrame(doPrint))
    } else {
      setTimeout(doPrint, 100)
    }
  } else {
    win.addEventListener('load', doPrint, { once: true })
    setTimeout(doPrint, 1000)
  }
  return true
}
