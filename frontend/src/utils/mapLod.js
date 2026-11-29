// 地图按缩放级别分级抽稀（LOD）纯函数：
// - 全市远景（Z<=12）：按「代表性权重 + 空间网格均衡」每层保留 24~32 个代表点/密集簇，
//   既保留全城分布轮廓又大幅减少 DOM Marker 数量，提升拖动流畅度；
// - 片区中景（Z13~14）：放宽到每层 60~90 个；
// - 街道近景（Z>=15）：不设上限，全量渲染当前视野内的银行与小区。

/**
 * 根据缩放级别返回单图层同屏最大展示点数。
 */
export function lodBudgetForZoom(zoom) {
  const z = Number(zoom)
  if (!Number.isFinite(z)) return 32
  if (z <= 11) return 24
  if (z <= 12) return 32
  if (z <= 13) return 60
  if (z <= 14) return 90
  return Infinity
}

function featureScore(f) {
  const p = f?.properties || {}
  if (p.cluster === true) {
    // 聚合簇代表密集区域：优先按包含点数排序，再用内部最高权重打破平局
    return (p.point_count || 2) * 1_000_000 + (Number(p.rank) || 0)
  }
  return Number(p.rank) || 0
}

function isHighlightedFeature(f, kind, highlightIds) {
  if (!highlightIds || !highlightIds.size) return false
  const p = f?.properties || {}
  if (p.cluster === true) return false
  return highlightIds.has(`${kind}:${p.id}`)
}

/**
 * 对 supercluster 输出的当前视野点集执行分级抽稀。
 * 保证：① 高亮命中点绝不被丢弃；② 空间网格内各区域至少保留 1 个最高权重代表点，避免全挤在市中心。
 */
export function selectRepresentativeClusters(
  clusters,
  { zoom = 12, bbox = null, highlightIds = null, kind = 'bank' } = {},
) {
  if (!Array.isArray(clusters) || !clusters.length) {
    return { items: [], thinned: false }
  }
  const budget = lodBudgetForZoom(zoom)
  if (!Number.isFinite(budget) || clusters.length <= budget) {
    return { items: clusters, thinned: false }
  }

  const mustKeep = []
  const candidates = []
  for (const f of clusters) {
    if (isHighlightedFeature(f, kind, highlightIds)) mustKeep.push(f)
    else candidates.push(f)
  }

  // 高亮集合本身已达到或超过上限时，只保留高亮 + 不丢高亮
  const remainingBudget = Math.max(0, budget - mustKeep.length)
  if (remainingBudget === 0) {
    return { items: mustKeep, thinned: candidates.length > 0 }
  }

  // 按代表性得分降序排列
  const ranked = candidates
    .map((f) => ({ f, score: featureScore(f) }))
    .sort((a, b) => b.score - a.score)

  const selected = [...mustKeep]
  const pickedSet = new Set()

  // 第一轮：空间网格均衡挑选（每个网格选得分最高的 1 个代表点）
  const hasBbox = Array.isArray(bbox) && bbox.length === 4 && bbox[2] > bbox[0] && bbox[3] > bbox[1]
  if (hasBbox) {
    const cols = zoom <= 12 ? 6 : 8
    const rows = zoom <= 12 ? 4 : 6
    const [west, south, east, north] = bbox
    const cellBest = new Map()

    for (const entry of ranked) {
      const coords = entry.f?.geometry?.coordinates
      if (!Array.isArray(coords) || coords.length < 2) continue
      const cx = Math.min(cols - 1, Math.max(0, Math.floor(((coords[0] - west) / (east - west)) * cols)))
      const cy = Math.min(rows - 1, Math.max(0, Math.floor(((coords[1] - south) / (north - south)) * rows)))
      const cellKey = `${cx}:${cy}`
      if (!cellBest.has(cellKey)) {
        cellBest.set(cellKey, entry)
      }
    }

    const gridPicks = [...cellBest.values()].sort((a, b) => b.score - a.score)
    for (const entry of gridPicks) {
      if (selected.length >= budget) break
      selected.push(entry.f)
      pickedSet.add(entry.f)
    }
  }

  // 第二轮：若预算仍有空余，按全局代表性得分补齐
  for (const entry of ranked) {
    if (selected.length >= budget) break
    if (pickedSet.has(entry.f)) continue
    selected.push(entry.f)
    pickedSet.add(entry.f)
  }

  return {
    items: selected,
    thinned: selected.length < clusters.length,
  }
}
