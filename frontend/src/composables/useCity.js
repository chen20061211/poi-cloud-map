// 全局多城市状态：默认深圳，支持无缝切换至全国已登记城市（广州/北京/上海/杭州等）。
// 不引入 Pinia，保持轻量模块级 ref，供顶栏、地图、列表、城市洞察、快捷反馈、管理工作台共享。
import { computed, ref } from 'vue'
import { fetchCities } from '../api/poi.js'

const FALLBACK_CITIES = [
  {
    name: '深圳',
    province: '广东省',
    center: [114.057868, 22.543099],
    zoom: 12,
    districts: ['南山区', '福田区', '罗湖区', '宝安区', '龙岗区', '龙华区', '盐田区', '坪山区', '光明区'],
    bank_count: 0,
    community_count: 0,
  },
  {
    name: '广州',
    province: '广东省',
    center: [113.264385, 23.129112],
    zoom: 12,
    districts: ['天河区', '越秀区', '海珠区', '荔湾区', '白云区', '黄埔区', '番禺区', '花都区', '南沙区', '从化区', '增城区'],
    bank_count: 0,
    community_count: 0,
  },
  {
    name: '北京',
    province: '北京市',
    center: [116.407396, 39.904200],
    zoom: 11,
    districts: ['朝阳区', '海淀区', '东城区', '西城区', '丰台区', '石景山区', '通州区', '昌平区', '大兴区', '顺义区', '房山区'],
    bank_count: 0,
    community_count: 0,
  },
  {
    name: '上海',
    province: '上海市',
    center: [121.473701, 31.230416],
    zoom: 12,
    districts: ['浦东新区', '黄浦区', '静安区', '徐汇区', '长宁区', '普陀区', '虹口区', '杨浦区', '闵行区', '宝山区', '嘉定区', '松江区'],
    bank_count: 0,
    community_count: 0,
  },
]

const CITY_KEY = 'poiYuntuCity:v1'

function loadStoredCity() {
  try {
    if (typeof localStorage === 'undefined') return ''
    const name = String(localStorage.getItem(CITY_KEY) || '').trim()
    // 只在内置表里认，避免脏值导致地图中心为 undefined
    return FALLBACK_CITIES.some((c) => c.name === name) ? name : ''
  } catch {
    return ''
  }
}

function persistCity(name) {
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(CITY_KEY, name)
  } catch { /* 隐私模式 / 配额满：内存态仍可用 */ }
}

const cities = ref(FALLBACK_CITIES)
const currentCity = ref(loadStoredCity() || '深圳')
let loaded = false

const currentCityMeta = computed(
  () => cities.value.find((c) => c.name === currentCity.value) || cities.value[0] || FALLBACK_CITIES[0],
)

const currentDistricts = computed(() => currentCityMeta.value?.districts || [])

async function loadCities(force = false) {
  if (loaded && !force) return cities.value
  try {
    const res = await fetchCities()
    if (Array.isArray(res?.items) && res.items.length) {
      cities.value = res.items
      loaded = true
      // 兜底恢复后端注册但不在 4 城 FALLBACK 里的城市（如杭州/成都/武汉/南京/苏州/重庆）
      try {
        const stored = typeof localStorage !== 'undefined'
          ? String(localStorage.getItem(CITY_KEY) || '').trim()
          : ''
        if (stored && stored !== currentCity.value && res.items.some((c) => c.name === stored)) {
          currentCity.value = stored
          const meta = currentCityMeta.value
          if (typeof window !== 'undefined') {
            window.dispatchEvent(new CustomEvent('poi:city-changed', { detail: meta }))
          }
        }
      } catch { /* ignore */ }
    }
  } catch {
    // 旧版后端或断网时静默保留内置城市列表，不影响使用
  }
  return cities.value
}

function selectCity(name) {
  const clean = String(name || '').trim()
  if (!clean || clean === currentCity.value) return
  currentCity.value = clean
  persistCity(clean)
  const meta = currentCityMeta.value
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('poi:city-changed', { detail: meta }))
  }
}

export function useCity() {
  return {
    cities,
    currentCity,
    currentCityMeta,
    currentDistricts,
    loadCities,
    selectCity,
  }
}
