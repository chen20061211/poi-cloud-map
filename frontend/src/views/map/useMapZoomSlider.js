// 右侧缩放滑块子模块：连续拖动映射到 zoom，滚轮/双击缩放反向同步滑块位置。
import { ref } from 'vue'

export const ZOOM_MIN = 3
export const ZOOM_MAX = 20

export function zoomToPct(z) {
  const clamped = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, z))
  return ((clamped - ZOOM_MIN) / (ZOOM_MAX - ZOOM_MIN)) * 100
}

export function pctToZoom(p) {
  const z = ZOOM_MIN + (p / 100) * (ZOOM_MAX - ZOOM_MIN)
  return Math.round(z)
}

export function useMapZoomSlider({ getMap }) {
  const zoomPct = ref(53)
  const sliderEl = ref(null)
  let sliderDragging = false

  function syncZoomSlider() {
    const map = getMap()
    if (!map) return
    zoomPct.value = zoomToPct(map.getZoom())
  }

  function zoomBy(delta) {
    const map = getMap()
    if (!map) return
    map.setZoom((map.getZoom() || 12) + delta)
  }

  function applySliderDrag(e) {
    const el = sliderEl.value
    const map = getMap()
    if (!el || !map) return
    const rect = el.getBoundingClientRect()
    const ratio = 1 - (e.clientY - rect.top) / rect.height
    const pct = Math.min(100, Math.max(0, ratio * 100))
    zoomPct.value = pct
    map.setZoom(pctToZoom(pct))
  }

  function onSliderMove(e) {
    if (sliderDragging) applySliderDrag(e)
  }

  function onSliderUp() {
    sliderDragging = false
    window.removeEventListener('pointermove', onSliderMove)
    window.removeEventListener('pointerup', onSliderUp)
  }

  function onSliderDown(e) {
    if (!getMap()) return
    sliderDragging = true
    applySliderDrag(e)
    window.addEventListener('pointermove', onSliderMove)
    window.addEventListener('pointerup', onSliderUp)
  }

  function cleanupZoomSlider() {
    sliderDragging = false
    window.removeEventListener('pointermove', onSliderMove)
    window.removeEventListener('pointerup', onSliderUp)
  }

  return {
    ZOOM_MIN,
    ZOOM_MAX,
    zoomPct,
    sliderEl,
    zoomToPct,
    pctToZoom,
    syncZoomSlider,
    zoomBy,
    onSliderDown,
    onSliderMove,
    onSliderUp,
    applySliderDrag,
    cleanupZoomSlider,
  }
}
