// 地图框选查询子模块：MouseTool 矩形绘制、并发门闩、范围截断提示与高亮联动。
import { reactive, ref } from 'vue'
import { fetchPointsInBounds } from '../../api/poi.js'
import { describeError } from '../../utils/apiError.js'
import { createRequestGate } from '../../utils/requestGate.js'

export function useMapBoxSelect({
  getMap,
  layers,
  pageError,
  closeNearby,
  closePopup,
  closeSiteAssess,
  onHighlightChange,
}) {
  const boxing = ref(false)
  const box = reactive({
    visible: false,
    loading: false,
    error: '',
    warning: '',
    count: 0,
    banks: [],
    communities: [],
  })
  const boxGate = createRequestGate()
  let mouseTool = null
  let boxDrawHandler = null
  let boxRect = null

  // 光标与选点测算同款：框选模式用十字光标提示「可拖拽框选」（G1）。
  // 个别高德版本没有 setDefaultCursor，失败不阻断框选流程。
  function setCursor(shape) {
    const map = getMap()
    try { if (map && typeof map.setDefaultCursor === 'function') map.setDefaultCursor(shape) } catch { /* ignore */ }
  }

  function hasActiveBox() {
    return Boolean(box.visible || boxRect)
  }

  function highlightBoxed() {
    const ids = new Set([
      ...box.banks.map((b) => `bank:${b.id}`),
      ...box.communities.map((c) => `community:${c.id}`),
    ])
    onHighlightChange(ids)
  }

  function resetHighlight() {
    onHighlightChange(null)
  }

  function stopBoxSelect(clearRect = true) {
    boxing.value = false
    setCursor('default')
    if (mouseTool) {
      try {
        mouseTool.close(clearRect)
      } catch {
        // 忽略关闭异常
      }
    }
    if (clearRect && boxRect) {
      // 覆盖物可能已被地图回收或尚未就绪；清理失败不能阻断后续状态切换
      // （例如从框选直接切到选点测算，曾因 setMap 抛错导致选点模式进不去）
      try { boxRect.setMap(null) } catch { /* 忽略已销毁的覆盖物 */ }
      boxRect = null
    }
  }

  function closeBox() {
    boxGate.invalidate()
    box.visible = false
    box.warning = ''
    if (boxRect) {
      try { boxRect.setMap(null) } catch { /* 忽略已销毁的覆盖物 */ }
      boxRect = null
    }
    resetHighlight()
  }

  async function queryBox(minLng, minLat, maxLng, maxLat, rect) {
    const seq = boxGate.next()
    closeSiteAssess?.()
    if (boxRect) boxRect.setMap(null)
    boxRect = rect
    box.visible = true
    box.loading = true
    box.error = ''
    box.warning = ''
    box.banks = []
    box.communities = []
    box.count = 0
    try {
      const layerStr = [layers.bank && 'bank', layers.community && 'community'].filter(Boolean).join(',')
      const data = await fetchPointsInBounds({
        min_lng: minLng,
        min_lat: minLat,
        max_lng: maxLng,
        max_lat: maxLat,
        layers: layerStr || undefined,
      })
      if (!boxGate.isCurrent(seq)) return
      box.banks = data.banks || []
      box.communities = data.communities || []
      box.count = data.count || 0
      if (data.truncated) {
        box.warning = `范围内点位过多，仅返回前 ${box.count} 条，请缩小框选范围`
      }
      highlightBoxed()
    } catch (e) {
      if (!boxGate.isCurrent(seq)) return
      box.error = '框选查询失败：' + describeError(e)
    } finally {
      if (boxGate.isCurrent(seq)) box.loading = false
    }
  }

  function toggleBoxSelect() {
    if (boxing.value) {
      stopBoxSelect()
      return
    }
    const map = getMap()
    if (!map) {
      pageError.value = '地图尚未加载完成，请稍后再试'
      return
    }
    if (!window.AMap || !window.AMap.MouseTool) {
      pageError.value = '框选组件未就绪，请刷新页面后重试'
      return
    }
    closeNearby()
    closePopup()
    closeSiteAssess?.()
    if (box.visible || boxRect) closeBox()
    boxing.value = true
    setCursor('crosshair')
    if (!mouseTool) {
      mouseTool = new window.AMap.MouseTool(map)
      boxDrawHandler = (event) => {
        const rect = event.obj
        if (!rect || typeof rect.getBounds !== 'function') return
        const bounds = rect.getBounds()
        const sw = bounds.getSouthWest()
        const ne = bounds.getNorthEast()
        stopBoxSelect(false)
        queryBox(sw.getLng(), sw.getLat(), ne.getLng(), ne.getLat(), rect)
      }
      mouseTool.on('draw', boxDrawHandler)
    }
    mouseTool.rectangle({ strokeColor: '#2563eb', fillColor: '#2563eb', fillOpacity: 0.1 })
  }

  function cleanupBoxSelect() {
    boxGate.invalidate()
    if (mouseTool) {
      try {
        if (boxDrawHandler) mouseTool.off('draw', boxDrawHandler)
        mouseTool.close(true)
      } catch {
        // 地图可能已销毁，忽略关闭异常
      }
      mouseTool = null
      boxDrawHandler = null
    }
    if (boxRect) {
      try { boxRect.setMap(null) } catch { /* 忽略已销毁 */ }
      boxRect = null
    }
  }

  return {
    boxing,
    box,
    boxGate,
    hasActiveBox,
    toggleBoxSelect,
    stopBoxSelect,
    queryBox,
    highlightBoxed,
    resetHighlight,
    closeBox,
    cleanupBoxSelect,
  }
}
