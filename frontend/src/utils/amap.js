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
    const script = document.createElement('script')
    script.src = `https://webapi.amap.com/maps?v=2.0&key=${key}&plugin=AMap.DistrictSearch`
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
