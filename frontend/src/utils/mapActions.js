// 卡片与地图弹窗的人性化快捷操作（对标高德地图 / Google Maps / 贝壳找房）：
// 1) 一键外部高德导航链接（GCJ-02 坐标直达，不消耗任何高德 API 配额）；
// 2) 一键复制地址 / 电话 / 分享卡片摘要（兼容非 HTTPS 环境的 fallback）；
// 3) 规范化电话直拨链接（tel:）。

/** 生成高德地图外部定位/导航 URL（纯跳转，零配额）。 */
export function amapNavUrl(item) {
  const lng = Number(item?.lng)
  const lat = Number(item?.lat)
  if (!Number.isFinite(lng) || !Number.isFinite(lat) || (!lng && !lat)) return ''
  const name = encodeURIComponent(String(item?.name || '目标位置'))
  return `https://uri.amap.com/marker?position=${lng.toFixed(6)},${lat.toFixed(6)}&name=${name}`
}

/** 提取可拨打的第一个电话号码，供移动端 <a href="tel:..."> 使用。 */
export function telHref(phone) {
  const raw = String(phone || '').split(/[;,；，/]/)[0].trim()
  const digits = raw.replace(/[^\d+-]/g, '')
  return digits ? `tel:${digits}` : ''
}

/** 生成适合发微信/钉钉的简洁位置信息卡片文本。 */
export function formatShareText(type, item) {
  if (!item) return ''
  const parts = [item.name || '']
  if (item.district || item.address) {
    parts.push(`地址：${[item.district, item.address].filter(Boolean).join(' ')}`)
  }
  if (type === 'bank' && item.phone) parts.push(`电话：${item.phone}`)
  if (type === 'bank' && item.business_hours) parts.push(`营业时间：${item.business_hours}`)
  if (type === 'community' && item.avg_price) {
    parts.push(`参考均价：${(Number(item.avg_price) / 10000).toFixed(1)} 万/㎡`)
  }
  if (type === 'community' && item.built_year) parts.push(`建成：${item.built_year} 年`)
  const nav = amapNavUrl(item)
  if (nav) parts.push(`地图导航：${nav}`)
  return parts.filter(Boolean).join('\n')
}

/** 通用剪贴板复制：优先 Clipboard API，非 HTTPS 环境下优雅回退 execCommand。 */
export async function copyText(text) {
  const content = String(text || '')
  if (!content) return false
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(content)
      return true
    }
  } catch { /* fallback below */ }
  try {
    if (typeof document === 'undefined') return false
    const ta = document.createElement('textarea')
    ta.value = content
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    return !!ok
  } catch {
    return false
  }
}
