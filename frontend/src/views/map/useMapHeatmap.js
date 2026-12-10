// 小区均价热力图子模块：Canvas 能力检测、AMap.HeatMap 按需加载与失败自动关闭。
import { ref } from 'vue'

export function canvasSupported() {
  try {
    const c = document.createElement('canvas')
    return !!(c.getContext && c.getContext('2d'))
  } catch {
    return false
  }
}

export function useMapHeatmap({ getMap, layers, getCommunities, getBanks, loadPoints, mapHint }) {
  const showHeatmap = ref(false)
  const heatmapMode = ref('price') // 'price' = 小区均价热力 | 'bank' = 银行网点密度热力
  let heatmap = null
  let heatmapLoading = false
  let heatmapAvailable = true

  function clearHeatmap() {
    if (!heatmap) return
    try {
      if (typeof heatmap.hide === 'function') heatmap.hide()
      heatmap.setMap(null)
    } catch {
      // 销毁失败不影响主链路
    }
    heatmap = null
  }

  function updateHeatmap() {
    const map = getMap()
    if (!map || !showHeatmap.value || !heatmapAvailable) return

    const AMapNS = window.AMap
    if (!AMapNS) return

    if (!AMapNS.HeatMap) {
      if (heatmapLoading) return
      heatmapLoading = true
      try {
        map.plugin(['AMap.HeatMap'], () => {
          heatmapLoading = false
          if (showHeatmap.value) updateHeatmap()
        })
      } catch {
        heatmapLoading = false
        heatmapAvailable = false
        showHeatmap.value = false
        mapHint.value = '热力图插件加载失败，已自动关闭，可正常使用点位图层'
      }
      return
    }

    const isBankMode = heatmapMode.value === 'bank'
    // F2：热力数据只取对应图层开启时的数据。图层被关掉后即使 showHeatmap
    // 仍为 true（例如先有关闭路径漏关），这里也不再用缓存画热力。
    const needLayer = isBankMode ? 'bank' : 'community'
    if (!layers[needLayer]) {
      clearHeatmap()
      showHeatmap.value = false
      return
    }
    const heatmapData = isBankMode
      ? (typeof getBanks === 'function' ? getBanks() : [])
          .filter((b) => b.lng && b.lat)
          .map((b) => ({ lng: b.lng, lat: b.lat, count: 1 }))
      : getCommunities()
          .filter((c) => c.lng && c.lat && c.avg_price)
          .map((c) => ({ lng: c.lng, lat: c.lat, count: c.avg_price / 10000 }))

    if (heatmapData.length === 0) {
      // G3：无数据时只清热力不够，图例（v-if="showHeatmap"）会空挂在
      // 地图上。直接关掉 showHeatmap，让图例一起消失。
      clearHeatmap()
      showHeatmap.value = false
      return
    }

    try {
      if (!heatmap) {
        heatmap = new AMapNS.HeatMap(map, {
          radius: 30,
          opacity: [0, 0.8],
          zIndex: 50,
          gradient: {
            0.0: '#3b82f6',
            0.25: '#0d9488',
            0.5: '#facc15',
            0.75: '#f97316',
            1.0: '#dc2626',
          },
        })
      }
      if (isBankMode) {
        heatmap.setDataSet({ data: heatmapData, max: 6 })
      } else {
        const maxPrice = Math.max(...heatmapData.map((d) => d.count))
        heatmap.setDataSet({
          data: heatmapData,
          max: Math.max(8, Math.ceil(maxPrice)),
        })
      }
    } catch {
      heatmapAvailable = false
      showHeatmap.value = false
      clearHeatmap()
      mapHint.value = '热力图初始化失败，已自动关闭，可正常使用点位图层'
    }
  }

  function toggleHeatmap() {
    if (showHeatmap.value) {
      showHeatmap.value = false
      clearHeatmap()
      return
    }
    if (!heatmapAvailable || !canvasSupported()) {
      heatmapAvailable = false
      mapHint.value = '当前浏览器不支持热力图所需的 Canvas，已自动关闭'
      return
    }
    showHeatmap.value = true
    const needLayer = heatmapMode.value === 'bank' ? 'bank' : 'community'
    if (!layers[needLayer]) {
      layers[needLayer] = true
      loadPoints()
    } else {
      updateHeatmap()
    }
  }

  function setHeatmapMode(mode) {
    if (mode !== 'price' && mode !== 'bank') return
    if (heatmapMode.value === mode) return
    heatmapMode.value = mode
    if (!showHeatmap.value) return
    const needLayer = mode === 'bank' ? 'bank' : 'community'
    if (!layers[needLayer]) {
      layers[needLayer] = true
      loadPoints()
    } else {
      updateHeatmap()
    }
  }

  return {
    showHeatmap,
    heatmapMode,
    canvasSupported,
    toggleHeatmap,
    setHeatmapMode,
    updateHeatmap,
    clearHeatmap,
  }
}
