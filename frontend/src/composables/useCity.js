// 全局多城市状态：默认城市以后端 /poi/cities 的 default 字段为准（当前为深圳），
// 启动时先以深圳占位，loadCities 拿到后端数据后再按 default 落点；支持无缝切换
// 至全国已登记城市（广州/北京/上海/杭州等）。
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
    // G15：不限内置表——后端登记但不在 4 城 FALLBACK 里的城市（如杭州）
    // 也要原样恢复；loadCities 会用后端登记表校验，未登记的再回深圳。
    // 若只认内置表，存的杭州会被悄悄改成深圳，地图按深圳初始化后才重载。
    return name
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
let loadPromise = null // 在途请求去重：App 与 MapView 会同时调 loadCities，只发一次

/**
 * 以后端 /poi/cities 的 default 字段为准取默认城市：后端登记了该城市才认，
 * 否则回退到 boot 默认（深圳）。后端没给 default（旧版后端）时同样回深圳。
 * 导出为纯函数便于单测：默认城市是后端说了算，不是前端写死的。
 */
export function resolveDefaultCity(res, fallbackName = '深圳') {
  const items = Array.isArray(res?.items) ? res.items : []
  const backendDefault = typeof res?.default === 'string' ? res.default.trim() : ''
  if (backendDefault && items.some((c) => c.name === backendDefault)) return backendDefault
  if (items.some((c) => c.name === fallbackName)) return fallbackName
  return items[0]?.name || fallbackName
}

const currentCityMeta = computed(
  () => cities.value.find((c) => c.name === currentCity.value) || cities.value[0] || FALLBACK_CITIES[0],
)

const currentDistricts = computed(() => currentCityMeta.value?.districts || [])

async function loadCities(force = false) {
  if (loaded && !force) return cities.value
  if (loadPromise) return loadPromise
  loadPromise = (async () => {
    try {
      const res = await fetchCities()
      if (Array.isArray(res?.items) && res.items.length) {
        // G15：记下换表前当前城市是否有真实元数据。localStorage 恢复的
        // 非 fallback 城市（如杭州）在换表前只能拿到 cities[0]（深圳）的
        // fallback 中心；换表后一旦有了真实中心，必须发事件让地图重飞，
        // 否则地图先按深圳初始化、点位却是新城的。
        const hadRealMeta = cities.value.some((c) => c.name === currentCity.value)
        cities.value = res.items
        loaded = true
        // P2 合同项：默认城市以后端 /poi/cities 的 default 字段为准，
        // 只有后端没给 / 未登记时才回深圳。启动时的 '深圳' 只是没拿到
        // 后端数据前的 boot 兜底，不是最终默认值。
        const backendDefault = resolveDefaultCity(res)
        try {
          const stored = typeof localStorage !== 'undefined'
            ? String(localStorage.getItem(CITY_KEY) || '').trim()
            : ''
          // selectCity 会同步写 localStorage，所以这里读到的 stored 就是用户
          // 最后一次明确选择；无效/缺失 = 本次没有用户选择，按后端 default 落点。
          const storedValid = stored && res.items.some((c) => c.name === stored)
            ? stored : ''
          if (storedValid && storedValid !== currentCity.value) {
            currentCity.value = storedValid
            const meta = currentCityMeta.value
            if (typeof window !== 'undefined') {
              window.dispatchEvent(new CustomEvent('poi:city-changed', { detail: meta }))
            }
          } else if (!storedValid && currentCity.value !== backendDefault) {
            // 无有效本地记忆：启动时的 '深圳' 只是 boot 占位，按后端 default
            // 落点；地图已按深圳中心初始化过，必须发事件让它重飞。
            currentCity.value = backendDefault
            persistCity(backendDefault)
            const meta = currentCityMeta.value
            if (typeof window !== 'undefined') {
              window.dispatchEvent(new CustomEvent('poi:city-changed', { detail: meta }))
            }
          } else if (!hadRealMeta) {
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
  })()
  try {
    return await loadPromise
  } finally {
    loadPromise = null
  }
}

function selectCity(name) {
  const clean = String(name || '').trim()
  if (!clean || clean === currentCity.value) return
  currentCity.value = clean
  persistCity(clean)
  // G15：只发列表里真实查到的元数据；列表未就绪 / 城市未登记时发 null，
  // 调用方按「无中心」处理（只重拉点位、不飞图），绝不能用 cities[0]
  // 的深圳中心冒充新城市的中心。
  const meta = cities.value.find((c) => c.name === clean) || null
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
