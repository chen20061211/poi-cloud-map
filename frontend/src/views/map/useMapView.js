// MapView 的全部运行逻辑：地图初始化、图层与聚类渲染、搜索与一句话查、定位、
// 信息卡与关联查询、框选、热力图、缩放滑块，以及组件生命周期内的资源回收。
//
// 单独成模块的原因：这段逻辑原本和 337 行模板挤在同一个 1861 行的单文件组件里，
// 模板读起来要不停往下翻，逻辑也没法脱离 DOM 单独被测试或复用。
// 搬出来后 .vue 只剩「模板 + 一次装配」，逻辑按域分块、块内有明确小节标题。
//
// 约定：本模块不做任何 DOM 查询，全部通过模板 ref（mapEl / searchEl / nearbyEl / sliderEl）
// 拿元素；所有对外副作用都经过高德实例 map 与 utils/ 下的纯函数。
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import Supercluster from 'supercluster'
import { computeRowScroll, resolveListLink } from './mapLink.js'
import { bankRank, createPinIconCache, markerKey, pinIcon } from './mapPins.js'
import { useMapBoxSelect } from './useMapBoxSelect.js'
import { useMapPointAssess } from './useMapPointAssess.js'
import { useMapHeatmap } from './useMapHeatmap.js'
import { useMapLocator } from './useMapLocator.js'
import { useMapZoomSlider } from './useMapZoomSlider.js'
import { describeError } from '../../utils/apiError.js'
import { createMedoidResolver, DEFAULT_MAX_PER_FRAME } from '../../utils/medoid.js'
import { useCity } from '../../composables/useCity.js'
import { loadAMap } from '../../utils/amap.js'
import { createRequestGate } from '../../utils/requestGate.js'
import { boundsToBbox } from '../../utils/mapBounds.js'
import {
  VIEWPORT_DETAIL_ZOOM,
  THINNED_PER_DISTRICT,
  shouldFetchDetail,
  mergeViewportRows,
} from '../../utils/mapViewportFetch.js'
import { selectRepresentativeClusters } from '../../utils/mapLod.js'
import { nearbyItemKey, buildNearbyCardData, panelPopupPosition, clampPopupPosition } from '../../utils/nearbyCard.js'
import { visibleSearchItems, searchDropHint } from '../../utils/searchDrop.js'
import {
  askChips, askNotes, askStatusText, askResultHint, askLatencyText,
  askAiAnswer, askResultSourceLabel, truncateAskQuery,
} from '../../utils/askView.js'
import {
  fetchMapPoints, fetchMapPointsConditional, fetchNearbyBanks, fetchNearbyCommunities,
  fetchPoiSearch, fetchAsk,
} from '../../api/poi.js'

export function useMapView() {
const mapEl = ref(null)
const searchEl = ref(null)
const popupEl = ref(null) // 信息卡 DOM：F3 按实测尺寸钳制摆位时量宽高用
const nearbyEl = ref(null) // 周边面板：从列表点开的卡片贴着它摆位
const nearbyListEl = ref(null) // 周边列表滚动容器：点击图钉后把对应行滚进可见区
const loading = ref(false)
const lodThinned = ref(false) // 远景是否触发分级代表点抽稀（供视野读数条轻提示）
const pageError = ref('') // 地图 / 点位加载失败文案（Vue 状态渲染，替代 innerHTML）
const mapHint = ref('') // 空地图提示文案
let map = null
// 地图拖动/缩放的本地渲染定时器与弹窗跟随 rAF：提升到模块级，卸载时统一清理
let loadTimer = null
let popupRaf = null
// 视野读数异常时的重渲染重试；点搜索结果后等地图停稳再摆弹窗的句柄
let renderRetryTimer = null
let renderRetryCount = 0
let pickPopupTimer = null
let pickFinish = null
// 空间聚类渲染：点位先按需拉到前端内存，用 supercluster 构建 KD-tree 空间索引，
// 拖动/缩放时本地毫秒级查询「当前视野 + 缩放级别」该显示的点，彻底消灭
// 「拖动→请求后端→全量重建 DOM」的卡顿链。每个 Marker 仍是普通 DOM 节点，
// 但同屏数量被聚类控制在几十个以内（低缩放聚合、放大逐级拆分）。
// P-F5：首屏不再无条件全量——全城视野只取每区县重要度前 50 的代表点，
// 放大到街道级（>=15）再按视野补细节（fetchViewportDetail），见
// utils/mapViewportFetch.js；热力图用代表点样本画密度。
// 品蓝图钉=银行、青色图钉=小区，无数字聚合圆圈（保留用户偏好）。
let markers = [] // 当前渲染的 AMap.Marker 实例（视野内已聚类的点）
let markerPool = new Map() // key -> Marker：跨视野复用实例，避免每次 moveend 全量 new/destroy
// 三类异步请求各自独立的门闩（框选门闩由 useMapBoxSelect 内部管理）
const pointsGate = createRequestGate() // loadPoints：图层切换 / 刷新竞态
const detailGate = createRequestGate() // fetchViewportDetail：视野细节补请求竞态
const searchGate = createRequestGate() // 关键词搜索
const nearbyGate = createRequestGate() // 周边关联查询
let clusterIndexes = { bank: null, community: null } // 分图层索引，各自独立聚类
// 聚合簇质心吸附器：同一 cluster_id 只算一次 medoid，跨拖动复用缓存。
const medoidResolver = createMedoidResolver()
// 图层内存缓存：原始点位 + 响应 ETag。图层一旦载入，开关切换零网络请求；
// 切回标签页用 If-None-Match 协商校验，304 保留缓存，200 才重建该层索引。
// 这是「切图层 / 切回页面卡顿」的根治点：数据与聚类索引本就常驻内存，
// 没有理由每次开关都全屏遮罩并重新请求全部已开启图层。
// P-F5：thinned 表示基准层是抽稀的代表点（全城视野首屏）；detailBboxes
// 记该层已补过街道级细节的视野，见 fetchViewportDetail。
const layerCache = {
  bank: { rows: [], etag: null, loaded: false, thinned: false, detailBboxes: [] },
  community: { rows: [], etag: null, loaded: false, thinned: false, detailBboxes: [] },
}
const layerTotals = reactive({ bank: 0, community: 0 }) // 已载入点位总量（图层按钮徽标）
const updating = ref(false) // 非阻塞更新中（顶部小 chip，地图保持可交互）
let highlightIds = null // 框选高亮集合（type:id）；null = 无高亮
const { getPinIcons, getActivePinIcons } = createPinIconCache()
let emphasizedMarker = null // 当前被列表强调的图钉，hover 结束只还原它

// 地址 / 名称搜索状态（检索本地库，不调高德）
const search = reactive({ keyword: '', loading: false, error: '', results: [], open: false })
// 「一句话查」状态：enabled 决定同一个输入框走「关键词」还是「自然语言」；
// data 是后端返回的完整理解结果（interpreted + 条数 + 耗时），只用于展示。
const ask = reactive({ enabled: false, engine: 'auto', data: null, truncated: false })
const askChipList = computed(() => (ask.data ? askChips(ask.data) : []))
const askNoteText = computed(() => (ask.data ? askNotes(ask.data).join('；') : ''))
const askHint = computed(() => (ask.data ? askResultHint(ask.data) : ''))
const askLatency = computed(() => (ask.data ? askLatencyText(ask.data) : ''))
const askAiAnswerText = computed(() => (ask.data ? askAiAnswer(ask.data) : ''))
const askSourceLabel = computed(() => (ask.data ? askResultSourceLabel(ask.data) : ''))
// 防御性上限：后端 limit=10，正常不折叠；地图空白由 global.css 的
// 「所有浮层保持非不透明」护栏统一根治（详见 utils/searchDrop.js 注释）。
const dropView = computed(() => visibleSearchItems(search.results))
let searchTimer = null

// 图层默认关闭：首屏不加载任何点位，避免一进页面就渲染大量 Marker 卡顿，
// 用户按需点开「银行」「小区」按钮才加载对应图层。
const layers = reactive({ bank: false, community: false })
// 底图风格：normal（标准高德）/ light（浅色选址底图，突出热力与网点）/ satellite（卫星影像+路网）
// F5：initMap 写死 whitesmoke（浅色），初始值必须是 'light' 才能让
// 「浅色」按钮高亮与实际底图一致（之前是 'normal'，首屏高亮错位）。
const basemapStyle = ref('light')
let satelliteLayers = null

function clearSatelliteLayers() {
  if (!map || !satelliteLayers) return
  try {
    if (typeof map.remove === 'function') map.remove(satelliteLayers)
  } catch { /* ignore */ }
  satelliteLayers = null
}

function setBasemapStyle(mode) {
  const next = ['normal', 'light', 'satellite'].includes(mode) ? mode : 'normal'
  basemapStyle.value = next
  if (!map) return
  if (next === 'satellite') {
    if (!satelliteLayers && window.AMap?.TileLayer?.Satellite) {
      const sat = new window.AMap.TileLayer.Satellite()
      const list = [sat]
      if (window.AMap?.TileLayer?.RoadNet) {
        list.push(new window.AMap.TileLayer.RoadNet())
      }
      satelliteLayers = list
      if (typeof map.add === 'function') map.add(satelliteLayers)
    }
    return
  }
  clearSatelliteLayers()
  if (typeof map.setMapStyle === 'function') {
    map.setMapStyle(next === 'light' ? 'amap://styles/whitesmoke' : 'amap://styles/normal')
  }
}
// anchor='panel' 表示这张卡是从周边列表点开的（贴在面板旁、不随图钉坐标漂移）
const popup = reactive({ visible: false, type: 'bank', data: {}, style: {}, anchor: 'point' })
let popupOpenedAt = 0 // 打开时间戳：忽略 AMap 图钉点击冒泡到 document 的那一次 click
let selectedMarker = null // 从列表点开时临时高亮的图钉（图层关闭时也能看到点位在哪）
const nearby = reactive({
  visible: false,
  title: '',
  items: [],
  loading: false,
  error: '',
  type: '',
  data: null, // 保存查询参数，便于「重试」
  activeKey: '', // 当前展示信息卡的列表项，同一时刻只有一张卡
  collapsed: false, // 列表折叠（只留标题栏）：窄屏省空间，点击图钉命中时会自动展开
})

// 与全局城市状态联动：原先写死'深圳'，导致切城市后地图只飞视野、点位仍是深圳的。
// 现用 useCity 的响应式 currentCity，请求与切换处理都读 .value。
const { currentCity, currentCityMeta, loadCities } = useCity()
const city = currentCity
const CENTER = [114.057868, 22.543099]
// 当前视野读数（地图 moveend / zoomend 时同步）
const view = reactive({ lng: CENTER[0], lat: CENTER[1], zoom: 12 })
// 已载入点位数（renderFromIndex 时更新）
const counts = reactive({ bank: 0, community: 0 })

// ============ 拆分的四个地图交互子模块 ============
const {
  ZOOM_MIN, ZOOM_MAX, zoomPct, sliderEl,
  zoomToPct, pctToZoom, syncZoomSlider, zoomBy,
  onSliderDown, onSliderMove, onSliderUp, applySliderDrag,
  cleanupZoomSlider,
} = useMapZoomSlider({ getMap: () => map })

const {
  locating, myPos, locate, locateByIp,
  geoPermissionState, locateErrorText, showMyLocation,
  cleanupLocator,
} = useMapLocator({ getMap: () => map, pageError, mapHint })

const {
  showHeatmap, heatmapMode, canvasSupported, toggleHeatmap, setHeatmapMode, updateHeatmap, clearHeatmap,
} = useMapHeatmap({
  getMap: () => map,
  layers,
  getCommunities: () => allCommunities,
  getBanks: () => allBanks,
  loadPoints: () => loadPoints(),
  mapHint,
})

const {
  boxing, box, boxGate, hasActiveBox,
  toggleBoxSelect, stopBoxSelect, queryBox,
  highlightBoxed, resetHighlight, closeBox,
  cleanupBoxSelect,
} = useMapBoxSelect({
  getMap: () => map,
  layers,
  pageError,
  closeNearby: () => closeNearby(),
  closePopup: () => closePopup(),
  closeSiteAssess: () => closeSiteAssess(),
  onHighlightChange: (ids) => {
    highlightIds = ids
    applyHighlight()
  },
})

const {
  pickingSite, siteAssess,
  toggleSitePick, assessPoint, setSiteRadius,
  closeSiteAssess, cleanupSiteAssess,
} = useMapPointAssess({
  getMap: () => map,
  closeBox: () => {
    stopBoxSelect()
    closeBox()
  },
  closeNearby: () => closeNearby(),
  closePopup: () => closePopup(),
  onHighlightChange: (ids) => {
    highlightIds = ids
    applyHighlight()
  },
})

onMounted(() => {
  initMap()
  document.addEventListener('visibilitychange', refreshOnFocus)
  document.addEventListener('click', onDocClick)
  document.addEventListener('keydown', onKeyDown)
})

// 切回页面时校验点位是否变化（审核通过的新增/纠错会改主表）：
// 带上次 ETag 发 If-None-Match，304 即数据未变，保留内存缓存零重建；
// 200 才更新缓存并重建索引。正在框选时不打断，避免用户选区被清空。
async function refreshOnFocus() {
  if (document.visibilityState !== 'visible') return
  if (hasActiveBox()) return
  const loaded = ['bank', 'community'].filter((k) => layerCache[k].loaded)
  if (!loaded.length) return
  const seq = pointsGate.next()
  updating.value = true
  try {
    await fetchLayers(loaded, seq)
  } catch {
    // 校验失败（网络抖动等）保留旧数据即可，不打扰用户
  } finally {
    if (pointsGate.isCurrent(seq)) updating.value = false
  }
}

onBeforeUnmount(() => {
  pointsGate.invalidate()
  searchGate.invalidate()
  nearbyGate.invalidate()
  document.removeEventListener('visibilitychange', refreshOnFocus)
  document.removeEventListener('click', onDocClick)
  document.removeEventListener('keydown', onKeyDown)
  clearSelectedPoint()
  emphasizedMarker = null
  cleanupZoomSlider()
  if (searchTimer) { clearTimeout(searchTimer); searchTimer = null }
  if (loadTimer) { clearTimeout(loadTimer); loadTimer = null }
  if (warmupTimer) {
    if (warmupIsIdle && typeof window.cancelIdleCallback === 'function') {
      window.cancelIdleCallback(warmupTimer)
    } else {
      clearTimeout(warmupTimer)
    }
    warmupTimer = null
  }
  if (popupRaf) { cancelAnimationFrame(popupRaf); popupRaf = null }
  if (renderRetryTimer) { clearTimeout(renderRetryTimer); renderRetryTimer = null }
  if (pickPopupTimer) { clearTimeout(pickPopupTimer); pickPopupTimer = null }
  if (pickFinish && map) {
    try {
      map.off('moveend', pickFinish)
      map.off('zoomend', pickFinish)
    } catch { /* 地图可能已销毁 */ }
    pickFinish = null
  }
  cleanupBoxSelect()
  cleanupSiteAssess()
  clearMarkers()
  cleanupLocator()
  clearHeatmap()
  if (map) {
    map.destroy()
    map = null
  }
})

// 点击地图 / 页面其它区域时：收起搜索结果，并关掉当前点位信息卡。
// 卡片内部、周边面板内部（含关闭/重试/框选详情）都不算「空白处」。
function onDocClick(e) {
  if (search.open && searchEl.value && !searchEl.value.contains(e.target)) search.open = false
  if (!popup.visible) return
  // AMap 图钉的 click 会冒泡到 document；openPopup 刚执行过就不当作点空白
  if (Date.now() - popupOpenedAt < 120) return
  const t = e.target
  if (t?.closest?.('.info-popup')) return
  // 价格来源卡 Teleport 到 body，点它（含里面的外链）不能算「点地图空白」
  if (t?.closest?.('.ps-pop')) return
  if (t?.closest?.('.nearby-panel')) {
    // 面板内的空白区域同样算「点空白处」；列表项 / 重试 / 关闭等控件不误关
    if (t?.closest?.('button, a, input, [role="button"]')) return
    closePopup()
    return
  }
  closePopup()
}

// Esc 按层级逐层关闭（G5/G1/F7）：信息卡 → 搜索下拉 → 框选模式 → 选点模式。
// 用 stopImmediatePropagation：App 的抽屉也在 document 上监听 Esc（后注册），
// 只 stopPropagation 拦不住同一节点的后续监听器，会出现「卡和抽屉一起关」。
// 注意本监听器注册早于 App（子组件先 mounted），所以能先拦住。
function onKeyDown(e) {
  if (e.key !== 'Escape') return
  if (popup.visible) {
    e.stopImmediatePropagation()
    closePopup()
    return
  }
  if (search.open) {
    e.stopImmediatePropagation()
    search.open = false
    return
  }
  if (boxing.value) {
    e.stopImmediatePropagation()
    stopBoxSelect()
    return
  }
  if (pickingSite.value) {
    e.stopImmediatePropagation()
    toggleSitePick()
  }
}

// 统一关闭入口：卡片、列表选中高亮、临时图钉一起复位，避免留下半套状态
function closePopup() {
  popup.visible = false
  popup.anchor = 'point'
  nearby.activeKey = ''
  clearSelectedPoint()
}

// 周边列表项的反面类型：银行 → 小区，小区 → 银行
function nearbyItemType() {
  return nearby.type === 'bank' ? 'community' : 'bank'
}

// ============ 地址 / 名称搜索 ============
// 后端 /poi/search 已做模糊 + pg_trgm + 拼音 + 别名匹配；
// 全程只查本地 PostgreSQL，不产生高德调用费用。
// 输入防抖 300ms，并用自增序号丢弃过期响应，避免快速输入时结果乱序。
watch(() => search.keyword, (val) => {
  // 关键词任何变化（含清空、单字母、清空搜索结果）都先让在途搜索响应失效，
  // 再统一重置加载/结果/错误/展开状态，避免旧结果回填到新关键词的下拉里。
  searchGate.invalidate()
  if (searchTimer) { clearTimeout(searchTimer); searchTimer = null }
  search.loading = false
  search.results = []
  search.error = ''
  search.open = false
  // 换词就把上一次的解析结果一起撤掉，避免「新问题配旧理解」这种最容易误导人的组合
  ask.data = null
  const kw = (val || '').trim()
  if (!kw) return
  // 单个字母检索范围过大，等用户多打一位再查
  if (kw.length < 2 && /^[a-z]$/i.test(kw)) return
  // 一句话查只在 Enter / 点「解析」时提交：大模型按字符变化触发等于每敲一个字
  // 打一次外网，既慢又费额度，而且半句话解析出来的条件几乎必然是错的。
  if (ask.enabled) return
  searchTimer = setTimeout(() => doSearch(), 300)
})

// 切换「一句话查」：清掉在途请求与上一次结果，避免两种模式的结果互相污染
function toggleAsk() {
  ask.enabled = !ask.enabled
  searchGate.invalidate()
  if (searchTimer) { clearTimeout(searchTimer); searchTimer = null }
  search.loading = false
  search.results = []
  search.error = ''
  search.open = false
  ask.data = null
}

// 显式切换解析引擎：auto（DeepSeek 优先并自动降级） / rules（仅本地规则，零数据外发）
function toggleAskEngine() {
  ask.engine = ask.engine === 'auto' ? 'rules' : 'auto'
  if (ask.enabled && search.keyword.trim() && ask.data) {
    doAsk()
  }
}

async function doSearch() {
  // 清掉未触发的防抖定时器，避免按 Enter 与 300ms 防抖各发一次请求
  if (searchTimer) { clearTimeout(searchTimer); searchTimer = null }
  if (ask.enabled) return doAsk()
  const kw = search.keyword.trim()
  if (!kw) {
    search.results = []
    search.error = '请输入地址或名称关键词'
    search.open = true
    return
  }
  // G11：Enter 提交也要执行与输入 watch 同样的单字母拦截（:335-337），
  // 否则按 Enter 就能绕过「单个字母检索范围过大」的限制。
  if (kw.length < 2 && /^[a-z]$/i.test(kw)) {
    search.results = []
    search.error = '单个字母检索范围过大，请再输入一位再搜索'
    search.open = true
    return
  }
  const seq = searchGate.next()
  search.loading = true
  search.error = ''
  search.results = []
  ask.data = null
  try {
    const params = { keyword: kw, limit: 10 }
    // 已定位时带上坐标：同相关度的结果里，离用户近的排前面
    if (myPos.value) {
      params.lng = myPos.value.lng
      params.lat = myPos.value.lat
    }
    if (currentCity.value) params.city = currentCity.value
    const res = await fetchPoiSearch(params)
    if (!searchGate.isCurrent(seq)) return // 已有更新请求 / 已被 invalidate，丢弃本次结果
    search.results = res.items || []
    if (!search.results.length) {
      search.error = `未找到「${kw}」相关点位`
    }
  } catch (e) {
    if (searchGate.isCurrent(seq)) {
      search.error = '检索失败：' + describeError(e)
    }
  } finally {
    if (searchGate.isCurrent(seq)) {
      search.loading = false
      search.open = true
    }
  }
}

// 一句话查：把整句中文交给 /poi/ask，后端解析 → 校验 → 复用列表查询。
// 前端不做任何「猜条件」的动作：解析结果一律以后端回传的 interpreted 为准，
// 这样「页面上显示的理解」与「真正执行的查询」永远是同一份数据。
async function doAsk() {
  if (searchTimer) { clearTimeout(searchTimer); searchTimer = null }
  // 后端 AskIn.q max_length=120：超长直接发会吃裸 422。先截断再发，并在
  // 释义区用 ask.truncated 明确提示用户，不能静默截断。
  const { q, truncated } = truncateAskQuery(search.keyword.trim())
  ask.truncated = truncated
  if (!q) {
    search.results = []
    search.error = '请先用一句话描述要找的银行或小区'
    search.open = true
    return
  }
  const seq = searchGate.next()
  search.loading = true
  search.error = ''
  search.results = []
  ask.data = null
  try {
    const body = { q, engine: ask.engine || 'auto' }
    // 已定位时带上坐标：走关键词兜底时能按距离排序，比纯相关度更贴近「附近」的语义
    if (myPos.value) {
      body.lng = myPos.value.lng
      body.lat = myPos.value.lat
    }
    if (currentCity.value) body.city = currentCity.value
    const res = await fetchAsk(body)
    if (!searchGate.isCurrent(seq)) return
    ask.data = res
    search.results = (res.results && res.results.items) || []
    if (!search.results.length && !askAiAnswer(res)) search.error = askResultHint(res)
  } catch (e) {
    if (searchGate.isCurrent(seq)) {
      search.error = '一句话查失败：' + describeError(e)
    }
  } finally {
    if (searchGate.isCurrent(seq)) {
      search.loading = false
      search.open = true
    }
  }
}


// 选中一条搜索结果：必要时打开对应图层，飞到该点并弹窗。
// 旧实现无条件 setZoomAndCenter(16, ...)：从全市视角一次跨 4 级会重载整屏
// 底图瓦片、同屏点位从几百骤减到十几个，视觉上就是「地图卡一下、点没了」。
// 现在：目标点已在高倍视野内就完全不动地图；否则最多放到 15 级，
// 并等 moveend / zoomend 真正停稳后再按新像素位置摆弹窗（原来固定延时 60ms
// 落在缩放动画中间，弹窗会先出现在错误位置再跳一下）。
async function pickResult(item) {
  const type = item.type
  const lng = Number(item.lng)
  const lat = Number(item.lat)
  search.open = false
  // 选中搜索结果 / 地图定位时，退出尚未完成的框选或选点拾取态，
  // 避免随后点地图关闭信息卡时误触发框选拖拽或选点测算。
  if (boxing.value) stopBoxSelect()
  if (pickingSite.value) toggleSitePick()
  if (!Number.isFinite(lng) || !Number.isFinite(lat)) {
    pageError.value = '该点位缺少坐标，暂无法在地图上定位'
    return
  }
  // 列表接口返回的小区没有 facility_types（地图接口才有），本地补一份给弹窗用
  const data = {
    ...item,
    facility_types: item.facility_types
      || [...new Set((item.facilities || []).map((f) => f?.type).filter(Boolean))],
  }
  // 在线实时检索点位不在本地图层里，不触发本地图层加载；飞过去后补一枚临时图钉
  const isOnline = Boolean(item.online || (type !== 'bank' && type !== 'community'))
  const showCard = () => {
    openPopup(type, data)
    if (isOnline) {
      focusSelectedPoint(data, type === 'community' ? 'community' : 'bank')
    }
  }
  // 目标图层被关掉时先打开，否则点位不显示、弹窗也无对应 marker
  if (!isOnline && !layers[type]) {
    layers[type] = true
    await loadPoints()
  }
  if (!map) { showCard(); return }

  const curZoom = map.getZoom() || 12
  let inside = false
  try {
    const bounds = map.getBounds?.()
    inside = !!(bounds && typeof bounds.contains === 'function'
      && bounds.contains(new window.AMap.LngLat(lng, lat)))
  } catch { inside = false }
  // 已在高倍视野内：只弹窗，零缩放、零瓦片重载
  if (inside && curZoom >= 15) { showCard(); return }

  const targetZoom = Math.min(ZOOM_MAX, Math.max(curZoom, 15))
  // 清掉上一次未完成的飞行，避免连点两条结果时弹窗互相覆盖
  if (pickPopupTimer) { clearTimeout(pickPopupTimer); pickPopupTimer = null }
  if (pickFinish && map) {
    try {
      map.off('moveend', pickFinish)
      map.off('zoomend', pickFinish)
    } catch { /* 地图可能已销毁 */ }
  }
  let done = false
  pickFinish = () => {
    if (done) return
    done = true
    if (pickPopupTimer) { clearTimeout(pickPopupTimer); pickPopupTimer = null }
    try {
      map.off('moveend', pickFinish)
      map.off('zoomend', pickFinish)
    } catch { /* 地图可能已销毁 */ }
    pickFinish = null
    showCard()
  }
  map.on('moveend', pickFinish)
  map.on('zoomend', pickFinish)
  // 个别版本在中心 / zoom 未真正变化时可能不发事件，兜底保证弹窗一定出现
  pickPopupTimer = setTimeout(pickFinish, 700)
  map.setZoomAndCenter(targetZoom, [lng, lat])
}

// 初始化地图：失败时用 Vue 状态提示，不再写 innerHTML，避免 XSS
async function initMap() {
  pageError.value = ''
  mapHint.value = ''
  loading.value = true
  try {
    // G15：先等城市列表就绪再建图。App mounted 才调 loadCities，而子组件
    // mounted 更早——不等的话地图先按深圳 fallback 中心初始化，
    // loadCities 恢复非 fallback 城市后又要发 poi:city-changed 重载一次。
    await loadCities()
    const AMap = await loadAMap()
    if (!map) {
      const initialCenter = Array.isArray(currentCityMeta.value?.center)
        ? currentCityMeta.value.center : CENTER
      map = new AMap.Map(mapEl.value, {
        zoom: currentCityMeta.value?.zoom || 12,
        center: initialCenter, // 当前城市中心（含 localStorage 恢复的城市）
        viewMode: '2D',
        zooms: [ZOOM_MIN, ZOOM_MAX], // 允许到 20 级，最高级展开同坐标聚合簇
        // 素色底图，与纸面图志统一
        mapStyle: 'amap://styles/whitesmoke',
      })
      // 左下角比例尺：显示当前视野的距离刻度，随缩放自动变化
      if (AMap.Scale) {
        map.addControl(new AMap.Scale({ position: 'LB' }))
      }
      map.on('moveend', syncView)
      map.on('zoomend', syncView)
      // 点地图空白处收起信息卡；若正处于「选点测算」模式则以点击坐标发起半径评估。
      map.on('click', (e) => {
        if (pickingSite.value && e?.lnglat) {
          assessPoint(e.lnglat.getLng(), e.lnglat.getLat())
          return
        }
        if (!popup.visible || Date.now() - popupOpenedAt < 120) return
        closePopup()
      })
      // 地图拖动/缩放时，让已打开的弹窗跟随图钉重新定位（rAF 节流，避免拖动高频触发 DOM 抖动）
      const schedulePopup = () => {
        if (popupRaf) return
        popupRaf = requestAnimationFrame(() => {
          popupRaf = null
          positionPopup()
        })
      }
      map.on('moveend', schedulePopup)
      map.on('zoomend', schedulePopup)
      map.on('mapmove', schedulePopup) // 拖动过程中实时跟随，弹窗不滞后于图钉
      // 视野变化时先走本地空间索引聚类渲染（毫秒级，不再请求后端）；
      // P-F5：基准层是抽稀代表点且已放大到街道级时，再按当前视野补一次
      // 细节请求（fetchViewportDetail 内判是否需要补，已补过的视野不重复发）。
      // 防抖：停止拖动 150ms 后重渲染；地图实时跟随事件 mapmove 不触发重绘避免高频开销。
      const scheduleLoad = () => {
        if (loadTimer) clearTimeout(loadTimer)
        loadTimer = setTimeout(() => {
          loadTimer = null
          renderFromIndex()
          fetchViewportDetail()
        }, 150)
      }
      map.on('moveend', scheduleLoad)
      map.on('zoomend', scheduleLoad)
      syncView()
    }
  } catch (e) {
    pageError.value = '地图加载失败：' + describeError(e, '请检查网络或高德 Key 配置')
    loading.value = false
    return
  }
  // 全屏遮罩只服务于高德 JS 初始化这一段；之后点位更新一律走
  // 非阻塞 updating chip，地图与已有 marker 始终可交互。
  loading.value = false
  await loadPoints()
}

// 同步视野读数
function syncView() {
  if (!map) return
  const c = map.getCenter()
  view.lng = c.getLng()
  view.lat = c.getLat()
  view.zoom = map.getZoom()
  syncZoomSlider() // 滚轮/双击/拖动滑块缩放后，反向同步滑块位置
}

// 全量原始数据（供热力图使用）：layerCache.rows 的别名引用，fetchLayers 里同步
let allBanks = []
let allCommunities = []

// 拉取指定图层的基准点位并重建索引：首次开启走全量请求并记 ETag；
// 已有 ETag 的后续刷新走 If-None-Match 协商，304 保留内存缓存零重建。
// P-F5：全城视野（zoom < 15）首屏不拉全量——按 cache.thinned 取每区县
// 重要度前 50 的代表点（后端 per_district，见 utils/mapViewportFetch.js）；
// 街道级细节由 fetchViewportDetail 在放大后按视野补。ETag 仍按本次请求
// 的实际参数算（后端指纹含 per_district），协商语义不变。
async function fetchLayers(kinds, seq) {
  const updatedKinds = []
  // 逐图层并发请求：两层首次开启时总耗时≈单层耗时，而非串行相加
  await Promise.all(kinds.map(async (kind) => {
    const cache = layerCache[kind]
    const params = { city: city.value, layers: kind }
    if (cache.thinned) params.per_district = THINNED_PER_DISTRICT
    const res = await fetchMapPointsConditional(params, cache.etag)
    if (!pointsGate.isCurrent(seq)) return // 已有更新请求 / 组件已卸载，丢弃
    if (res.notModified) return // 304：数据未变，缓存与索引原样保留
    const rows = res.data?.[kind === 'bank' ? 'banks' : 'communities'] || []
    cache.rows = rows
    cache.etag = res.etag
    cache.loaded = true
    // 基准层整体换过：之前按视野合并的细节行已随旧 rows 一起丢掉，
    // 已补视野记录必须同步清掉，否则下次会误判「该视野已补过」。
    cache.detailBboxes = []
    layerTotals[kind] = rows.length
    updatedKinds.push(kind)
  }))
  if (!pointsGate.isCurrent(seq) || !updatedKinds.length) return
  // 只重建实际更新的图层索引，另一层的索引对象原样保留
  for (const kind of updatedKinds) buildIndex(kind)
  allBanks = layerCache.bank.rows
  allCommunities = layerCache.community.rows
  // 空态可观测：本次更新的图层接口返回 0 条时给明确提示（静默空白会被误判成前端故障）
  const empty = updatedKinds.filter((k) => !layerCache[k].rows.length)
  if (empty.length) {
    const names = empty.map((k) => (k === 'bank' ? '银行' : '小区')).join(' / ')
    mapHint.value = `「${names}」暂无点位数据`
  }
  renderFromIndex()
  if (showHeatmap.value) updateHeatmap()
}

// 入口：确保当前已开启的图层数据就绪。已载入的图层不再发请求——
// 开关切换只翻状态 + 本地重渲染，这是「切图层全屏遮罩卡顿」的根治点。
async function loadPoints() {
  const seq = pointsGate.next()
  pageError.value = ''
  mapHint.value = ''
  // G2：切图层 / 刷新时只 closeBox 不够——closeBox 不碰 boxing/mouseTool，
  // 面板关了 MouseTool 还 armed，下次拖拽仍会框选。先 stopBoxSelect 断开。
  if (hasActiveBox()) {
    stopBoxSelect()
    closeBox()
  }
  const kinds = [layers.bank && 'bank', layers.community && 'community'].filter(Boolean)
  // 两个图层都关闭：允许显示空地图 + 引导提示，无需请求
  if (!kinds.length) {
    clearMarkers()
    mapHint.value = '选择左上角图层显示点位'
    return
  }
  const pending = kinds.filter((k) => !layerCache[k].loaded)
  if (!pending.length) {
    renderFromIndex()
    if (showHeatmap.value) updateHeatmap()
    return
  }
  // P-F5：全城视野首屏取抽稀代表点（每区县重要度前 50），街道级（>=15）
  // 才取全量——后者本来就只看一小片视野，全量也不大；热力图用代表点
  // 样本画密度，形态保真。thinned 状态留在 cache 里：切回标签页的
  // fetchLayers 校验会沿用同一口径，不会悄悄变回全量。
  const thin = (map?.getZoom?.() || 12) < VIEWPORT_DETAIL_ZOOM
  for (const k of pending) layerCache[k].thinned = thin
  // 仅在真正需要网络请求时显示非阻塞更新提示（全屏遮罩只留给地图初始化）
  updating.value = true
  try {
    await fetchLayers(pending, seq)
  } catch (e) {
    if (!pointsGate.isCurrent(seq)) return
    pageError.value = '点位加载失败：' + describeError(e)
  } finally {
    if (pointsGate.isCurrent(seq)) updating.value = false
  }
  scheduleWarmup()
}

// P-F5：街道级视野细节补取。基准层是抽稀代表点时，放大到 >=15 级后按
// 当前视野发一次 bounds 请求，把视野内全量点按 id 合并进缓存并重建索引；
// 已补过的视野不再重复请求（shouldFetchDetail 判），失败静默——
// 细节补不到时代表点仍在，地图不会变空白，用户真正需要全量时切图层
// / 切城市会走基准层重拉。无条件请求（不用 ETag）：视野每次都不同，
// 协商缓存命中不了；门闩只拦「同一次视野变化里重复触发的旧请求」。
async function fetchViewportDetail() {
  if (!map) return
  let bbox = null
  try {
    bbox = boundsToBbox(map.getBounds())
  } catch {
    return
  }
  const zoom = map.getZoom?.() || 12
  const kinds = ['bank', 'community'].filter((k) => layers[k] && layerCache[k].loaded)
  const targets = kinds.filter((k) => shouldFetchDetail({
    zoom, thinned: layerCache[k].thinned, bbox, detailBboxes: layerCache[k].detailBboxes,
  }))
  if (!targets.length) return
  const seq = detailGate.next()
  const [minLng, minLat, maxLng, maxLat] = bbox
  const updated = []
  await Promise.all(targets.map(async (kind) => {
    try {
      const data = await fetchMapPoints({
        city: city.value, layers: kind,
        min_lng: minLng, min_lat: minLat, max_lng: maxLng, max_lat: maxLat,
      })
      if (!detailGate.isCurrent(seq)) return
      const rows = data?.[kind === 'bank' ? 'banks' : 'communities'] || []
      const cache = layerCache[kind]
      cache.rows = mergeViewportRows(cache.rows, rows)
      cache.detailBboxes = [...cache.detailBboxes, bbox]
      layerTotals[kind] = cache.rows.length
      updated.push(kind)
    } catch {
      // 细节补取失败不弹错：代表点仍在，下一视野变化时会再试一次
    }
  }))
  if (!detailGate.isCurrent(seq) || !updated.length) return
  for (const kind of updated) buildIndex(kind)
  allBanks = layerCache.bank.rows
  allCommunities = layerCache.community.rows
  renderFromIndex()
  if (showHeatmap.value) updateHeatmap()
}

// 切换全局城市：清掉旧城市的点位缓存 / ETag / 聚类索引 / 高亮与框选，
// 底图飞到新城中心后重新拉点。不清缓存会导致切城市仍显示旧城点位（ETag 还会命中 304）。
function reloadForCity(meta) {
  for (const k of ['bank', 'community']) {
    layerCache[k] = { rows: [], etag: null, loaded: false, thinned: false, detailBboxes: [] }
    clusterIndexes[k] = null
    layerTotals[k] = 0
  }
  allBanks = []
  allCommunities = []
  clearMarkers()
  clearHeatmap()
  closePopup()
  // G2：同 loadPoints，reloadForCity 也要先断开 MouseTool 再清面板
  stopBoxSelect()
  closeBox()
  closeSiteAssess()
  closeNearby()
  highlightIds = null
  const center = Array.isArray(meta?.center) ? meta.center : null
  const zoom = meta?.zoom || 12
  if (map && center) {
    flyToCity(center, zoom)
  }
  loadPoints()
}

// 图层预热：首屏只请求「当前开启」的图层，另一层等浏览器空闲时再拉一次，
// 数据进缓存并建好索引，但不渲染。用户点开另一层时就是纯本地渲染，
// 感知上从「等一次网络往返」变成「瞬间出现」——弱网 / 演示现场尤其明显。
// 失败静默：预热是锦上添花，不能影响主流程，也不弹错。
let warmupTimer = null
let warmupIsIdle = false
function scheduleWarmup() {
  if (warmupTimer) return
  const run = () => {
    warmupTimer = null
    warmUpLayers()
  }
  const idle = window.requestIdleCallback
  warmupIsIdle = typeof idle === 'function'
  warmupTimer = warmupIsIdle ? idle(run, { timeout: 2000 }) : setTimeout(run, 400)
}

async function warmUpLayers() {
  const targets = ['bank', 'community'].filter((k) => !layers[k] && !layerCache[k].loaded)
  for (const kind of targets) {
    const cache = layerCache[kind]
    // P-F5：预热与首屏同口径，取抽稀代表点（街道级细节等用户真放大后再补）。
    cache.thinned = true
    try {
      const res = await fetchMapPointsConditional(
        { city: city.value, layers: kind, per_district: THINNED_PER_DISTRICT },
        cache.etag,
      )
      if (res.notModified) continue
      const rows = res.data?.[kind === 'bank' ? 'banks' : 'communities'] || []
      cache.rows = rows
      cache.etag = res.etag
      cache.loaded = true
      layerTotals[kind] = rows.length
      // 索引一起建好；renderFromIndex 只读 clusterIndexes，不会因预热而提前画点
      buildIndex(kind)
      allBanks = layerCache.bank.rows
      allCommunities = layerCache.community.rows
    } catch {
      // 预热失败不记录错误状态：用户真正开启该层时仍会走正常加载与报错路径
    }
  }
}

// 用指定图层的缓存数据构建该层独立的 supercluster 索引（增量重建）
function buildIndex(kind) {
  // 索引重建后旧 cluster_id 不再对应同一批点，清空质心缓存避免吸附到过期坐标。
  medoidResolver.clear()
  const opts = {
    radius: 60,        // 屏幕像素聚类半径：60px 内的点合并
    maxZoom: 19,       // 索引最高聚类到 19 级；更高层级在 renderFromIndex 里展开簇
    minPoints: 2,      // 2 个点以上才聚合
    // 用 rank 决定聚合质心偏向「重要」点（大银行 / 高价小区），放大拆分后代表点更有意义
    map: (props) => ({ rank: props.rank }),
    reduce: (acc, props) => { acc.rank = Math.max(acc.rank ?? 0, props.rank ?? 0) },
  }
  const pts = layerCache[kind].rows.map((p) => ({
    type: kind,
    id: p.id,
    lng: +p.lng,
    lat: +p.lat,
    raw: p,
    // 银行用网点层级做聚类「代表点」权重；小区按均价（数字越大越优先保留）
    rank: kind === 'bank' ? bankRank(p.name) : +(p.avg_price || 0),
  }))
  const idx = new Supercluster(opts)
  idx.load(pts.filter((p) => Number.isFinite(p.lng) && Number.isFinite(p.lat))
    .map((p) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [p.lng, p.lat] }, properties: p })))
  clusterIndexes[kind] = idx
}

// 本地聚类渲染：读当前视野 bbox + 缩放级别，从索引里毫秒级取出该显示的点/聚合簇，
// 只创建视野内的 Marker。这是拖动/缩放的唯一渲染路径，无网络请求。
// 视野读数暂时拿不全（缩放动画中、地图容器尺寸为 0 等）时，绝不能清空现有点位：
// 旧实现只要一次 getBounds() 返回空就 clearMarkers()，用户看到的就是「地图上的点
// 突然全没了」，而且不会自动回来。改为保留画面 + 稍后重试同一帧渲染。
function scheduleRenderRetry() {
  if (renderRetryTimer) return
  // 视野读数长时间拿不到（地图被隐藏、容器尺寸为 0）时最多重试 5 次就停，
  // 保留现有点位，避免一直空转定时器拖慢页面。
  if (renderRetryCount >= 5) return
  renderRetryCount++
  renderRetryTimer = setTimeout(() => {
    renderRetryTimer = null
    renderFromIndex()
  }, 220)
}

function renderFromIndex() {
  if (!map) return
  const mapZoom = map.getZoom() || 12
  const zoom = Math.floor(mapZoom)
  // 视野读数暂时不可读时保留现有点位并重试（判定逻辑与单测见 utils/mapBounds.js）
  let bbox
  try {
    bbox = boundsToBbox(map.getBounds())
  } catch {
    bbox = null
  }
  if (!bbox) { scheduleRenderRetry(); return }

  const icons = getPinIcons()
  const points = [] // 渲染点：{lng, lat, _type, _raw, isCluster, clusterCount}
  let bankShown = 0
  let communityShown = 0
  let anyThinned = false
  const failedKinds = [] // 索引查询失败的图层：保留旧 marker，不把该层算成「空」
  // 质心吸附每帧预算：新簇才计算且带缓存，跨拖动复用；超出预算退回几何质心，防止卡顿。
  let medoidBudget = DEFAULT_MAX_PER_FRAME

  for (const kind of ['bank', 'community']) {
    if (!layers[kind]) continue
    const idx = clusterIndexes[kind]
    if (!idx) continue
    let clusters
    try {
      clusters = idx.getClusters(bbox, zoom)
    } catch {
      clusters = null
    }
    if (!Array.isArray(clusters)) {
      // supercluster 偶发异常（zoom 越界 / bbox 异常）时，绝不能把这一层当成
      // 「没有点」——循环末尾会按 nextKeys 把该层旧 marker 全部销毁，看起来
      // 就是整层点位凭空消失。保留旧点位并安排一次重试。
      failedKinds.push(kind)
      scheduleRenderRetry()
      continue
    }
    // 按缩放级别执行分级抽稀（远景保留高权重代表点 + 空间网格均衡，近景 Z>=15 全量显示）
    const { items: visibleClusters, thinned } = selectRepresentativeClusters(clusters, {
      zoom,
      bbox,
      highlightIds,
      kind,
    })
    if (thinned) anyThinned = true
    for (const c of visibleClusters) {
      const [lng, lat] = c.geometry.coordinates
      const isCluster = c.properties.cluster === true
      const props = c.properties
      if (isCluster && mapZoom > 19) {
        // 超过 19 级仍返回簇时（同坐标点放大也不会拆分），用 getLeaves 展开成单点，
        // 确保最高层级里同坐标的点位不再永远是一个聚合簇。
        let leaves = []
        try {
          leaves = idx.getLeaves(props.cluster_id, props.point_count, 0) || []
        } catch {
          leaves = []
        }
        for (const leaf of leaves) {
          const [lLng, lLat] = leaf.geometry.coordinates
          const lp = leaf.properties
          points.push({ lng: lLng, lat: lLat, _type: kind, _raw: lp.raw, isCluster: false })
          if (kind === 'bank') bankShown++
          else communityShown++
        }
        continue
      }
      if (isCluster) {
        const raw = { id: props.cluster_id, name: '', _cluster: true }
        // 质心吸附：把几何平均质心挪到簇内权重最高的真实点位（不落水面/立交桥）。
        // getLeaves 惰性调用且按 cluster_id 缓存，跨拖动零额外开销；单簇最多抽样 80 个叶节点锁死常数耗时。
        const cid = props.cluster_id
        const resolved = medoidResolver.resolve(
          kind, cid, [lng, lat],
          () => idx.getLeaves(cid, Math.min(props.point_count || 1, 80), 0) || [],
          medoidBudget,
        )
        medoidBudget = resolved.budgetLeft
        const [mLng, mLat] = resolved.point
        const clusterTotal = props.point_count ?? 1
        points.push({
          lng: mLng, lat: mLat, _type: kind, _raw: raw,
          isCluster: true,
          clusterId: cid,
          // 数字用于「还有几个」计算；缩写串（如 1.2k）只用于 tooltip 展示
          clusterCount: clusterTotal,
          clusterCountText: props.point_count_abbreviated ?? clusterTotal,
          clusterLngLat: [mLng, mLat],
          medoidSnapped: resolved.computed,
        })
        if (kind === 'bank') bankShown += clusterTotal
        else communityShown += clusterTotal
      } else {
        const p = props
        points.push({ lng, lat, _type: kind, _raw: p.raw, isCluster: false })
        if (kind === 'bank') bankShown++
        else communityShown++
      }
    }
  }

  // 查询失败的图层沿用上一次的计数，避免顶部显示 0 而画面上还有点
  if (!failedKinds.includes('bank')) counts.bank = bankShown
  if (!failedKinds.includes('community')) counts.community = communityShown

  // Marker 池：同一 key 的实例跨视野复用，只销毁本次不再出现的点。
  // 拖动/缩放时点位集合高度重叠，旧实现每次都 clearMarkers + 全部 new，
  // 是缩放时掉帧的主要来源；复用后单帧只需少量增删。
  // 复用时也不再无差别 setOptions：icon/title/zIndex 在创建时定死，
  // 只有 isCluster 形态翻转（簇拆成单点 / 单点并回簇）才更新这几项，
  // 消除「几百个可见点每次拖动都白写一遍属性」的开销。
  const nextKeys = new Set()
  const nextMarkers = []
  // 索引查询失败的图层：把该层现有点位原样留在画面上，等重试成功再替换
  if (failedKinds.length) {
    for (const [key, marker] of markerPool) {
      if (failedKinds.some((k) => key.startsWith(`${k}:`))) {
        nextKeys.add(key)
        nextMarkers.push(marker)
      }
    }
  }
  for (const p of points) {
    const key = markerKey(p)
    nextKeys.add(key)
    let marker = markerPool.get(key)
    if (!marker) {
      marker = new window.AMap.Marker({
        position: [p.lng, p.lat],
        icon: icons[p._type],
        anchor: 'bottom-center',
        title: p.isCluster ? `该区域有 ${p.clusterCountText} 个点位，点击查看` : (p._raw?.name || ''),
        zIndex: p.isCluster ? 90 : 100,
        opacity: p.isCluster ? 0.6 : 1,
        extData: p,
      })
      marker.setMap(map)
      marker._clusterState = p.isCluster
      marker._lastOpacity = p.isCluster ? 0.6 : 1 // 与 applyHighlight 的差量写配套
      // 点击回调只绑一次，并从 extData 读「当前」渲染数据，避免闭包持有旧对象
      marker.on('click', () => {
        const cur = marker.getExtData && marker.getExtData()
        if (!cur) return
        // 处于「选点测算」模式时，点中图钉/聚合簇也视为在该坐标选点，避免密集区域点不中地图空白处
        if (pickingSite.value && Number.isFinite(cur.lng) && Number.isFinite(cur.lat)) {
          assessPoint(cur.lng, cur.lat)
          return
        }
        // 点聚合簇弹「这个区域有哪些点」的信息卡，不再默认放大地图；
        // 放大改为信息卡里的可选操作，避免「点图标只是把地图变大」的困惑。
        if (cur.isCluster) {
          openClusterPopup(cur)
          return
        }
        openPopup(cur._type, cur._raw)
        // 反向联动：若该点位正好在周边结果里，滚到对应行并高亮（折叠时先展开）
        linkListToPoint(cur._type, cur._raw)
      })
      // 图钉自身的悬停也给一点强调反馈：与列表悬停共用同一套强调态图标，
      // 用户在地图与列表之间来回移动时视觉语言保持一致。
      marker.on('mouseover', () => setMarkerEmphasis(marker, true))
      marker.on('mouseout', () => setMarkerEmphasis(marker, false))
      markerPool.set(key, marker)
    } else if (marker._clusterState !== p.isCluster) {
      // 簇 ↔ 单点形态翻转时才需要更新气泡文案、层级与基础透明度；
      // icon 一并写回基础图钉：如果翻转前正处于强调态，避免琥珀描边留在簇上
      marker.setOptions({
        icon: icons[p._type],
        title: p.isCluster ? `该区域有 ${p.clusterCountText} 个点位，点击查看` : (p._raw?.name || ''),
        zIndex: p.isCluster ? 90 : 100,
        opacity: p.isCluster ? 0.6 : 1,
      })
      marker._clusterState = p.isCluster
      marker._lastOpacity = p.isCluster ? 0.6 : 1
    }
    // 复用实例时同步最新数据（框选高亮、聚合拆分后都依赖 extData 是当前点）
    if (typeof marker.setExtData === 'function') marker.setExtData(p)
    else marker.setOptions({ extData: p })
    nextMarkers.push(marker)
  }
  for (const [key, marker] of markerPool) {
    if (!nextKeys.has(key)) {
      try { marker.setMap(null) } catch { /* 忽略已销毁 */ }
      markerPool.delete(key)
    }
  }
  markers = nextMarkers

  if (!failedKinds.length) renderRetryCount = 0
  lodThinned.value = anyThinned
  applyHighlight()
}

function clearMarkers() {
  for (const m of markerPool.values()) {
    try { m.setMap(null) } catch { /* 忽略已销毁 */ }
  }
  markerPool.clear()
  markers = []
  counts.bank = 0
  counts.community = 0
  lodThinned.value = false
}

// 强调 / 取消强调单个图钉。聚合簇没有具体点位语义，直接跳过；
// setIcon / setzIndex 任一不被当前高德版本支持时静默退化——列表高亮与卡片仍然生效。
function setMarkerEmphasis(marker, on) {
  if (!marker) return
  const p = marker.getExtData?.() || null
  if (!p || p.isCluster) return
  try {
    marker.setIcon((on ? getActivePinIcons() : getPinIcons())[p._type])
    if (typeof marker.setzIndex === 'function') marker.setzIndex(on ? 300 : 100)
  } catch {
    // 忽略旧版本不支持的方法
  }
}

// 列表行悬停 / 聚焦：在已渲染的图钉里找同类型同 id 的点放大强调。
// 点位被聚类进簇、或图层未开时找不到图钉——此时不报错也不移动地图，
// 仅靠列表行自身的高亮反馈（退化路径已在测试与报告里说明）。
function emphasizeNearbyItem(item) {
  if (!item || !nearby.visible) return
  const kind = nearbyItemType()
  const target = String(item.id)
  const marker = markers.find((m) => {
    const p = m.getExtData?.() || null
    return p && !p.isCluster && p._type === kind && String(p._raw?.id) === target
  })
  if (!marker) return
  clearNearbyEmphasis()
  emphasizedMarker = marker
  setMarkerEmphasis(marker, true)
}

function clearNearbyEmphasis() {
  if (!emphasizedMarker) return
  setMarkerEmphasis(emphasizedMarker, false)
  emphasizedMarker = null
}

// 点击图钉 → 周边列表滚到对应行并高亮；列表被折叠时先展开。
// 列表未打开时不做任何事：没有「周边结果」上下文，凭空重建一份列表反而误导。
function linkListToPoint(kind, raw) {
  if (!nearby.visible || !raw) return
  const { index, key } = resolveListLink(nearbyItemType(), kind, nearby.items, raw.id)
  if (index < 0) return
  nearby.collapsed = false
  nearby.activeKey = key
  scrollNearbyRowIntoView(key)
}

// 滚动位置计算交给纯函数（tests/mapLink.test.js 覆盖首末行边界），
// 这里只负责把 DOM 矩形换算成滚动内容坐标。
async function scrollNearbyRowIntoView(key) {
  await nextTick()
  const list = nearbyListEl.value
  if (!list) return
  const row = Array.from(list.querySelectorAll('[data-link-key]'))
    .find((el) => el.dataset.linkKey === key)
  if (!row) return
  const listRect = list.getBoundingClientRect()
  const rowRect = row.getBoundingClientRect()
  const target = computeRowScroll({
    rowTop: rowRect.top - listRect.top + list.scrollTop,
    rowHeight: rowRect.height,
    viewHeight: list.clientHeight,
    scrollTop: list.scrollTop,
    maxScroll: list.scrollHeight - list.clientHeight,
  })
  if (target == null) return
  // 尊重系统「减弱动态效果」：减少动画时直接跳转，不做平滑滚动
  const reduce = typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  if (typeof list.scrollTo === 'function') {
    list.scrollTo({ top: target, behavior: reduce ? 'auto' : 'smooth' })
  } else {
    list.scrollTop = target
  }
}

function toggleNearbyCollapse() {
  nearby.collapsed = !nearby.collapsed
}

// 依据 highlightIds 淡化未命中的点（框选高亮）；null 表示恢复全部。
// 差量写：与 _lastOpacity 相同就跳过 setOptions，框选状态下拖动地图
// 每帧重渲染时不再对几百个 marker 重复写透明度。
function applyHighlight() {
  for (const m of markers) {
    const p = m.getExtData && m.getExtData() ? m.getExtData() : null
    if (!p) continue
    // 聚合簇不是具体点，框选时统一淡化；恢复时回到其 0.6 半透明态
    const baseOpacity = p.isCluster ? 0.6 : 1
    const dim = highlightIds && !highlightIds.has(`${p._type}:${p._raw?.id}`)
    const opacity = dim ? 0.22 : baseOpacity
    if (m._lastOpacity === opacity) continue
    m._lastOpacity = opacity
    try {
      m.setOptions({ opacity })
    } catch {
      // 忽略不支持透明度的版本
    }
  }
}

// 真正切换对应图层状态，再重新拉点
function toggleLayer(key) {
  if (key !== 'bank' && key !== 'community') return
  layers[key] = !layers[key]
  closePopup()
  // F2：对称处理——只有关掉「热力当前用的那个图层」时才同步关热力。
  // 旧实现只处理 community：银行密度模式下关银行层热力残留，
  // 关小区层又会在银行模式下误关热力。
  if (!layers[key] && showHeatmap.value) {
    const needLayer = heatmapMode.value === 'bank' ? 'bank' : 'community'
    if (key === needLayer) {
      showHeatmap.value = false
      clearHeatmap()
    }
  }
  loadPoints()
}

function resetView() {
  if (map) {
    const center = Array.isArray(currentCityMeta.value?.center) ? currentCityMeta.value.center : CENTER
    map.setZoomAndCenter(currentCityMeta.value?.zoom || 12, center)
  }
}

function flyToCity(center, zoom = 12) {
  if (map && Array.isArray(center) && center.length === 2) {
    map.setZoomAndCenter(Number(zoom) || 12, center)
  }
}

// 根据弹窗绑定的经纬度，把弹窗摆到地图容器内对应像素位置；
// 地图拖动/缩放后重新调用即可让弹窗始终跟随图钉。
// F3：按卡片实测尺寸钳制（popupEl 量 offsetWidth/offsetHeight，
// 未挂载时用 clampPopupPosition 的 344×400 兜底），不再按固定 300×150 算。
function positionPopup() {
  if (!popup.visible || !popup.data) return
  // 从周边列表点开的卡片贴着面板摆，不随图钉坐标漂移（图层没开时也能稳定显示）
  if (popup.anchor === 'panel') {
    positionPanelPopup()
    return
  }
  const lng = Number(popup.data.lng)
  const lat = Number(popup.data.lat)
  const w = mapEl.value?.clientWidth || 0
  const h = mapEl.value?.clientHeight || 0
  if (!map || !Number.isFinite(lng) || !Number.isFinite(lat) || !w || !h) return

  const cardEl = popupEl.value
  const card = {
    width: cardEl?.offsetWidth || undefined,
    height: cardEl?.offsetHeight || undefined,
  }
  let pos = clampPopupPosition(
    { x: (w - 344) / 2, y: (h - 400) / 2 },
    { width: w, height: h },
    card,
  )
  try {
    if (typeof map.lngLatToContainer === 'function') {
      // 高德 2.0 需传 AMap.LngLat 对象；返回容器像素坐标
      const p = map.lngLatToContainer(new window.AMap.LngLat(lng, lat))
      if (p && Number.isFinite(p.x) && Number.isFinite(p.y)
          && p.x >= -w && p.x <= w * 2 && p.y >= -h && p.y <= h * 2) {
        pos = clampPopupPosition({ x: p.x, y: p.y }, { width: w, height: h }, card)
      }
    }
  } catch {
    // 转换失败保留居中兜底位置
  }
  popup.style = { left: `${pos.left}px`, top: `${pos.top}px` }
}

// 列表点开的卡片：优先贴在面板右侧，与列表顶端对齐；窄屏改放面板下方
function positionPanelPopup() {
  const container = mapEl.value
  const panel = nearbyEl.value
  if (!container) return
  const cr = container.getBoundingClientRect()
  const pr = panel?.getBoundingClientRect()
    || { left: cr.left + 16, top: cr.top + 180, right: cr.left + 276, bottom: cr.top + 500 }
  // F3：同样按实测卡片尺寸算摆位，避免高卡片在面板旁溢出底边
  const cardEl = popupEl.value
  const pos = panelPopupPosition(cr, pr, cardEl?.offsetWidth || 300, cardEl?.offsetHeight || 260)
  popup.style = { left: `${pos.left}px`, top: `${pos.top}px` }
}

// 打开弹窗：绑定数据 + 初次定位。同一时刻只有一张卡，新的直接覆盖旧的。
function openPopup(type, data, anchor = 'point') {
  popup.type = type
  popup.data = data
  popup.anchor = anchor
  popup.visible = true
  popupOpenedAt = Date.now()
  if (anchor !== 'panel') {
    nearby.activeKey = ''
    clearSelectedPoint()
  }
  positionPopup()
  // F3：v-if 的卡片此时尚未挂载，offsetWidth/Height 量不到；
  // 下一帧 DOM 就绪后再按实测尺寸重摆一次。
  nextTick(() => positionPopup())
}

// 从周边列表点一条：数据优先取已载入图层的完整点位，卡片与面板并排
function selectNearbyItem(item) {
  const kind = nearbyItemType()
  const full = layerCache[kind].loaded
    ? layerCache[kind].rows.find((r) => r.id === item.id)
    : null
  const data = buildNearbyCardData(item, full, nearby.data?.name || '')
  nearby.activeKey = nearbyItemKey(kind, item)
  openPopup(kind, data, 'panel')
  focusSelectedPoint(data, kind)
}

// 列表点开时在地图上补一枚临时图钉：图层关闭 / 点位被聚合时也能看到它在哪；
// 点位不在当前视野则平移过去（不改缩放级别）。关闭卡片时一并清掉。
function focusSelectedPoint(data, kind) {
  clearSelectedPoint()
  const lng = Number(data?.lng)
  const lat = Number(data?.lat)
  if (!map || !window.AMap || !Number.isFinite(lng) || !Number.isFinite(lat)) return
  try {
    selectedMarker = new window.AMap.Marker({
      position: [lng, lat],
      icon: getPinIcons()[kind],
      anchor: 'bottom-center',
      zIndex: 260,
      title: data.name || '',
    })
    selectedMarker.setMap(map)
    const bounds = map.getBounds?.()
    if (bounds && typeof bounds.contains === 'function'
        && !bounds.contains(new window.AMap.LngLat(lng, lat))) {
      map.panTo([lng, lat])
    }
  } catch {
    clearSelectedPoint()
  }
}

function clearSelectedPoint() {
  if (!selectedMarker) return
  try { selectedMarker.setMap(null) } catch { /* 地图可能已销毁 */ }
  selectedMarker = null
}

// ============ 小区弹窗价格 hero ============
// 经验波动带在全市价格标尺（2万~20万）上的位置与宽度：让「便宜/贵」
// 一眼可读，而不是只给一个孤零零的数字。
const PRICE_SCALE_MIN = 20000
const PRICE_SCALE_MAX = 200000
const bandStyle = computed(() => {
  const lo = popup.data?.price_low
  const hi = popup.data?.price_high
  if (!lo || !hi || lo >= hi) return { left: '0%', width: '0%' }
  const span = PRICE_SCALE_MAX - PRICE_SCALE_MIN
  const left = Math.max(0, Math.min(96, ((lo - PRICE_SCALE_MIN) / span) * 100))
  const width = Math.max(4, Math.min(100 - left, ((hi - lo) / span) * 100))
  return { left: `${left}%`, width: `${width}%` }
})
const bandTitle = '均价的经验波动带（来自板块级公开统计基准 + 特征加权），非统计置信区间；'
  + '可通过「纠错 / 补充」提交真实价格'
const confDots = computed(() => {
  const c = popup.data?.confidence
  if (c == null) return 0
  return Math.max(1, Math.min(5, Math.round(c * 5)))
})

const CLUSTER_PAGE_SIZE = 8

// 聚合簇信息卡：每页列出 8 个簇内点位，点名称直达详情；翻页用弹窗里保存的
// clusterId/clusterType 重新取 leaves，放大降级为信息卡里的可选按钮。
function openClusterPopup(p, offset = 0) {
  const idx = clusterIndexes[p._type]
  const clusterId = p.clusterId
  const clusterType = p._type
  const total = Number(p.clusterCount) || 0
  const pageSize = CLUSTER_PAGE_SIZE
  let leaves = []
  try {
    leaves = idx?.getLeaves(clusterId, pageSize, offset) || []
  } catch {
    leaves = []
  }
  const items = leaves
    .map((l) => ({ type: l.properties?.type || clusterType, raw: l.properties?.raw }))
    .filter((x) => x.raw && x.raw.name)
  const hasPrev = offset > 0
  const hasNext = offset + pageSize < total
  openPopup('cluster', {
    lng: p.lng, lat: p.lat,
    title: `${clusterType === 'bank' ? '银行' : '小区'} · ${p.clusterCountText} 个点位`,
    items,
    more: Math.max(0, total - offset - items.length),
    clusterId,
    clusterType,
    total,
    offset,
    pageSize,
    hasPrev,
    hasNext,
    countText: p.clusterCountText,
  })
}

// 上一页 / 下一页：用弹窗数据里保存的簇信息重建簇描述，再取对应页的 leaves
function openClusterPopupPage(data, direction) {
  const offset = Math.max(0, data.offset + direction * data.pageSize)
  openClusterPopup({
    lng: data.lng,
    lat: data.lat,
    _type: data.clusterType,
    clusterId: data.clusterId,
    clusterCount: data.total,
    clusterCountText: data.countText ?? data.total,
  }, offset)
}

// 信息卡里的「放大查看该区域」：用簇的展开级别算目标 zoom，clamp 到 20；
// 取不到 / 异常时至少放大 1 级，保证点击一定有效果。
function zoomIntoCluster(data) {
  if (!map) return
  const idx = clusterIndexes[data.clusterType]
  const current = map.getZoom() || 12
  let target = current + 1
  try {
    if (idx && data.clusterId != null) {
      const z = idx.getClusterExpansionZoom(data.clusterId)
      if (Number.isFinite(z)) target = Math.max(z, current + 1)
    }
  } catch {
    target = current + 1
  }
  const nz = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, target))
  map.setZoomAndCenter(nz, [data.lng, data.lat])
  closePopup()
}

async function showNearby(type, data) {
  stopBoxSelect()
  closeBox()
  closeSiteAssess()
  const seq = nearbyGate.next()
  nearby.type = type
  nearby.data = data
  nearby.visible = true
  nearby.title = type === 'bank' ? `${data.name} 服务范围内的小区` : `${data.name} 周边的银行`
  nearby.items = []
  nearby.error = ''
  nearby.activeKey = '' // 新列表与旧卡片不再对应，清掉旧高亮
  nearby.collapsed = false // 新结果默认展开，避免用户以为查询失败
  nearby.loading = true
  try {
    const res = type === 'bank'
      ? await fetchNearbyCommunities(data.id)
      : await fetchNearbyBanks(data.id)
    if (!nearbyGate.isCurrent(seq)) return
    nearby.items = type === 'bank' ? (res.communities || []) : (res.banks || [])
  } catch (e) {
    if (!nearbyGate.isCurrent(seq)) return
    // 不再静默清空，给出可读错误 + 重试入口
    nearby.error = '周边数据加载失败：' + describeError(e)
  } finally {
    if (nearbyGate.isCurrent(seq)) nearby.loading = false
  }
}

// 关闭周边面板：隐藏并 invalidate，避免关闭后旧响应回填；
// 若信息卡是从这个列表点开的，一起收起（列表都没了，卡片不该孤零零留着）
function closeNearby() {
  nearbyGate.invalidate()
  nearby.visible = false
  nearby.activeKey = ''
  nearby.collapsed = false
  clearNearbyEmphasis() // 面板都关了，图钉不该留着强调态
  if (popup.anchor === 'panel') closePopup()
}

function retryNearby() {
  // 用已保存的查询参数重发，showNearby 内部会取新的序号
  if (nearby.type && nearby.data) showNearby(nearby.type, nearby.data)
}

function retry() {
  if (map) loadPoints()
  else initMap()
}

  return {
    CENTER,
    CLUSTER_PAGE_SIZE,
    PRICE_SCALE_MAX,
    PRICE_SCALE_MIN,
    ZOOM_MAX,
    ZOOM_MIN,
    allBanks,
    allCommunities,
    applyHighlight,
    applySliderDrag,
    ask,
    askAiAnswerText,
    askChipList,
    askHint,
    askLatency,
    askNoteText,
    askSourceLabel,
    askStatusText,
    bandStyle,
    bandTitle,
    bankRank,
    box,
    boxGate,
    boxing,
    buildIndex,
    canvasSupported,
    city,
    clearHeatmap,
    clearMarkers,
    clearSelectedPoint,
    closeBox,
    closeNearby,
    closePopup,
    closeSiteAssess,
    pickingSite,
    assessPoint,
    setSiteRadius,
    siteAssess,
    toggleSitePick,
    clusterIndexes,
    confDots,
    counts,
    doAsk,
    doSearch,
    dropView,
    fetchLayers,
    focusSelectedPoint,
    geoPermissionState,
    getPinIcons,
    highlightBoxed,
    highlightIds,
    initMap,
    layerCache,
    layerTotals,
    layers,
    loadPoints,
    loadTimer,
    loading,
    lodThinned,
    reloadForCity,
    locate,
    locateByIp,
    locateErrorText,
    locating,
    map,
    mapEl,
    mapHint,
    markerKey,
    markerPool,
    markers,
    myPos,
    nearby,
    nearbyEl,
    nearbyListEl,
    nearbyGate,
    nearbyItemKey,
    nearbyItemType,
    clearNearbyEmphasis,
    emphasizeNearbyItem,
    toggleNearbyCollapse,
    onDocClick,
    onKeyDown,
    onSliderDown,
    onSliderMove,
    onSliderUp,
    openClusterPopup,
    openClusterPopupPage,
    openPopup,
    pageError,
    pctToZoom,
    pickFinish,
    pickPopupTimer,
    pickResult,
    pinIcon,
    pointsGate,
    popup,
    popupEl,
    popupOpenedAt,
    popupRaf,
    positionPanelPopup,
    positionPopup,
    queryBox,
    refreshOnFocus,
    renderFromIndex,
    renderRetryCount,
    renderRetryTimer,
    resetHighlight,
    resetView,
    flyToCity,
    retry,
    retryNearby,
    scheduleRenderRetry,
    search,
    searchDropHint,
    searchEl,
    searchGate,
    searchTimer,
    selectNearbyItem,
    selectedMarker,
    showHeatmap,
    heatmapMode,
    setHeatmapMode,
    showMyLocation,
    showNearby,
    sliderEl,
    stopBoxSelect,
    syncView,
    syncZoomSlider,
    toggleAsk,
    toggleAskEngine,
    toggleBoxSelect,
    toggleHeatmap,
    toggleLayer,
    basemapStyle,
    setBasemapStyle,
    updateHeatmap,
    updating,
    view,
    zoomBy,
    zoomIntoCluster,
    zoomPct,
    zoomToPct,
  }
}
