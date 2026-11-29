// B 端任意选点测算商圈子模块：点击地图任意意向位置，绘制半径圆并调用 /poi/site-assess 聚合评估。
import { reactive, ref } from 'vue'
import { fetchSiteAssess } from '../../api/poi.js'
import { describeError } from '../../utils/apiError.js'
import { createRequestGate } from '../../utils/requestGate.js'

export function useMapPointAssess({
  getMap,
  closeBox,
  closeNearby,
  closePopup,
  onHighlightChange,
}) {
  const pickingSite = ref(false)
  const siteAssess = reactive({
    visible: false,
    loading: false,
    error: '',
    warning: '',
    lng: null,
    lat: null,
    radius: 1000,
    count: 0,
    banks: [],
    communities: [],
  })
  const gate = createRequestGate()
  let circleOverlay = null
  let pinOverlay = null

  function clearOverlays() {
    const map = getMap()
    if (map && circleOverlay) {
      try { map.remove(circleOverlay) } catch { /* ignore */ }
    }
    if (map && pinOverlay) {
      try { map.remove(pinOverlay) } catch { /* ignore */ }
    }
    circleOverlay = null
    pinOverlay = null
  }

  function drawOverlays(lng, lat, radius) {
    clearOverlays()
    const map = getMap()
    if (!map || !window.AMap) return
    circleOverlay = new window.AMap.Circle({
      center: [lng, lat],
      radius,
      strokeColor: '#2563eb',
      strokeWeight: 2,
      strokeOpacity: 0.75,
      fillColor: '#2563eb',
      fillOpacity: 0.1,
      zIndex: 60,
    })
    pinOverlay = new window.AMap.Marker({
      position: [lng, lat],
      title: '意向选址点',
      zIndex: 120,
    })
    map.add([circleOverlay, pinOverlay])
  }

  // 光标样式是锦上添花：个别高德版本 / 测试桩没有 setDefaultCursor，
  // 不能让它抛错中断选点模式切换或测算流程。
  function setCursor(shape) {
    const map = getMap()
    try { if (map && typeof map.setDefaultCursor === 'function') map.setDefaultCursor(shape) } catch { /* 光标设置失败不影响业务流程 */ }
  }

  function toggleSitePick() {
    if (pickingSite.value) {
      pickingSite.value = false
      setCursor('default')
      return
    }
    closeBox()
    closeNearby()
    closePopup()
    pickingSite.value = true
    setCursor('crosshair')
  }

  async function assessPoint(lng, lat, radius = siteAssess.radius || 1000) {
    const seq = gate.next()
    pickingSite.value = false
    setCursor('default')
    closeBox()
    closeNearby()
    closePopup()

    siteAssess.visible = true
    siteAssess.loading = true
    siteAssess.error = ''
    siteAssess.warning = ''
    siteAssess.lng = Number(lng)
    siteAssess.lat = Number(lat)
    siteAssess.radius = radius
    siteAssess.banks = []
    siteAssess.communities = []
    siteAssess.count = 0

    drawOverlays(siteAssess.lng, siteAssess.lat, radius)

    try {
      const data = await fetchSiteAssess({ lng: siteAssess.lng, lat: siteAssess.lat, radius })
      if (!gate.isCurrent(seq)) return
      siteAssess.banks = data.banks || []
      siteAssess.communities = data.communities || []
      siteAssess.count = data.count || 0
      siteAssess.warning = data.truncated
        ? '该半径内点位较多，已按距离由近及远截取前 500 条银行/小区展示'
        : ''
      const ids = new Set([
        ...siteAssess.banks.map((b) => `bank:${b.id}`),
        ...siteAssess.communities.map((c) => `community:${c.id}`),
      ])
      onHighlightChange(ids)
    } catch (e) {
      if (!gate.isCurrent(seq)) return
      siteAssess.error = '选点测算失败：' + describeError(e)
    } finally {
      if (gate.isCurrent(seq)) siteAssess.loading = false
    }
  }

  function setSiteRadius(radius) {
    if (siteAssess.lng == null || siteAssess.lat == null) return
    assessPoint(siteAssess.lng, siteAssess.lat, radius)
  }

  function closeSiteAssess() {
    gate.invalidate()
    pickingSite.value = false
    siteAssess.visible = false
    siteAssess.loading = false
    siteAssess.error = ''
    siteAssess.warning = ''
    siteAssess.banks = []
    siteAssess.communities = []
    siteAssess.count = 0
    clearOverlays()
    const map = getMap()
    if (map) map.setDefaultCursor('default')
    onHighlightChange(null)
  }

  function cleanupSiteAssess() {
    gate.invalidate()
    clearOverlays()
  }

  return {
    pickingSite,
    siteAssess,
    toggleSitePick,
    assessPoint,
    setSiteRadius,
    closeSiteAssess,
    cleanupSiteAssess,
  }
}
