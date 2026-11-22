// 「我的位置」定位子模块：优先浏览器/高德精确定位，失败自动降级 IP 城市粗定位。
import { ref } from 'vue'

export async function geoPermissionState() {
  try {
    if (!navigator.permissions?.query) return 'unknown'
    const status = await navigator.permissions.query({ name: 'geolocation' })
    return status.state
  } catch {
    return 'unknown'
  }
}

export function locateErrorText(result, permission, insecure) {
  const msg = result?.message || '未能获取当前位置'
  const tips = []
  if (permission === 'denied') {
    tips.push('定位权限已被拒绝，请在地址栏权限设置里改为允许')
  } else if (permission === 'prompt') {
    tips.push('请在浏览器弹窗中选择「允许」')
  }
  if (insecure) {
    tips.push('当前是 HTTP 访问，精确定位需要 HTTPS 或 localhost')
  }
  return tips.length ? `${msg}（${tips.join('；')}）` : msg
}

export function useMapLocator({ getMap, pageError, mapHint }) {
  const locating = ref(false)
  const myPos = ref(null)
  let geolocation = null
  let myMarker = null
  let myCircle = null

  function showMyLocation(position, accuracy) {
    const map = getMap()
    if (!map) return
    if (myMarker) {
      myMarker.setPosition(position)
    } else {
      myMarker = new window.AMap.Marker({
        position,
        title: '我的位置',
        zIndex: 300,
        label: { content: '我的位置', direction: 'top' },
      })
      myMarker.setMap(map)
    }
    if (accuracy && window.AMap.Circle) {
      if (myCircle) myCircle.setMap(null)
      myCircle = new window.AMap.Circle({
        center: position,
        radius: accuracy,
        strokeColor: '#2563eb',
        strokeWeight: 1,
        fillColor: '#2563eb',
        fillOpacity: 0.1,
      })
      myCircle.setMap(map)
    }
  }

  function locateByIp(prevResult, permission, insecure) {
    const map = getMap()
    if (!window.AMap?.CitySearch || !map) {
      locating.value = false
      pageError.value = '定位失败：' + locateErrorText(prevResult, permission, insecure)
      return
    }
    new window.AMap.CitySearch().getLocalCity((status, result) => {
      locating.value = false
      if (status === 'complete' && result?.bounds) {
        pageError.value = ''
        map.setBounds(result.bounds)
        mapHint.value = `精确定位不可用，已按 IP 切换到「${result.city || '所在城市'}」范围（城市级粗略定位）`
      } else {
        pageError.value = '定位失败：' + locateErrorText(prevResult, permission, insecure)
      }
    })
  }

  async function locate() {
    const map = getMap()
    if (!map) {
      pageError.value = '地图尚未加载完成，请稍后再试'
      return
    }
    if (!window.AMap?.Geolocation) {
      pageError.value = '定位组件未加载完成，请刷新页面重试'
      return
    }
    const insecure = window.isSecureContext === false
    const permission = await geoPermissionState()

    if (!geolocation) {
      geolocation = new window.AMap.Geolocation({
        useNative: !insecure,
        enableHighAccuracy: true,
        timeout: 8000,
        needAddress: false,
        showButton: false,
        showMarker: false,
        showCircle: false,
        panToLocation: false,
        zoomToAccuracy: false,
      })
    }
    locating.value = true
    mapHint.value = ''

    geolocation.getCurrentPosition((status, result) => {
      if (status === 'complete' && result?.position) {
        locating.value = false
        pageError.value = ''
        myPos.value = { lng: result.position.lng, lat: result.position.lat }
        map.setZoomAndCenter(16, result.position)
        showMyLocation(result.position, result.accuracy)
      } else {
        locateByIp(result, permission, insecure)
      }
    })
  }

  function cleanupLocator() {
    if (myMarker) {
      myMarker.setMap(null)
      myMarker = null
    }
    if (myCircle) {
      myCircle.setMap(null)
      myCircle = null
    }
    geolocation = null
  }

  return {
    locating,
    myPos,
    locate,
    locateByIp,
    geoPermissionState,
    locateErrorText,
    showMyLocation,
    cleanupLocator,
  }
}
