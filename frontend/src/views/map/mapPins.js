// 地图图钉图标工厂、标记键生成与银行网点层级权重（纯工具函数，与 Vue 状态解耦）。

export function bankRank(name) {
  const n = name || ''
  if (n.includes('总行')) return 4
  if (n.includes('分行')) return 3
  if (n.includes('支行') || n.includes('营业厅')) return 2
  return 1
}

export function markerKey(p) {
  // 聚合簇与单点分开；坐标参与 key，避免同一 cluster_id 在别处复用了旧位置
  const lng = Number(p.lng || 0).toFixed(6)
  const lat = Number(p.lat || 0).toFixed(6)
  return p.isCluster
    ? `${p._type}:c:${p.clusterId}:${lng}:${lat}`
    : `${p._type}:p:${p._raw?.id ?? ''}:${lng}:${lat}`
}

// 自定义图钉：银行=品蓝，小区=青；active=true 叠加琥珀描边与光晕用于列表悬停/聚焦强调
export function pinIcon(kind, active = false) {
  const isBank = kind === 'bank'
  const color = isBank ? '#2563eb' : '#0d9488'
  const glyph = isBank
    ? '<path d="M11.4 11.6L14 14.2l2.6-2.6M14 14.4v5M11.9 16h4.2M11.9 17.6h4.2" stroke="#f0f6ff" stroke-width="1.6" stroke-linecap="round" fill="none"/>'
    : '<path d="M10.9 16.5l3.1-2.7 3.1 2.7M11.6 16.1v3h4.8v-3" stroke="#f0f6ff" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
  const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="28" height="38" viewBox="0 0 28 38">'
    + '<defs><filter id="s" x="-20%" y="-20%" width="140%" height="150%">'
    + '<feDropShadow dx="0" dy="1.5" stdDeviation="1.2" flood-color="#0f172a" flood-opacity="0.35"/>'
    + '</filter></defs>'
    + (active
      ? '<circle cx="14" cy="14" r="13" fill="#f59e0b" fill-opacity="0.18"/>'
      : '')
    + `<g filter="url(#s)"><path d="M14 2C7.4 2 2.2 7.2 2.2 13.8 2.2 23 12.9 32.4 14 33.9 15.1 32.4 25.8 23 25.8 13.8 25.8 7.2 20.6 2 14 2Z" fill="${color}" stroke="${active ? '#f59e0b' : '#ffffff'}" stroke-width="${active ? 2.6 : 1.6}"/>${glyph}</g></svg>`
  return new window.AMap.Icon({
    size: new window.AMap.Size(28, 38),
    image: 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg),
    imageSize: new window.AMap.Size(28, 38),
  })
}

export function createPinIconCache() {
  let normal = null
  let active = null

  function getPinIcons() {
    if (!normal) {
      normal = { bank: pinIcon('bank'), community: pinIcon('community') }
    }
    return normal
  }

  function getActivePinIcons() {
    if (!active) {
      active = { bank: pinIcon('bank', true), community: pinIcon('community', true) }
    }
    return active
  }

  return { getPinIcons, getActivePinIcons }
}
