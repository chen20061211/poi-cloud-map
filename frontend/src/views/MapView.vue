<template>
  <div class="map-view">
    <!-- 地图容器 -->
    <div ref="mapEl" class="map-canvas"></div>

    <!-- 图层切换 -->
    <div class="layer-switch" role="group" aria-label="图层切换">
      <button
        class="layer-btn"
        :class="{ on: layers.bank }"
        :aria-pressed="layers.bank"
        title="显示 / 隐藏银行网点"
        @click="toggleLayer('bank')"
      >
        <span class="dot bank"></span> 银行
      </button>
      <button
        class="layer-btn"
        :class="{ on: layers.community }"
        :aria-pressed="layers.community"
        title="显示 / 隐藏小区"
        @click="toggleLayer('community')"
      >
        <span class="dot community"></span> 小区
      </button>
      <button class="layer-btn ghost" title="重置地图视角" aria-label="重置视图" @click="resetView">重置视图</button>
      <button
        class="layer-btn box"
        :class="{ active: boxing }"
        :aria-pressed="boxing"
        title="框选查询：在地图上拖动矩形选择范围内点位"
        @click="toggleBoxSelect"
      >
        框选查询
      </button>
    </div>

    <!-- 空状态提示：两个图层全关或区域内暂无数据 -->
    <div v-if="mapHint && !pageError && !loading" class="map-hint" role="status">
      {{ mapHint }}
    </div>

    <!-- 全局错误态：用 Vue 状态渲染，不再使用 innerHTML -->
    <div v-if="pageError" class="map-error" role="alert">
      <span class="err-text">{{ pageError }}</span>
      <button class="mini-btn" title="重新加载" @click="retry">重试</button>
      <button class="close" aria-label="关闭提示" @click="pageError = ''">×</button>
    </div>

    <!-- 信息弹窗（自定义，尽量跟随 marker 的像素位置） -->
    <div v-if="popup.visible" class="info-popup" :style="popup.style">
      <button class="close" aria-label="关闭弹窗" @click="popup.visible = false">×</button>
      <template v-if="popup.type === 'bank'">
        <h4>{{ popup.data.name }}</h4>
        <p class="tag" v-if="popup.data.bank_type">{{ popup.data.bank_type }}</p>
        <p v-if="popup.data.address">📍 {{ popup.data.address }}</p>
        <p v-if="popup.data.phone">📞 {{ popup.data.phone }}</p>
        <p v-if="popup.data.service_type">🏦 {{ popup.data.service_type }}</p>
        <p v-if="popup.data.business_hours">🕒 {{ popup.data.business_hours }}</p>
        <p v-if="popup.data.district">🗺️ {{ popup.data.district }}</p>
        <button class="mini-btn" title="查看该银行周边小区" @click="showNearby('bank', popup.data)">查看周边小区</button>
      </template>
      <template v-else>
        <h4>{{ popup.data.name }}</h4>
        <p v-if="popup.data.avg_price">
          💰 均价 {{ (popup.data.avg_price / 10000).toFixed(1) }}万/㎡
          <span v-if="popup.data.source === 'estimated'" class="est" title="测算值，非官方成交价">测算</span>
        </p>
        <p v-if="popup.data.built_year">🏗️ {{ popup.data.built_year }} 年建成</p>
        <p v-if="popup.data.property_fee">🧾 物业费 {{ popup.data.property_fee }} 元/㎡·月</p>
        <p v-if="popup.data.facility_types?.length">
          🏪 周边配套 {{ popup.data.facility_types.join(' · ') }}
        </p>
        <p v-if="popup.data.district">🗺️ {{ popup.data.district }}</p>
        <p v-if="popup.data.address">📍 {{ popup.data.address }}</p>
        <button class="mini-btn" title="查看该小区周边银行" @click="showNearby('community', popup.data)">查看周边银行</button>
      </template>
    </div>

    <!-- 关联查询结果面板 -->
    <div v-if="nearby.visible" class="nearby-panel" role="region" :aria-label="nearby.title">      <div class="nearby-head">
        <strong>{{ nearby.title }}</strong>
        <button class="close" aria-label="关闭面板" @click="nearby.visible = false">×</button>
      </div>
      <div class="nearby-list" role="list" aria-label="周边结果列表">
        <!-- 加载态 -->
        <p v-if="nearby.loading" class="empty">正在查询周边数据…</p>
        <!-- 错误态 -->
        <div v-else-if="nearby.error" class="nearby-error" role="alert">
          <p>{{ nearby.error }}</p>
          <button class="mini-btn" title="重新查询" @click="retryNearby">重试</button>
        </div>
        <!-- 空态 -->
        <p v-else-if="!nearby.items.length" class="empty">附近暂时没有找到相关点位，换个点试试吧</p>
        <!-- 数据列表 -->
        <template v-else>
          <div v-for="item in nearby.items" :key="item.id" class="nearby-item" role="listitem">
            <span class="n-name">{{ item.name }}</span>
            <span class="n-dist">{{ (item.distance / 1000).toFixed(2) }}km</span>
          </div>
        </template>
      </div>
    </div>

    <!-- 框选结果面板 -->
    <div v-if="box.visible" class="nearby-panel box-panel" role="region" aria-label="框选查询结果">
      <div class="nearby-head">
        <strong>框选结果（{{ box.count }} 个点位）</strong>
        <button class="close" aria-label="关闭面板" @click="closeBox">×</button>
      </div>
      <div class="nearby-list" role="list" aria-label="框选结果列表">
        <p v-if="box.loading" class="empty">正在查询框选范围内的点位…</p>
        <div v-else-if="box.error" class="nearby-error" role="alert">
          <p>{{ box.error }}</p>
          <button class="mini-btn" title="重新框选" @click="toggleBoxSelect">重新框选</button>
        </div>
        <p v-else-if="!box.count" class="empty">框选范围内没有点位，换个区域试试</p>
        <template v-else>
          <div v-for="b in box.banks" :key="'b' + b.id" class="nearby-item" role="listitem">
            <span class="n-name">🏦 {{ b.name }}</span>
            <button class="link-btn" title="查看详情" @click="openPopup('bank', b)">详情</button>
          </div>
          <div v-for="c in box.communities" :key="'c' + c.id" class="nearby-item" role="listitem">
            <span class="n-name">🏠 {{ c.name }}</span>
            <button class="link-btn" title="查看详情" @click="openPopup('community', c)">详情</button>
          </div>
        </template>
      </div>
    </div>

    <!-- 加载态 -->
    <div v-if="loading" class="loading-mask" role="status" aria-live="polite">加载中…</div>
  </div>
</template>

<script setup>
import { onMounted, onBeforeUnmount, reactive, ref } from 'vue'
import { loadAMap } from '../utils/amap.js'
import { fetchMapPoints, fetchNearbyBanks, fetchNearbyCommunities, fetchPointsInBounds } from '../api/poi.js'

const mapEl = ref(null)
const loading = ref(false)
const pageError = ref('') // 地图 / 点位加载失败文案（Vue 状态渲染，替代 innerHTML）
const mapHint = ref('') // 空地图提示文案
let map = null
let markers = []

const layers = reactive({ bank: true, community: true })
const popup = reactive({ visible: false, type: 'bank', data: {}, style: {} })
const nearby = reactive({
  visible: false,
  title: '',
  items: [],
  loading: false,
  error: '',
  type: '',
  data: null, // 保存查询参数，便于「重试」
})
// 框选查询状态
const boxing = ref(false)
const box = reactive({
  visible: false,
  loading: false,
  error: '',
  count: 0,
  banks: [],
  communities: [],
})
let mouseTool = null
let boxRect = null // 当前框选矩形覆盖物

const city = '深圳'
const CENTER = [114.057868, 22.543099]

onMounted(() => {
  initMap()
  document.addEventListener('visibilitychange', refreshOnFocus)
})

// 切回页面时重新拉点位（审核通过的新增/纠错会改主表）；
// 正在框选或看框选结果时不打断，避免用户选区被清空
function refreshOnFocus() {
  if (document.visibilityState !== 'visible') return
  if (box.visible || boxRect) return
  loadPoints()
}

onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', refreshOnFocus)
  if (mouseTool) {
    mouseTool.close(true)
    mouseTool = null
  }
  if (map) {
    map.destroy()
    map = null
  }
})

// 初始化地图：失败时用 Vue 状态提示，不再写 innerHTML，避免 XSS
async function initMap() {
  pageError.value = ''
  mapHint.value = ''
  loading.value = true
  try {
    const AMap = await loadAMap()
    if (!map) {
      map = new AMap.Map(mapEl.value, {
        zoom: 12,
        center: CENTER, // 深圳中心
        viewMode: '2D',
      })
    }
  } catch (e) {
    pageError.value = '地图加载失败：' + (e?.message || '请检查网络或高德 Key 配置')
    loading.value = false
    return
  }
  // 点位加载自身接管 loading 的收尾
  await loadPoints()
}

async function loadPoints() {
  pageError.value = ''
  mapHint.value = ''
  // 点位重建后旧的框选结果与高亮状态会失真，先收起
  if (box.visible || boxRect) closeBox()
  loading.value = true
  try {
    // 两个图层都关闭：允许显示空地图 + 引导提示，无需请求
    if (!layers.bank && !layers.community) {
      clearMarkers()
      mapHint.value = '当前未开启任何图层，点击左上角「银行」或「小区」即可显示点位'
      return
    }
    const layerStr = [layers.bank && 'bank', layers.community && 'community'].filter(Boolean).join(',')
    const data = await fetchMapPoints({ city, layers: layerStr })
    renderMarkers(data)
    const count = (data?.banks?.length || 0) + (data?.communities?.length || 0)
    if (!count) {
      mapHint.value = '该区域暂时没有银行或小区数据，可在「数据运营」里触发一次抓取'
    }
  } catch (e) {
    pageError.value = '点位加载失败：' + (e?.message || '网络异常，请稍后重试')
  } finally {
    loading.value = false
  }
}

function clearMarkers() {
  // markers 结构：{ marker, type, data }，保留 POI 引用供框选高亮比对
  if (map) markers.forEach((item) => map.remove(item.marker))
  markers = []
}

function renderMarkers(data) {
  clearMarkers()
  const banks = data?.banks || []
  const communities = data?.communities || []

  if (layers.bank) {
    banks.forEach((b) => {
      const marker = new window.AMap.Marker({
        position: [b.lng, b.lat],
        title: b.name,
        icon: new window.AMap.Icon({
          size: new window.AMap.Size(20, 20),
          image: 'https://a.amap.com/jsapi_demos/static/demo-center/icons/poi-marker-red.png',
          imageSize: new window.AMap.Size(20, 20),
        }),
      })
      marker.on('click', () => openPopup('bank', b))
      marker.setMap(map)
      markers.push({ marker, type: 'bank', data: b })
    })
  }
  if (layers.community) {
    communities.forEach((c) => {
      const marker = new window.AMap.Marker({
        position: [c.lng, c.lat],
        title: c.name,
        icon: new window.AMap.Icon({
          size: new window.AMap.Size(20, 20),
          image: 'https://a.amap.com/jsapi_demos/static/demo-center/icons/poi-marker-default.png',
          imageSize: new window.AMap.Size(20, 20),
        }),
      })
      marker.on('click', () => openPopup('community', c))
      marker.setMap(map)
      markers.push({ marker, type: 'community', data: c })
    })
  }
}

// 真正切换对应图层状态，再重新拉点
function toggleLayer(key) {
  if (key !== 'bank' && key !== 'community') return
  layers[key] = !layers[key]
  popup.visible = false
  loadPoints()
}

function resetView() {
  if (map) {
    map.setZoomAndCenter(12, CENTER)
  }
}

// 弹窗跟随 marker 像素位置；lngLatToContainer 不可用时回退固定定位
function openPopup(type, data) {
  popup.type = type
  popup.data = data
  let left = 20
  let top = 80
  try {
    const lng = Number(data.lng)
    const lat = Number(data.lat)
    if (map && Number.isFinite(lng) && Number.isFinite(lat) && typeof map.lngLatToContainer === 'function') {
      const p = map.lngLatToContainer([lng, lat])
      const w = mapEl.value?.clientWidth || 0
      const h = mapEl.value?.clientHeight || 0
      const popupW = 280
      if (w && h && p && Number.isFinite(p.x) && Number.isFinite(p.y)) {
        // 限幅，避免弹窗超出地图容器
        left = Math.min(Math.max(p.x + 16, 8), Math.max(w - popupW - 8, 8))
        top = Math.min(Math.max(p.y - 24, 8), Math.max(h - 150, 8))
      }
    }
  } catch (e) {
    // 定位失败时保留默认固定位置，不影响弹窗使用
  }
  popup.style = { left: `${left}px`, top: `${top}px` }
  popup.visible = true
}

async function showNearby(type, data) {
  nearby.type = type
  nearby.data = data
  nearby.visible = true
  nearby.title = type === 'bank' ? `${data.name} 服务范围内的小区` : `${data.name} 周边的银行`
  nearby.items = []
  nearby.error = ''
  nearby.loading = true
  try {
    if (type === 'bank') {
      const res = await fetchNearbyCommunities(data.id)
      nearby.items = res.communities || []
    } else {
      const res = await fetchNearbyBanks(data.id)
      nearby.items = res.banks || []
    }
  } catch (e) {
    // 不再静默清空，给出可读错误 + 重试入口
    nearby.error = '周边数据加载失败：' + (e?.message || '网络异常，请稍后重试')
  } finally {
    nearby.loading = false
  }
}

function retryNearby() {
  if (nearby.type && nearby.data) showNearby(nearby.type, nearby.data)
}

function retry() {
  if (map) loadPoints()
  else initMap()
}

// ============ 框选查询 ============
// 开启/关闭框选模式：用高德 MouseTool 在地图上拖动矩形，框选范围内 POI
function toggleBoxSelect() {
  if (boxing.value) {
    stopBoxSelect()
    return
  }
  if (!map) {
    pageError.value = '地图尚未加载完成，请稍后再试'
    return
  }
  if (!window.AMap || !window.AMap.MouseTool) {
    pageError.value = '框选组件未就绪，请刷新页面后重试'
    return
  }
  // 关闭其它面板，进入框选模式
  nearby.visible = false
  popup.visible = false
  boxing.value = true
  box.visible = false
  mouseTool = new window.AMap.MouseTool(map)
  mouseTool.rectangle({ strokeColor: '#3370ff', fillColor: '#3370ff', fillOpacity: 0.12 })
  mouseTool.on('draw', (event) => {
    // 画完矩形后立即退出框选模式，并查询范围内点位
    const rect = event.obj
    stopBoxSelect(false) // 保留刚画的矩形
    const bounds = rect.getBounds()
    const sw = bounds.getSouthWest()
    const ne = bounds.getNorthEast()
    queryBox(sw.getLng(), sw.getLat(), ne.getLng(), ne.getLat(), rect)
  })
}

function stopBoxSelect(clearRect = true) {
  boxing.value = false
  if (mouseTool) {
    try {
      mouseTool.close(true) // true = 清除已画的覆盖物
    } catch (e) {
      // 忽略关闭异常
    }
    mouseTool = null
  }
  if (clearRect && boxRect) {
    boxRect.setMap(null)
    boxRect = null
  }
}

async function queryBox(minLng, minLat, maxLng, maxLat, rect) {
  // 保存矩形，供下次框选前清除
  if (boxRect) boxRect.setMap(null)
  boxRect = rect
  box.visible = true
  box.loading = true
  box.error = ''
  box.banks = []
  box.communities = []
  box.count = 0
  try {
    const layerStr = [layers.bank && 'bank', layers.community && 'community'].filter(Boolean).join(',')
    const data = await fetchPointsInBounds({
      min_lng: minLng, min_lat: minLat,
      max_lng: maxLng, max_lat: maxLat,
      layers: layerStr || undefined,
    })
    box.banks = data.banks || []
    box.communities = data.communities || []
    box.count = data.count || 0
    // 高亮框内点位（只显示框内，其它标记淡出）
    highlightBoxed()
  } catch (e) {
    box.error = '框选查询失败：' + (e?.message || '网络异常，请稍后重试')
  } finally {
    box.loading = false
  }
}

// 框选高亮：命中点位保持原样并置顶，未命中点位淡化，形成视觉聚焦
function highlightBoxed() {
  const hitIds = new Set([
    ...box.banks.map((b) => `bank:${b.id}`),
    ...box.communities.map((c) => `community:${c.id}`),
  ])
  markers.forEach(({ marker, type, data }) => {
    const hit = hitIds.has(`${type}:${data.id}`)
    if (typeof marker.setOpacity === 'function') marker.setOpacity(hit ? 1 : 0.22)
    if (typeof marker.setzIndex === 'function') marker.setzIndex(hit ? 200 : 100)
  })
}

// 关闭框选结果时恢复全部点位，避免淡化状态残留
function resetHighlight() {
  markers.forEach(({ marker }) => {
    if (typeof marker.setOpacity === 'function') marker.setOpacity(1)
    if (typeof marker.setzIndex === 'function') marker.setzIndex(100)
  })
}

function closeBox() {
  box.visible = false
  if (boxRect) {
    boxRect.setMap(null)
    boxRect = null
  }
  resetHighlight()
}

// ============ 关联查询 ============
</script>

<style scoped>
.map-view {
  position: relative;
  height: 100%;
  min-height: 480px;
}
.map-canvas {
  width: 100%;
  height: 100%;
  border-radius: var(--radius);
  overflow: hidden;
}
.layer-switch {
  position: absolute;
  top: 16px;
  left: 16px;
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  max-width: calc(100% - 32px);
  z-index: 10;
}
.layer-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 14px;
  border-radius: 999px;
  background: var(--surface);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-1);
  font-size: 13px;
  color: var(--t2);
}
.layer-btn.on {
  border-color: var(--brand);
  color: var(--brand);
  background: var(--brand-50);
}
.layer-btn.ghost {
  color: var(--t3);
}
.layer-btn.box.active {
  border-color: #3370ff;
  color: #3370ff;
  background: rgba(51, 112, 255, 0.08);
}
.box-panel {
  right: 16px;
  top: 130px;
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
}
.dot.bank { background: #f53f3f; }
.dot.community { background: #3370ff; }

/* 空地图 / 错误提示 */
.map-hint,
.map-error {
  position: absolute;
  left: 50%;
  top: 70px;
  transform: translateX(-50%);
  z-index: 15;
  background: var(--surface);
  padding: 10px 16px;
  border-radius: var(--radius-sm);
  box-shadow: var(--shadow-2);
  font-size: 13px;
  color: var(--t2);
  max-width: calc(100% - 32px);
  text-align: center;
}
.map-error {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--danger);
  border: 1px solid var(--danger);
}
.map-error .err-text {
  flex: 1;
  text-align: left;
  word-break: break-word;
}
.map-error .close {
  position: static;
}

.info-popup {
  position: absolute;
  z-index: 20;
  background: var(--surface);
  border-radius: var(--radius);
  box-shadow: var(--shadow-2);
  padding: 16px 18px;
  min-width: 200px;
  max-width: min(280px, calc(100vw - 32px));
}
.info-popup h4 {
  font-size: 15px;
  margin-bottom: 6px;
  word-break: break-word;
}
.info-popup p {
  font-size: 12.5px;
  color: var(--t2);
  margin: 4px 0;
  word-break: break-word;
}
.info-popup .tag {
  display: inline-block;
  font-size: 11px;
  color: var(--brand);
  background: var(--brand-50);
  padding: 2px 8px;
  border-radius: 4px;
}
.info-popup .est {
  font-size: 10.5px;
  color: var(--t3);
  border: 1px solid var(--border);
  border-radius: 3px;
  padding: 0 4px;
  margin-left: 2px;
  cursor: help;
}
.close {
  position: absolute;
  top: 8px;
  right: 10px;
  background: none;
  font-size: 18px;
  color: var(--t3);
  line-height: 1;
}
.mini-btn {
  margin-top: 8px;
  padding: 5px 12px;
  border-radius: 6px;
  background: var(--brand);
  color: #fff;
  font-size: 12px;
}
.nearby-panel {
  position: absolute;
  right: 16px;
  top: 80px;
  z-index: 20;
  background: var(--surface);
  border-radius: var(--radius);
  box-shadow: var(--shadow-2);
  width: min(260px, calc(100vw - 32px));
  max-width: calc(100% - 32px);
  max-height: 320px;
  display: flex;
  flex-direction: column;
}
.nearby-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 16px;
  border-bottom: 1px solid var(--border);
  font-size: 14px;
}
.nearby-head strong {
  word-break: break-word;
}
.nearby-list {
  overflow-y: auto;
  padding: 8px 0;
}
.nearby-item {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 16px;
  font-size: 13px;
}
.n-name { color: var(--t1); word-break: break-word; }
.n-dist { color: var(--t3); font-size: 12px; flex-shrink: 0; }
.nearby-error {
  padding: 16px;
  text-align: center;
  color: var(--danger);
  font-size: 12.5px;
  word-break: break-word;
}
.nearby-error .mini-btn {
  background: var(--danger);
}
.empty {
  text-align: center;
  color: var(--t3);
  padding: 20px;
  font-size: 13px;
}
.loading-mask {
  position: absolute;
  inset: 0;
  background: rgba(255, 255, 255, 0.6);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 30;
  color: var(--t2);
}

@media (max-width: 768px) {
  .info-popup,
  .nearby-panel {
    max-width: calc(100vw - 32px);
  }
  .nearby-panel {
    right: 8px;
    top: 72px;
  }
}
</style>
