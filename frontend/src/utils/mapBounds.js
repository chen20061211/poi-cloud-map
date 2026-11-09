/**
 * 高德地图视野 → supercluster 查询用的 [west, south, east, north] bbox。
 *
 * 缩放动画中 / 地图容器尺寸为 0 时，getBounds() 可能返回 null、缺西南或东北角，
 * 角点坐标也可能是 NaN。返回 null 时调用方必须**保留现有点位并稍后重试**，
 * 不能当成「空视野」继续渲染：旧实现那样做会把整张地图的点一次性清空，
 * 用户看到的就是「搜索 / 缩放后地图卡一下、点全没了」，而且不会自动恢复。
 */
export function boundsToBbox(bounds) {
  if (!bounds) return null
  try {
    const sw = typeof bounds.getSouthWest === 'function' ? bounds.getSouthWest() : null
    const ne = typeof bounds.getNorthEast === 'function' ? bounds.getNorthEast() : null
    if (!sw || !ne) return null
    const vals = [sw.getLng?.(), sw.getLat?.(), ne.getLng?.(), ne.getLat?.()]
    return vals.every((v) => typeof v === 'number' && Number.isFinite(v)) ? vals : null
  } catch (e) {
    // 地图正在缩放 / 已销毁，角点访问可能抛错，同样按「视野暂不可读」处理
    return null
  }
}
