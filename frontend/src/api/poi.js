import axios from 'axios'

const http = axios.create({
  baseURL: '/api',
  timeout: 20000,
})

// 可选管理端令牌：演示环境未配置 ADMIN_TOKEN 时后端放行、不发该头；
// 配置后管理员在浏览器控制台执行 localStorage.setItem('adminToken', '...') 即可
// 让「抓取 / 房产预估 / 纠错审核」等写接口继续可用，无需改动前端页面。
http.interceptors.request.use((config) => {
  try {
    const token = localStorage.getItem('adminToken')
    if (token) config.headers['X-Admin-Token'] = token
  } catch (e) {
    // 隐私模式 / 非浏览器环境下 localStorage 不可用，忽略即可
  }
  return config
})

// ============ 系统 ============
// 侧边栏状态灯：真实探活（含数据库连通性），不再用业务接口冒充健康检查
export function fetchHealth() {
  return http.get('/health').then((r) => r.data)
}

// ============ 抓取 ============
export function triggerCrawl(params = {}) {
  return http.post('/poi/crawl', null, { params }).then((r) => r.data)
}

export function listCrawlTasks() {
  return http.get('/poi/crawl/tasks').then((r) => r.data)
}

// ============ 列表查询 ============
export function fetchBanks(params = {}) {
  return http.get('/poi/banks', { params }).then((r) => r.data)
}

export function fetchCommunities(params = {}) {
  return http.get('/poi/communities', { params }).then((r) => r.data)
}

// ============ 地图 ============
export function fetchMapPoints(params = {}) {
  return http.get('/poi/map', { params }).then((r) => r.data)
}

// 地址 / 名称智能搜索：本地库模糊匹配（含拼音），可带 lng/lat 返回距离
export function fetchPoiSearch(params = {}) {
  return http.get('/poi/search', { params }).then((r) => r.data)
}

// 框选查询：返回矩形范围内（min_lng/min_lat/max_lng/max_lat）的银行与小区
export function fetchPointsInBounds(params = {}) {
  return http.get('/poi/bounds', { params }).then((r) => r.data)
}

// ============ 关联查询 ============
export function fetchNearbyBanks(communityId, radius = 1000) {
  return http.get(`/poi/community/${communityId}/nearby-banks`, { params: { radius } }).then((r) => r.data)
}

export function fetchNearbyCommunities(bankId, radius = 2000) {
  return http.get(`/poi/bank/${bankId}/nearby-communities`, { params: { radius } }).then((r) => r.data)
}

// ============ 统计 ============
export function fetchBankDensity(city) {
  return http.get('/poi/stats/bank-density', { params: { city } }).then((r) => r.data)
}

export function fetchPriceDistribution(city) {
  return http.get('/poi/stats/price-distribution', { params: { city } }).then((r) => r.data)
}

export function fetchHotRegions() {
  return http.get('/poi/stats/hot-regions').then((r) => r.data)
}

// 数据版本留痕：抓取 / 用户纠错对主表的变更记录
export function fetchDataVersions(limit = 20) {
  return http.get('/poi/data-versions', { params: { limit } }).then((r) => r.data)
}

// ============ 反馈/纠错 ============
export function submitCorrection(body) {
  return http.post('/poi/corrections', body).then((r) => r.data)
}

export function fetchCorrections(status) {
  return http.get('/poi/corrections', { params: { status } }).then((r) => r.data)
}

export function reviewCorrection(id, approve) {
  return http.post(`/poi/corrections/${id}/review`, { approve }).then((r) => r.data)
}
