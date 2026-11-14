import axios from 'axios'

const http = axios.create({
  baseURL: '/api',
  timeout: 20000,
})

// ============ 管理端令牌（仅本次会话） ============
// 令牌只存 sessionStorage 的 poiAdminToken：关掉标签页即失效，避免长期明文留存。
// 兼容旧的 localStorage.adminToken：读到后迁移到 sessionStorage 并清除旧键。
const TOKEN_KEY = 'poiAdminToken'
const LEGACY_TOKEN_KEY = 'adminToken'

function readToken() {
  try {
    const current = sessionStorage.getItem(TOKEN_KEY)
    if (current) return current
    const legacy = localStorage.getItem(LEGACY_TOKEN_KEY)
    if (legacy) {
      sessionStorage.setItem(TOKEN_KEY, legacy)
      localStorage.removeItem(LEGACY_TOKEN_KEY)
      return legacy
    }
  } catch {
    // 隐私模式 / 非浏览器环境下 storage 不可用，忽略即可
  }
  return ''
}

export function getAdminToken() {
  return readToken()
}

export function setAdminToken(token) {
  try {
    const t = token == null ? '' : String(token)
    if (t) sessionStorage.setItem(TOKEN_KEY, t)
    else sessionStorage.removeItem(TOKEN_KEY)
    // 设置新令牌时顺手清掉旧键，避免 localStorage 里残留明文
    localStorage.removeItem(LEGACY_TOKEN_KEY)
  } catch {
    // 忽略 storage 不可用
  }
}

export function clearAdminToken() {
  try {
    sessionStorage.removeItem(TOKEN_KEY)
    localStorage.removeItem(LEGACY_TOKEN_KEY)
  } catch {
    // 忽略 storage 不可用
  }
}

// 写方法（post/put/patch/delete）才附带 X-Admin-Token；GET 默认不附加。
// 例外是三个「管理端只读」路径：抓取任务、纠错队列、版本留痕——它们与
// 审核写接口共用鉴权，配了 ADMIN_TOKEN 后匿名读取会 401，必须带令牌。
// 配置 ADMIN_TOKEN 后写接口需匹配令牌；公网用 ALLOW_ANONYMOUS_ADMIN=false
// 可在未配置令牌时直接禁用匿名写操作，避免默认放行。
const ADMIN_READ_PATHS = ['/poi/crawl/tasks', '/poi/corrections', '/poi/data-versions']

function needsAdminToken(config) {
  const method = (config.method || 'get').toLowerCase()
  if (['post', 'put', 'patch', 'delete'].includes(method)) return true
  const url = String(config.url || '')
  return ADMIN_READ_PATHS.some((p) => url.startsWith(p))
}

http.interceptors.request.use((config) => {
  if (needsAdminToken(config)) {
    const token = readToken()
    if (token) {
      config.headers = config.headers || {}
      config.headers['X-Admin-Token'] = token
    }
  }
  return config
})

// ============ 系统 ============
// 侧边栏状态灯：真实探活（含数据库连通性），不再用业务接口冒充健康检查
export function fetchHealth() {
  return http.get('/health').then((r) => r.data)
}

// 房价来源登记：公开只读、不查库，价格旁「来源」徽章与来源卡共用一次请求。
// 模块级 promise 缓存避免地图 / 列表 / 统计页重复拉取；失败时清空以便重试。
let priceBaselinePromise = null
export function fetchPriceBaseline() {
  if (!priceBaselinePromise) {
    priceBaselinePromise = http.get('/poi/price-baseline').then((r) => r.data).catch((e) => {
      priceBaselinePromise = null
      throw e
    })
  }
  return priceBaselinePromise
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

// 带协商缓存的地图点图层请求：上次响应带 ETag 时走 If-None-Match，
// 304（数据未变）返回 notModified=true 且不携带数据，200 返回新数据与新 ETag。
// 用途：图层已载入内存后，切回标签页 / 定时刷新只做廉价校验，避免全量重拉。
export function fetchMapPointsConditional(params = {}, etag = null) {
  return http
    .get('/poi/map', {
      params,
      headers: etag ? { 'If-None-Match': etag } : undefined,
      // axios 默认把 304 当错误；协商语义里 304 是「命中」，必须放行
      validateStatus: (s) => (s >= 200 && s < 300) || s === 304,
    })
    .then((r) => ({
      notModified: r.status === 304,
      data: r.status === 304 ? null : r.data,
      etag: r.headers?.etag || null,
    }))
}

// 地址 / 名称智能搜索：本地库模糊匹配（含拼音），可带 lng/lat 返回距离
export function fetchPoiSearch(params = {}) {
  return http.get('/poi/search', { params }).then((r) => r.data)
}

// 一句话查：中文口语 → 结构化筛选 → 直接返回结果与「理解结果」（interpreted）。
// 只读接口，不需要管理令牌；超时给到 30s，因为大模型解析本身可能慢于普通查询，
// 用默认 20s 会在模型偶发变慢时把一个可用功能显示成「请求失败」。
export function fetchAsk(body = {}) {
  return http.post('/poi/ask', body, { timeout: 30000 }).then((r) => r.data)
}

// 框选查询：返回矩形范围内（min_lng/min_lat/max_lng/max_lat）的银行与小区
export function fetchPointsInBounds(params = {}) {
  return http.get('/poi/bounds', { params }).then((r) => r.data)
}

// 房价构成解释：把某个小区的入库均价拆成「基准带 / 特征加成 / 波动带 / 可信度」。
// 每次点开才请求（不预取）：一个小区一次，带 60s 内存缓存，同一卡片反复开合不重复打网络。
const priceExplainCache = new Map()

export function fetchPriceExplain(communityId) {
  const key = String(communityId)
  const hit = priceExplainCache.get(key)
  if (hit && Date.now() - hit.at < 60000) return Promise.resolve(hit.data)
  return http
    .get(`/poi/community/${communityId}/price-explain`)
    .then((r) => {
      priceExplainCache.set(key, { data: r.data, at: Date.now() })
      return r.data
    })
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

// 数据质量四维指标 + 14 天更新趋势。公开只读、不含个人信息；
// 与下面三个统计接口分开请求，旧版后端没有这两个路径时不影响原有图表。
export function fetchFreshness(city) {
  return http.get('/poi/stats/freshness', { params: { city } }).then((r) => r.data)
}

// 闭环三数：纠错采纳率、平均审核时长、真实值占比 + 查询驱动抓取证据
export function fetchClosedLoop() {
  return http.get('/poi/stats/closed-loop').then((r) => r.data)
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
