// 视野化取点的纯逻辑层（P-F5）。
//
// 背景：首屏以前永远全量拉全城点位（4599 点、约 1MB），后端早已支持
// 视野裁剪（/poi/map 的 min/max_lng/lat）与重要度抽稀（per_district），
// 前端却一次都没用过——moveend 只走本地 supercluster 重渲染。
// 本模块只放「该不该发视野请求、怎么合并结果」的纯判断，不碰地图与网络，
// 便于 node:test 直接覆盖；真正的请求在 useMapView.fetchViewportDetail 里。
//
// 两段式策略（首屏与热力图都不动）：
// 1. 全城视野（zoom < 15）首屏只取「每区县重要度前 50」的代表点：
//    全城 10 个区县 × 每类 50 ≈ 每类 ≤500 条，首屏载荷降约 3/4，
//    而全城缩放下 supercluster 本来就会聚类 + LOD 抽稀，屏上看不出差别；
//    热力图用这份重要度排序的代表样本画密度，形态同样保真。
// 2. 放大到街道级（zoom >= 15）且当前视野不在已补过细节的 bbox 里时，
//    按当前视野发一次 bounds 请求，把视野内全量点按 id 合并进缓存
//    （已在库里的不重复），再重建该层索引。平移/缩放到未补过的视野时
//    再补一次；已补过的视野不再重复请求。
// ETag 协商只走「基准层」（全城/抽稀）那一次；视野请求每次视野都不同，
// 不带 If-None-Match（带了也命中不了，还多一次往返）。

// 街道级细节的缩放阈值：>= 15 才补视野全量；以下用代表点足够。
export const VIEWPORT_DETAIL_ZOOM = 15
// 首屏抽稀密度：每区县每类最多取的重要点数（后端 /poi/map per_district 上限 50）。
export const THINNED_PER_DISTRICT = 50

/** bbox 为 boundsToBbox 的 [west, south, east, north]；outer 是否完全包住 inner。 */
export function bboxContains(outer, inner, tolerance = 1e-9) {
  if (!Array.isArray(outer) || !Array.isArray(inner)) return false
  if (outer.length < 4 || inner.length < 4) return false
  const vals = [...outer, ...inner]
  if (!vals.every((v) => typeof v === 'number' && Number.isFinite(v))) return false
  return (
    outer[0] <= inner[0] + tolerance &&
    outer[1] <= inner[1] + tolerance &&
    outer[2] >= inner[2] - tolerance &&
    outer[3] >= inner[3] - tolerance
  )
}

/**
 * 当前视野是否需要补一次细节请求。
 * @param {object} opts
 * @param {number} opts.zoom 当前缩放级别
 * @param {boolean} opts.thinned 该图层基准是否抽稀过（全量已在内存时永远 false）
 * @param {number[]|null} opts.bbox 当前视野 [west, south, east, north]
 * @param {number[][]} opts.detailBboxes 该图层已补过细节的视野列表
 */
export function shouldFetchDetail({ zoom, thinned, bbox, detailBboxes = [] }) {
  if (!thinned) return false
  if (typeof zoom !== 'number' || !Number.isFinite(zoom)) return false
  if (zoom < VIEWPORT_DETAIL_ZOOM) return false
  if (!Array.isArray(bbox) || bbox.length < 4) return false
  if (!bbox.every((v) => typeof v === 'number' && Number.isFinite(v))) return false
  return !detailBboxes.some((fetched) => bboxContains(fetched, bbox))
}

/**
 * 把视野请求回来的行合并进已有缓存：按 id 去重，已有行保持原顺序与原对象，
 * 新行追加在后。返回新数组（不原地改旧数组，调用方直接替换 cache.rows）。
 */
export function mergeViewportRows(existing, incoming) {
  const base = Array.isArray(existing) ? existing : []
  const next = Array.isArray(incoming) ? incoming : []
  if (!next.length) return base
  const seen = new Set(base.map((r) => r?.id))
  const merged = [...base]
  for (const row of next) {
    if (row == null || row.id == null || seen.has(row.id)) continue
    seen.add(row.id)
    merged.push(row)
  }
  return merged
}
