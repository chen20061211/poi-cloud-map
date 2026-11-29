// 聚合簇质心吸附（Medoid）：把 supercluster 的几何平均质心，吸附到簇内权重最高的真实点位。
// 解决几何质心偶发落到公园/立交桥/水面、视觉定位不贴合真实地标的问题。
//
// 性能约束（用户反馈过拖动卡顿，这里是硬要求）：
// - getLeaves 是本模块唯一的额外开销，因此每个 cluster_id 只算一次并缓存，跨拖动复用；
// - 单帧吸附数量设上限，超出部分退回原几何质心，绝不让全市视野下几十个簇拖慢拖动。
// - 纯函数，无 Vue / 高德依赖，便于单测验证「质心一定是簇内真实点」。

export const DEFAULT_MAX_PER_FRAME = 40

/**
 * 从簇内真实点里选出权重最高者（medoid 近似：max-rank real point）。
 * @param {Array} leaves getLeaves 返回的点，properties 含 rank / raw
 * @returns {{lng:number, lat:number, raw:object}|null}
 */
export function pickMedoid(leaves = []) {
  if (!Array.isArray(leaves) || !leaves.length) return null
  let best = null
  let bestRank = -Infinity
  for (const leaf of leaves) {
    const c = leaf?.geometry?.coordinates
    if (!Array.isArray(c) || !Number.isFinite(c[0]) || !Number.isFinite(c[1])) continue
    const props = leaf.properties || {}
    const rank = Number(props.rank)
    const score = Number.isFinite(rank) ? rank : 0
    // 同权重时取先出现者，保证结果与输入顺序稳定可复现（避免质心跳变）。
    if (score > bestRank) {
      bestRank = score
      best = { lng: c[0], lat: c[1], raw: props.raw ?? null, rank: score }
    }
  }
  return best
}

/**
 * 带缓存的簇质心吸附器。缓存 key 用 kind + cluster_id，buildIndex 重建索引时清空。
 */
export function createMedoidResolver() {
  const cache = new Map()

  return {
    clear() { cache.clear() },
    /**
     * @param kind 'bank' | 'community'
     * @param clusterId supercluster 的 cluster_id
     * @param original [lng, lat] 几何质心（缓存未命中 / 超上限时兜底）
     * @param getLeaves () => leaves 惰性求值：只有真正需要计算时才调用
     * @param budget 本帧剩余可计算名额（外部控制每帧上限）
     * @returns {{point:[number,number], computed:boolean, budgetLeft:number}}
     */
    resolve(kind, clusterId, original, getLeaves, budget) {
      const key = `${kind}:${clusterId}`
      const hit = cache.get(key)
      if (hit) return { point: hit, computed: false, budgetLeft: budget }
      if (budget <= 0) return { point: original, computed: false, budgetLeft: 0 }
      let leaves
      try {
        leaves = getLeaves()
      } catch {
        return { point: original, computed: false, budgetLeft: budget - 0 }
      }
      const medoid = pickMedoid(leaves)
      if (!medoid) return { point: original, computed: false, budgetLeft: budget - 1 }
      const point = [medoid.lng, medoid.lat]
      cache.set(key, point)
      return { point, computed: true, budgetLeft: budget - 1 }
    },
    size() { return cache.size },
  }
}
