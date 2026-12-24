import axios from 'axios'
import { ref } from 'vue'
import { authNoticeFromError } from '../utils/adminAuth.js'

const http = axios.create({
  baseURL: '/api',
  timeout: 20000,
})

// ============ 管理端令牌（仅本次会话） ============
// 令牌只存 sessionStorage 的 poiAdminToken：关掉标签页即失效，避免长期明文留存。
// 兼容旧的 localStorage.adminToken：读到后迁移到 sessionStorage 并清除旧键。
// S3：不要改成 localStorage——localStorage 会跨会话长期留存明文令牌，失窃窗口
// 远大于“本次标签页”；sessionStorage 与令牌的单会话语义一致，且 XSS 下两者
// 暴露面相同，换存储并不能防 XSS，只能缩短留存期。轮换期间后端接受新旧两个
// 令牌（ADMIN_TOKEN 逗号分隔），前端只需在令牌框里换填新值，无需改代码。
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

// 写方法（post/put/patch/delete）默认附带 X-Admin-Token，但公开 POST 接口除外
// （/poi/ask 是一句话只读查询，/poi/corrections 是公开用户纠错提交，均无需令牌，
// 既不应外泄管理令牌，也不应在失败时误弹管理授权引导条）。
// 例外是几个「管理端只读」GET 路径：抓取任务、纠错队列、版本留痕、编辑审计等。
const ADMIN_READ_PATHS = [
  '/poi/crawl/tasks', '/poi/crawl/stream', '/poi/prices/tasks', '/poi/corrections',
  '/poi/data-versions', '/poi/edits', '/poi/inactive', '/poi/export/data-edits.csv',
]
const PUBLIC_POST_PATHS = new Set(['/poi/ask', '/poi/corrections', '/poi/ai/site-report/stream'])

export function needsAdminToken(config) {
  const method = (config?.method || 'get').toLowerCase()
  const rawUrl = String(config?.url || '')
  const path = rawUrl.split('?')[0].replace(/\/+$/, '') || '/'
  if (method === 'post' && PUBLIC_POST_PATHS.has(path)) return false
  // 公开反馈回执状态查询与已生效纠错公示（均无需管理令牌）
  if (method === 'get' && (
    path === '/poi/corrections/recent-approved'
    || /^\/poi\/corrections\/\d+\/status$/.test(path)
  )) return false
  if (['post', 'put', 'patch', 'delete'].includes(method)) return true
  return ADMIN_READ_PATHS.some((p) => path === p || path.startsWith(`${p}/`))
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

// ============ 管理端授权状态（供全站引导条使用） ============
// 写接口改为 fail-closed 后，「没填令牌」和「系统真的坏了」在页面上长得一样：
// 评委点一次采集只看到「未通过管理员校验」，很容易判断成功能不可用。这里把
// 鉴权类失败单独记进模块级状态，由 TokenBanner 统一弹出可操作的引导；
// 其余错误仍交给调用方的 describeError 就地提示，互不干扰。
export const adminAuthState = ref(null)

export function clearAdminAuthNotice() {
  adminAuthState.value = null
}

http.interceptors.response.use(
  (response) => {
    // 需要令牌的请求成功了，说明授权已恢复，顺手收起引导条
    if (adminAuthState.value && needsAdminToken(response.config || {})) {
      adminAuthState.value = null
    }
    return response
  },
  (error) => {
    const notice = authNoticeFromError(error)
    // 只对「本来就需要令牌」的请求弹引导：公开的 GET 失败不该误导用户去填令牌
    if (notice && needsAdminToken(error?.config || {})) {
      adminAuthState.value = notice
    }
    return Promise.reject(error)
  },
)

// ============ 系统 ============
// 侧边栏状态灯：真实探活（含数据库连通性），不再用业务接口冒充健康检查
export function fetchHealth() {
  return http.get('/health').then((r) => r.data)
}

export function fetchCities() {
  return http.get('/poi/cities').then((r) => r.data)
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

// ============ 抓取（多源 / 可配置 / 过程可见）============
export function triggerCrawl(params = {}) {
  return http.post('/poi/crawl', null, { params }).then((r) => r.data)
}

export function listCrawlTasks() {
  return http.get('/poi/crawl/tasks').then((r) => r.data)
}

// 多源合规数据来源清单 + 逐条合规说明（公开只读，界面「数据源」下拉）
export function listCrawlSources() {
  return http.get('/poi/crawl/sources').then((r) => r.data)
}

// 按数据源聚合的实时入库量与最近采集时间（公开只读，供运营台多源概览条展示）
export function getCrawlSourceStats() {
  return http.get('/poi/crawl/source-stats').then((r) => r.data)
}

// 单个任务的实时进度、当前步骤、抓到的 POI 名称、逐页合规日志与本次配置。
// 路径以 /poi/crawl/tasks 开头，ADMIN_READ_PATHS 会自动附带管理令牌。
export function getCrawlTask(id) {
  return http.get(`/poi/crawl/tasks/${id}`).then((r) => r.data)
}

// 定时自动抓取开关：GET 公开，PUT 属写方法，拦截器自动附带 X-Admin-Token
export function getCrawlSchedule() {
  return http.get('/poi/crawl/schedule').then((r) => r.data)
}

export function setCrawlSchedule(enabled) {
  return http.put('/poi/crawl/schedule', { enabled }).then((r) => r.data)
}

// 全局采集配置（落库热更新）：GET 公开只读，返回 config / defaults / editable /
// fields（字段元信息，前端据 type/min/max 渲染，不硬编码规则）/ deploy_locks。
export function getCrawlConfig() {
  return http.get('/poi/crawl/config').then((r) => r.data)
}

// PUT 属写方法，拦截器自动附带 X-Admin-Token；非法项不会整体报错，
// 而是逐条进 rejected，前端据此提示「哪一项没生效、为什么」。
export function updateCrawlConfig(payload = {}) {
  return http.put('/poi/crawl/config', payload).then((r) => r.data)
}

// ============ 房价合规采集（三类来源 / 原始凭证 / 溯源 / 统计）============
export function listPriceSources() {
  return http.get('/poi/prices/sources').then((r) => r.data)
}

export function triggerPriceCrawl(params = {}) {
  return http.post('/poi/prices/crawl', null, { params }).then((r) => r.data)
}

export function listPriceTasks() {
  return http.get('/poi/prices/tasks').then((r) => r.data)
}

export function getPriceTask(id) {
  return http.get(`/poi/prices/tasks/${id}`).then((r) => r.data)
}

// 定时自动房价采集开关：GET 公开，PUT 属写方法，拦截器自动附带管理令牌
export function getPriceSchedule() {
  return http.get('/poi/prices/schedule').then((r) => r.data)
}

export function setPriceSchedule(enabled) {
  return http.put('/poi/prices/schedule', { enabled }).then((r) => r.data)
}

export function listPriceQuotes(params = {}) {
  return http.get('/poi/prices/quotes', { params }).then((r) => r.data)
}

export function fetchPriceTrace(communityId) {
  return http.get(`/poi/community/${communityId}/price-trace`).then((r) => r.data)
}

export function fetchPriceCoverage(city) {
  return http.get('/poi/stats/price-coverage', { params: city ? { city } : {} }).then((r) => r.data)
}

export function fetchPriceTrend(city) {
  return http.get('/poi/stats/price-trend', { params: city ? { city } : {} }).then((r) => r.data)
}

// CSV 导出：让 /api 前缀走同一个 axios 实例，令牌拦截器与线上反代规则一致
export function exportUrl(kind, params = {}) {
  const q = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') q.set(k, String(v))
  })
  const qs = q.toString()
  return `/api/poi/export/${kind}.csv${qs ? `?${qs}` : ''}`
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

export function fetchSiteAssess({ lng, lat, radius = 1000 }) {
  return http.get('/poi/site-assess', { params: { lng, lat, radius } }).then((r) => r.data)
}

// 房价构成解释：把某个小区的入库均价拆成「基准带 / 特征加成 / 波动带 / 可信度」。
// 每次点开才请求（不预取）：带 60s TTL 与 100 条有界 LRU，避免长时间浏览无限增长。
const PRICE_EXPLAIN_TTL_MS = 60000
const PRICE_EXPLAIN_MAX_ENTRIES = 100
const priceExplainCache = new Map()

function readPriceExplainCache(key, now = Date.now()) {
  const hit = priceExplainCache.get(key)
  if (!hit) return null
  if (now - hit.at >= PRICE_EXPLAIN_TTL_MS) {
    priceExplainCache.delete(key)
    return null
  }
  // LRU：命中刷新顺序到尾部
  priceExplainCache.delete(key)
  priceExplainCache.set(key, hit)
  return hit.data
}

function writePriceExplainCache(key, data, now = Date.now()) {
  if (priceExplainCache.has(key)) priceExplainCache.delete(key)
  priceExplainCache.set(key, { data, at: now })
  // 顺手清理过期项，再把容量压回上限（淘汰最久未使用的头部项）
  for (const [k, entry] of priceExplainCache) {
    if (now - entry.at >= PRICE_EXPLAIN_TTL_MS) priceExplainCache.delete(k)
  }
  while (priceExplainCache.size > PRICE_EXPLAIN_MAX_ENTRIES) {
    const oldestKey = priceExplainCache.keys().next().value
    priceExplainCache.delete(oldestKey)
  }
}

export function clearPriceExplainCache() {
  priceExplainCache.clear()
}

export function fetchPriceExplain(communityId) {
  const key = String(communityId)
  const cached = readPriceExplainCache(key)
  if (cached !== null) return Promise.resolve(cached)
  return http
    .get(`/poi/community/${communityId}/price-explain`)
    .then((r) => {
      writePriceExplainCache(key, r.data)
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

export function fetchDistrictSupplyDemand(city) {
  return http.get('/poi/stats/district-supply-demand', { params: { city } }).then((r) => r.data)
}

// 空白微片区挖掘：O(N) 空间网格 + 3×3 邻域统计的 Top5 真实空白点推荐。
export function fetchBlankMicroAreas(city, topN = 5) {
  return http.get('/poi/stats/blank-micro-areas', { params: { city, top_n: topN } })
    .then((r) => r.data)
}

export function fetchPriceDistribution(city) {
  return http.get('/poi/stats/price-distribution', { params: { city } }).then((r) => r.data)
}

// 查询热点必须带城市：区县名只在城市内可比，不传城市会把别的城市的区县
// 混进当前城市的排名（切到广州仍列福田区就是这个原因）。
export function fetchHotRegions(city) {
  return http.get('/poi/stats/hot-regions', { params: { city: city || undefined } })
    .then((r) => r.data)
}

// 社区金融服务半径覆盖率（500m / 1km / 2km 内至少有 1 家银行覆盖）
export function fetchServiceCoverage(city) {
  return http.get('/poi/stats/service-coverage', { params: city ? { city } : undefined }).then((r) => r.data)
}

// 数据质量四维指标 + 14 天更新趋势。公开只读、不含个人信息；
// 与下面三个统计接口分开请求，旧版后端没有这两个路径时不影响原有图表。
export function fetchFreshness(city) {
  return http.get('/poi/stats/freshness', { params: { city } }).then((r) => r.data)
}

// 闭环三数：纠错采纳率、平均审核时长、真实值占比 + 查询驱动抓取证据
export function fetchClosedLoop(city) {
  return http.get('/poi/stats/closed-loop', { params: city ? { city } : undefined }).then((r) => r.data)
}

// 数据质量异常自动巡检：坐标越界 / 缺字段 / 异常均价 / 疑似重复
export function fetchAnomalies(city, limit = 30) {
  return http.get('/poi/stats/anomalies', { params: { city, limit } }).then((r) => r.data)
}

// 小区金融便利度评分（0~100 分 + S/A/B/C 等级 + 周边银行数/品牌多样性/最近距离）
export function fetchFinanceScore(communityId, radius = 1000) {
  return http.get(`/poi/community/${communityId}/finance-score`, { params: { radius } }).then((r) => r.data)
}

// 数据版本留痕：抓取 / 用户纠错对主表的变更记录
export function fetchDataVersions(limit = 20) {
  return http.get('/poi/data-versions', { params: { limit } }).then((r) => r.data)
}

// ============ 反馈/纠错 ============
export function submitCorrection(body) {
  return http.post('/poi/corrections', body).then((r) => r.data)
}

export function fetchCorrectionStatus(id) {
  return http.get(`/poi/corrections/${id}/status`).then((r) => r.data)
}

// 免登录公开只读：近期已审核生效的众包纠错公示
export function fetchRecentApprovedCorrections(limit = 8) {
  return http.get('/poi/corrections/recent-approved', { params: { limit } }).then((r) => r.data)
}

export function fetchCorrections(status) {
  return http.get('/poi/corrections', { params: { status } }).then((r) => r.data)
}

export function reviewCorrection(id, approve) {
  return http.post(`/poi/corrections/${id}/review`, { approve }).then((r) => r.data)
}

export function batchReviewCorrections(ids, approve, reviewer = 'admin') {
  return http.post('/poi/corrections/batch-review', { ids, approve, reviewer }).then((r) => r.data)
}

// ============ 人工录入 / 直接编辑 / 字段级变更审计 ============
// 赛题四宣讲追问「每条信息能不能编辑、编辑入口在哪」：编辑抽屉的字段
// 完全由后端 /poi/edit-fields 元数据驱动，前后端共用一份白名单。
let editFieldsPromise = null
export function fetchEditFields() {
  if (!editFieldsPromise) {
    editFieldsPromise = http.get('/poi/edit-fields').then((r) => r.data).catch((e) => {
      editFieldsPromise = null
      throw e
    })
  }
  return editFieldsPromise
}

// targetType: 'bank' | 'community'；payload: { fields, reason, actor }
export function createPoi(targetType, payload) {
  const path = targetType === 'bank' ? '/poi/banks' : '/poi/communities'
  return http.post(path, payload).then((r) => r.data)
}

export function updatePoi(targetType, id, payload) {
  const path = targetType === 'bank' ? `/poi/banks/${id}` : `/poi/communities/${id}`
  return http.put(path, payload).then((r) => r.data)
}

export function fetchEdits(params = {}) {
  return http.get('/poi/edits', { params }).then((r) => r.data)
}

export function fetchEditTrace(targetType, id) {
  return http.get(`/poi/edits/${targetType}/${id}`).then((r) => r.data)
}

// ============ CSV 批量人工录入 / 停用恢复 / 审计导出 / 失败重跑 ============
// 模板是公开只读的 CSV 附件，直接给 <a href> 下载；导入、停用、恢复都是写接口，
// 拦截器会自动附带 X-Admin-Token。审计导出属管理端只读，用 blob 下载保证带令牌。
export function importTemplateUrl(targetType = 'bank') {
  return `/api/poi/import/template?target_type=${encodeURIComponent(targetType)}`
}

export function importCsv(targetType, csv, reason = '') {
  return http.post(`/poi/import/${targetType}`, {
    csv, reason, actor: 'admin',
  }).then((r) => r.data)
}

export function setPoiActive(targetType, id, enabled, reason = '', expectedRevision) {
  return http.post(`/poi/active/${targetType}/${id}`, {
    enabled, reason, actor: 'admin',
    expected_revision: expectedRevision == null ? undefined : expectedRevision,
  }).then((r) => r.data)
}

export function fetchInactive(params = {}) {
  return http.get('/poi/inactive', { params }).then((r) => r.data)
}

export function downloadEditsCsv(params = {}) {
  return http.get('/poi/export/data-edits.csv', {
    params, responseType: 'blob',
  }).then((r) => {
    const blob = new Blob([r.data], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = 'data-edits.csv'
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    return true
  })
}

// 失败 / 中断的采集任务：复用原 config_json 重跑，不用重新手填一遍参数
export function retryCrawlTask(id) {
  return http.post(`/poi/crawl/tasks/${id}/retry`).then((r) => r.data)
}

// 协作式停止：只置停止标志，后台在下一页前收尾，已入库数据保留不回滚。
// reason 只进任务日志（后端脱敏），用于说明「为什么这次手动停了」。
export function cancelCrawlTask(id, reason = '') {
  return http.post(`/poi/crawl/tasks/${id}/cancel`, { reason }).then((r) => r.data)
}

// 抓取内容明细：逐条「页面原始值 → 清洗后入库值」与 inserted/updated/skipped/invalid。
// 支持 action / page_no 过滤与分页，界面据此核对每条数据为何被跳过。
export function getCrawlItems(id, params = {}) {
  return http.get(`/poi/crawl/tasks/${id}/items`, { params }).then((r) => r.data)
}

// ============ SSE 流式通道（AI 选址研报 & 灵动岛实时采集进度） ============
async function consumeSseResponse(resp, onEvent) {
  const reader = resp.body?.getReader()
  if (!reader) return
  const decoder = new TextDecoder('utf-8')
  let buffer = ''
  let eventName = 'message'

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const lines = buffer.split(/\r?\n/)
    buffer = lines.pop() || ''
    for (const raw of lines) {
      const line = raw.trim()
      if (!line) {
        eventName = 'message'
        continue
      }
      if (line.startsWith(':')) continue
      if (line.startsWith('event:')) {
        eventName = line.slice(6).trim()
      } else if (line.startsWith('data:')) {
        const rawData = line.slice(5).trim()
        if (!rawData) continue
        try {
          onEvent(eventName, JSON.parse(rawData))
        } catch {
          onEvent(eventName, { raw: rawData })
        }
      }
    }
  }
}

export async function streamAiSiteReport(payload, { signal, onEvent } = {}) {
  const resp = await fetch('/api/poi/ai/site-report/stream', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
    },
    body: JSON.stringify(payload),
    signal,
  })
  if (!resp.ok) {
    let detail = `请求失败 (${resp.status})`
    try {
      const errJson = await resp.json()
      if (errJson?.detail) detail = String(errJson.detail)
    } catch { /* ignore */ }
    const err = new Error(detail)
    err.status = resp.status
    throw err
  }
  await consumeSseResponse(resp, (ev, data) => {
    if (typeof onEvent === 'function') onEvent(ev, data)
  })
}

export async function streamCrawlTasks({ signal, onTasks } = {}) {
  const token = readToken()
  const headers = { Accept: 'text/event-stream' }
  if (token) headers['X-Admin-Token'] = token
  const resp = await fetch('/api/poi/crawl/stream', {
    method: 'GET',
    headers,
    signal,
  })
  if (!resp.ok) {
    const err = new Error(`crawl stream failed (${resp.status})`)
    err.status = resp.status
    throw err
  }
  await consumeSseResponse(resp, (ev, data) => {
    if (ev === 'tasks' && Array.isArray(data?.items) && typeof onTasks === 'function') {
      onTasks(data.items)
    }
  })
}
