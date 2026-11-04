<template>
  <div class="map-view">
    <!-- 地图容器 -->
    <div ref="mapEl" class="map-canvas"></div>

    <!-- 图层切换 -->
    <div class="layer-switch">
      <button class="layer-btn" :class="{ on: layers.bank }" @click="toggleLayer('bank')">
        <span class="dot bank"></span> 银行
      </button>
      <button class="layer-btn" :class="{ on: layers.community }" @click="toggleLayer('community')">
        <span class="dot community"></span> 小区
      </button>
      <button class="layer-btn ghost" @click="resetView">重置视图</button>
    </div>

    <!-- 信息弹窗（自定义） -->
    <div v-if="popup.visible" class="info-popup" :style="popup.style">
      <button class="close" @click="popup.visible = false">×</button>
      <template v-if="popup.type === 'bank'">
        <h4>{{ popup.data.name }}</h4>
        <p class="tag" v-if="popup.data.bank_type">{{ popup.data.bank_type }}</p>
        <p v-if="popup.data.address">📍 {{ popup.data.address }}</p>
        <p v-if="popup.data.phone">📞 {{ popup.data.phone }}</p>
        <button class="mini-btn" @click="showNearby('bank', popup.data)">查看周边小区</button>
      </template>
      <template v-else>
        <h4>{{ popup.data.name }}</h4>
        <p v-if="popup.data.avg_price">💰 均价 {{ (popup.data.avg_price / 10000).toFixed(1) }}万/㎡</p>
        <p v-if="popup.data.built_year">🏗️ {{ popup.data.built_year }}年建成</p>
        <p v-if="popup.data.address">📍 {{ popup.data.address }}</p>
        <button class="mini-btn" @click="showNearby('community', popup.data)">查看周边银行</button>
      </template>
    </div>

    <!-- 关联查询结果面板 -->
    <div v-if="nearby.visible" class="nearby-panel">
      <div class="nearby-head">
        <strong>{{ nearby.title }}</strong>
        <button class="close" @click="nearby.visible = false">×</button>
      </div>
      <div class="nearby-list">
        <div v-for="item in nearby.items" :key="item.id" class="nearby-item">
          <span class="n-name">{{ item.name }}</span>
          <span class="n-dist">{{ (item.distance / 1000).toFixed(2) }}km</span>
        </div>
        <p v-if="!nearby.items.length" class="empty">周边暂无数据</p>
      </div>
    </div>

    <!-- 加载态 -->
    <div v-if="loading" class="loading-mask">加载中…</div>
  </div>
</template>

<script setup>
import { onMounted, onBeforeUnmount, reactive, ref } from 'vue'
import { loadAMap } from '../utils/amap.js'
import { fetchMapPoints, fetchNearbyBanks, fetchNearbyCommunities } from '../api/poi.js'

const mapEl = ref(null)
const loading = ref(false)
let map = null
let markers = []

const layers = reactive({ bank: true, community: true })
const popup = reactive({ visible: false, type: 'bank', data: {}, style: {} })
const nearby = reactive({ visible: false, title: '', items: [] })

const city = '深圳'

onMounted(async () => {
  try {
    const AMap = await loadAMap()
    map = new AMap.Map(mapEl.value, {
      zoom: 12,
      center: [114.057868, 22.543099], // 深圳中心
      viewMode: '2D',
    })
    await loadPoints()
  } catch (e) {
    loading.value = false
    console.error('地图初始化失败：', e.message)
    if (mapEl.value) {
      mapEl.value.innerHTML = `<div style="padding:40px;text-align:center;color:#86909c">地图加载失败：${e.message}</div>`
    }
  }
})

onBeforeUnmount(() => {
  if (map) {
    map.destroy()
    map = null
  }
})

async function loadPoints() {
  loading.value = true
  try {
    const layerStr = [layers.bank && 'bank', layers.community && 'community'].filter(Boolean).join(',')
    const data = await fetchMapPoints({ city, layers: layerStr })
    renderMarkers(data)
  } finally {
    loading.value = false
  }
}

function renderMarkers(data) {
  markers.forEach((m) => map.remove(m))
  markers = []

  if (layers.bank) {
    data.banks.forEach((b) => {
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
      markers.push(marker)
    })
  }
  if (layers.community) {
    data.communities.forEach((c) => {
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
      markers.push(marker)
    })
  }
}

function toggleLayer() {
  loadPoints()
}

function resetView() {
  if (map) {
    map.setZoomAndCenter(12, [114.057868, 22.543099])
  }
}

function openPopup(type, data) {
  // 用地图容器内坐标定位弹窗（简化：固定左上角）
  popup.type = type
  popup.data = data
  popup.style = { top: '80px', right: '20px' }
  popup.visible = true
}

async function showNearby(type, data) {
  nearby.visible = true
  nearby.title = type === 'bank' ? `${data.name} 服务范围内的小区` : `${data.name} 周边的银行`
  nearby.items = []
  try {
    if (type === 'bank') {
      const res = await fetchNearbyCommunities(data.id)
      nearby.items = res.communities || []
    } else {
      const res = await fetchNearbyBanks(data.id)
      nearby.items = res.banks || []
    }
  } catch (e) {
    nearby.items = []
  }
}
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
.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
}
.dot.bank { background: #f53f3f; }
.dot.community { background: #3370ff; }
.info-popup {
  position: absolute;
  z-index: 20;
  background: var(--surface);
  border-radius: var(--radius);
  box-shadow: var(--shadow-2);
  padding: 16px 18px;
  min-width: 220px;
  max-width: 280px;
}
.info-popup h4 {
  font-size: 15px;
  margin-bottom: 6px;
}
.info-popup p {
  font-size: 12.5px;
  color: var(--t2);
  margin: 4px 0;
}
.info-popup .tag {
  display: inline-block;
  font-size: 11px;
  color: var(--brand);
  background: var(--brand-50);
  padding: 2px 8px;
  border-radius: 4px;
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
  width: 260px;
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
.nearby-list {
  overflow-y: auto;
  padding: 8px 0;
}
.nearby-item {
  display: flex;
  justify-content: space-between;
  padding: 8px 16px;
  font-size: 13px;
}
.n-name { color: var(--t1); }
.n-dist { color: var(--t3); font-size: 12px; }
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
</style>
