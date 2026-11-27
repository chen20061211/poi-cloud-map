// 免登录「我的收藏夹」与「小区并排 PK 对比」共享状态（localStorage 持久化）。
// 纯前端零门槛：不要求账号登录，刷新页面不丢失；所有方法对无 localStorage 的测试环境安全。
import { computed, ref } from 'vue'

const FAV_KEY = 'poiYuntuFavorites:v1'
const MAX_COMPARE = 3

function loadStoredFavorites() {
  try {
    if (typeof localStorage === 'undefined') return []
    const raw = localStorage.getItem(FAV_KEY)
    const parsed = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed) ? parsed.filter((x) => x && x.key) : []
  } catch {
    return []
  }
}

function persistFavorites(list) {
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem(FAV_KEY, JSON.stringify(list))
    }
  } catch {
    // 隐私模式或配额满时静默忽略，内存态仍可用
  }
}

export function favoriteKey(type, id) {
  return `${type}:${id}`
}

const favorites = ref(loadStoredFavorites())
const compareList = ref([])
const compareOpen = ref(false)

const favoriteKeySet = computed(() => new Set(favorites.value.map((x) => x.key)))

function isFavorite(type, id) {
  return favoriteKeySet.value.has(favoriteKey(type, id))
}

function toggleFavorite(type, item) {
  if (!item || item.id == null) return false
  const key = favoriteKey(type, item.id)
  if (favoriteKeySet.value.has(key)) {
    favorites.value = favorites.value.filter((x) => x.key !== key)
    persistFavorites(favorites.value)
    return false
  }
  const entry = {
    key,
    type,
    id: item.id,
    name: item.name || '',
    district: item.district || '',
    address: item.address || '',
    bank_type: item.bank_type || '',
    phone: item.phone || '',
    business_hours: item.business_hours || '',
    avg_price: item.avg_price ?? null,
    price_low: item.price_low ?? null,
    price_high: item.price_high ?? null,
    built_year: item.built_year ?? null,
    property_fee: item.property_fee ?? null,
    source: item.source || '',
    price_origin: item.price_origin || '',
    price_as_of: item.price_as_of || '',
    lng: item.lng ?? null,
    lat: item.lat ?? null,
  }
  favorites.value = [entry, ...favorites.value].slice(0, 100)
  persistFavorites(favorites.value)
  return true
}

function isComparing(id) {
  return compareList.value.some((c) => c.id === id)
}

function toggleCompare(community) {
  if (!community || community.id == null) return { action: 'noop' }
  if (isComparing(community.id)) {
    compareList.value = compareList.value.filter((c) => c.id !== community.id)
    if (!compareList.value.length) compareOpen.value = false
    return { action: 'removed', count: compareList.value.length }
  }
  if (compareList.value.length >= MAX_COMPARE) {
    return { action: 'full', max: MAX_COMPARE, count: compareList.value.length }
  }
  compareList.value = [...compareList.value, { ...community }]
  return { action: 'added', count: compareList.value.length }
}

function removeCompare(id) {
  compareList.value = compareList.value.filter((c) => c.id !== id)
  if (!compareList.value.length) compareOpen.value = false
}

function clearCompare() {
  compareList.value = []
  compareOpen.value = false
}

export function useFavorites() {
  return {
    favorites,
    favoriteKeySet,
    isFavorite,
    toggleFavorite,
    compareList,
    compareOpen,
    isComparing,
    toggleCompare,
    removeCompare,
    clearCompare,
    MAX_COMPARE,
  }
}
