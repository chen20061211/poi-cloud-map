// 高德地图 JS API 加载器（动态加载，避免阻塞首屏）
let amapPromise = null

export function loadAMap() {
  if (window.AMap) {
    return Promise.resolve(window.AMap)
  }
  if (amapPromise) {
    return amapPromise
  }

  const key = import.meta.env.VITE_AMAP_KEY || ''
  if (!key) {
    // 故意不缓存 rejected Promise：用户补上 .env 后点「重试」应能立即生效
    return Promise.reject(new Error('未配置高德 Key（请在 .env 中设置 VITE_AMAP_KEY）'))
  }
  // 高德 Web端(JS API) Key 必须搭配安全密钥使用，否则会报 INVALID_USER_SCODE
  const securityJsCode = import.meta.env.VITE_AMAP_SECURITY_CODE || ''
  if (securityJsCode) {
    window._AMapSecurityConfig = { securityJsCode }
  }

  amapPromise = new Promise((resolve, reject) => {
    const script = document.createElement('script')
    // MouseTool：框选查询；Geolocation：浏览器定位；CitySearch：IP 城市兜底定位；
    // Scale：左下角比例尺；HeatMap：热力图可视化。
    // 缩放滑块为自定义 Vue 控件，无需 ToolBar 插件。
    // 注意：MarkerCluster 已弃用（前端改用 supercluster 空间聚类），DistrictSearch 未使用，均不再加载。
    script.src = `https://webapi.amap.com/maps?v=2.0&key=${key}&plugin=AMap.MouseTool,AMap.Geolocation,AMap.CitySearch,AMap.Scale,AMap.HeatMap`
    script.async = true

    // 失败时必须清空缓存并移除坏 script，否则 rejected Promise 会被永久复用，
    // 页面上的「重试」按钮永远无效，只能整页刷新（网络抖动时的真实故障）。
    let settled = false
    const finish = (err) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      amapPromise = null
      if (script.parentNode) script.parentNode.removeChild(script)
      if (err) reject(err)
      else resolve(window.AMap)
    }
    const timer = setTimeout(
      () => finish(new Error('高德地图加载超时（15 秒），请检查网络或 Key 配额')),
      15000,
    )
    script.onload = () => {
      if (window.AMap) finish(null)
      else finish(new Error('高德地图加载失败（脚本已执行但 AMap 未就绪）'))
    }
    script.onerror = () => finish(new Error('高德地图脚本加载失败（请检查网络或 Key 配置）'))
    document.head.appendChild(script)
  })
  return amapPromise
}
