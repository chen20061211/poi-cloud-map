// 高德地图 JS API 加载器（动态加载，避免阻塞首屏）
let amapPromise = null

export function loadAMap() {
  if (window.AMap) {
    return Promise.resolve(window.AMap)
  }
  if (amapPromise) {
    return amapPromise
  }
  amapPromise = new Promise((resolve, reject) => {
    const key = import.meta.env.VITE_AMAP_KEY || ''
    if (!key) {
      reject(new Error('未配置高德 Key（请在 .env 中设置 VITE_AMAP_KEY）'))
      return
    }
    // 高德 Web端(JS API) Key 必须搭配安全密钥使用，否则会报 INVALID_USER_SCODE
    const securityJsCode = import.meta.env.VITE_AMAP_SECURITY_CODE || ''
    if (securityJsCode) {
      window._AMapSecurityConfig = { securityJsCode }
    }
    const script = document.createElement('script')
    // MouseTool：框选查询；Geolocation：浏览器定位；CitySearch：IP 城市兜底定位；
    // Scale：左下角比例尺；HeatMap：热力图可视化。
    // 缩放滑块为自定义 Vue 控件，无需 ToolBar 插件。
    // 注意：MarkerCluster 已弃用（前端改用 supercluster 空间聚类），DistrictSearch 未使用，均不再加载。
    script.src = `https://webapi.amap.com/maps?v=2.0&key=${key}&plugin=AMap.MouseTool,AMap.Geolocation,AMap.CitySearch,AMap.Scale,AMap.HeatMap`
    script.async = true
    script.onload = () => {
      if (window.AMap) {
        resolve(window.AMap)
      } else {
        reject(new Error('高德地图加载失败'))
      }
    }
    script.onerror = () => reject(new Error('高德地图脚本加载失败'))
    document.head.appendChild(script)
  })
  return amapPromise
}
