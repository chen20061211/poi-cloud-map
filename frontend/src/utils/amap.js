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
    // Geolocation：定位到用户当前位置（浏览器定位 + 高德网络定位）
    // CitySearch：IP 城市级定位，作为精确定位不可用时的兜底
    // MarkerCluster：点聚合，几千个 POI 直接铺 DOM Marker 会卡死首屏
    script.src = `https://webapi.amap.com/maps?v=2.0&key=${key}&plugin=AMap.DistrictSearch,AMap.MouseTool,AMap.Geolocation,AMap.CitySearch,AMap.MarkerCluster`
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
