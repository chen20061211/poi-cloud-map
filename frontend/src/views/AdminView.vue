<template>
  <!-- 注意：.admin-view 自己就是滚动容器（overflow-y: auto；App 的 .drawer-body 只负责定高），
       所以粘性分区导航必须放在它内部，滚动监听的 root 也得用这个元素，不能用 window。 -->
  <div ref="scrollRoot" class="admin-view">
    <!-- 友好只读提示条：未填令牌时温和引导，不让普通访客看到满屏报错 -->
    <div v-if="showReadonlyBanner" class="readonly-banner" role="note">
      <span>当前为<strong>只读预览模式</strong>，可浏览审核队列与历史记录；如需执行审核、采集或恢复操作，请先输入管理口令。</span>
      <button type="button" class="btn btn-ghost readonly-btn" @click="activeGroup = 'system'">设置管理口令 →</button>
    </div>

    <!-- 四分组工作台导航（默认聚焦单组，也可切「全部展开」保留 8 区滚动视图） -->
    <nav class="admin-toc" role="tablist" aria-label="管理工作台分组导航">
      <button
        v-for="g in WORKSPACE_GROUPS"
        :key="g.key"
        type="button"
        class="toc-chip"
        role="tab"
        :class="{ on: activeGroup === g.key }"
        :aria-selected="activeGroup === g.key"
        :title="g.desc"
        @click="activeGroup = g.key"
      >
        {{ g.label }}<span v-if="g.key === 'review' && pendingCount > 0" class="toc-badge">{{ pendingCount }}</span>
      </button>
      <span class="toc-sep" aria-hidden="true"></span>
      <button
        type="button"
        class="toc-chip toc-all"
        :class="{ on: activeGroup === 'all' }"
        title="一次性展开全部 8 个面板"
        @click="activeGroup = 'all'"
      >
        全部展开
      </button>
    </nav>

    <!-- 仅在「全部展开」模式显示 8 区锚点目录，保持原滚动导航能力 -->
    <nav v-if="activeGroup === 'all'" class="admin-sub-toc" aria-label="运营页分区导航">
      <button
        v-for="s in sections"
        :key="s.key"
        type="button"
        class="sub-chip"
        :class="{ on: activeSection === s.key }"
        :aria-current="activeSection === s.key ? 'true' : undefined"
        :title="`跳到「${s.title}」`"
        @click="scrollToSection(s.key)"
      >
        {{ s.label }}
      </button>
    </nav>

    <!-- 管理令牌：仅本次会话（sessionStorage），公网启用 ADMIN_TOKEN 后填写 -->
    <div v-show="showSection('token')" class="panel" data-section="token">
      <h4>管理令牌（仅本次会话）</h4>
      <div class="token-controls">
        <input
          v-model="adminTokenInput"
          type="password"
          class="inp"
          autocomplete="off"
          placeholder="输入 ADMIN_TOKEN"
          aria-label="管理令牌"
          @keyup.enter="saveAdminToken"
        />
        <button class="btn btn-primary" :disabled="!adminTokenInput.trim()" title="保存到本次会话" @click="saveAdminToken">保存</button>
      </div>
      <p class="hint">
        公网部署启用 ADMIN_TOKEN 后，在此填写令牌，抓取 / 审核等写操作才会附带 X-Admin-Token 请求头。
        <strong>这不是唯一入口</strong>：授权失败时页面底部会自动弹出引导条，也可以直接在那里填写并保存，
        保存后本页会自动重新加载管理数据，不用手动刷新。
      </p>
      <p class="hint">令牌只保存在<strong>当前标签页</strong>（sessionStorage），不写入 localStorage，关闭标签页即失效。</p>
      <p v-if="!adminTokenInput.trim()" class="hint note">
        未填写令牌时，采集 / 编辑 / 导入等写操作会被后端拒绝（这是 fail-closed 的安全默认值，不是系统故障）。
      </p>
      <p v-if="tokenSaved" class="hint ok">已保存，当前会话生效。</p>
    </div>

    <!-- 数据采集控制台：来源可配置 / 手动与自动触发 / 过程与内容可见 -->
    <div v-show="showSection('crawl')" class="panel" data-section="crawl">
      <div class="crawl-panel-head">
        <h4>数据采集控制台</h4>
        <span v-if="availableCrawlerSources > 0" class="multi-src-pill" title="已接入并可用的合法合规数据采集链路数量">
          多源合规 · {{ availableCrawlerSources }} 个可用采集源
        </span>
      </div>

      <!-- 多源合规采集概览条：实时聚合各数据源入库量，点击卡片可快速切换数据源 -->
      <div v-if="sourceStats.length" class="source-overview" role="list" aria-label="多源采集覆盖概览">
        <button
          v-for="st in sourceStats"
          :key="st.key"
          type="button"
          class="src-stat-card"
          :class="{
            active: selectedSource === st.key,
            muted: !st.available,
            clickable: st.available && st.key !== 'price_web' && st.key !== 'manual',
          }"
          :title="st.available ? `${st.label}：已入库 ${st.total_records} 条${st.last_crawl_at ? '，最近采集 ' + fmtTime(st.last_crawl_at) : ''}` : `${st.label}：尚未配置密钥或已禁用`"
          @click="pickSourceFromCard(st)"
        >
          <div class="ssc-top">
            <span class="ssc-dot" :class="{ on: st.available }" aria-hidden="true"></span>
            <span class="ssc-name">{{ st.label }}</span>
          </div>
          <div class="ssc-nums">
            <strong class="mono">{{ st.total_records }}</strong>
            <span class="ssc-unit">{{ st.key === 'price_web' ? '条凭证' : '条 POI' }}</span>
          </div>
          <div class="ssc-foot">
            <span>{{ st.available ? (st.task_count > 0 ? `${st.task_count} 次任务` : '已就绪') : '待配置' }}</span>
          </div>
        </button>
      </div>

      <div class="crawl-controls">
        <select v-model="selectedSource" class="inp sel" aria-label="数据源" @change="onSourceChange">
          <option v-for="s in sources" :key="s.key" :value="s.key" :disabled="!s.available">
            {{ s.label }}{{ s.available ? '' : '（不可用）' }}{{ s.default ? ' · 默认' : '' }}
          </option>
        </select>
        <select v-model="crawlCategory" class="inp sel" aria-label="抓取类别">
          <option value="bank">银行网点</option>
          <option value="community">住宅小区</option>
        </select>
        <button
          class="btn btn-primary"
          :disabled="crawling || polling || !activeSource || !activeSource.available"
          :title="crawling || polling ? '任务进行中，请稍候' : '按下方配置手动触发一次抓取'"
          @click="doCrawl"
        >
          {{ crawling ? '启动中…' : polling ? '抓取中…' : '手动触发抓取' }}
        </button>
        <button class="btn btn-ghost" :disabled="scheduleLoading" title="切换定时自动抓取（60 秒内生效，重启不丢失）" @click="toggleSchedule">
          {{ scheduleLoading ? '切换中…' : scheduleEnabled ? '关闭自动抓取' : '开启自动抓取' }}
        </button>
      </div>
      <p class="hint">
        触发方式：<strong>{{ scheduleEnabled ? '自动抓取已开启' : '自动抓取已关闭' }}</strong>
        · 每 {{ scheduleIntervalHours }} 小时按数据新鲜度与查询热点定向增量重抓（周期可在下方「全局采集配置」里改，改完下一轮即生效）；也可随时手动触发。{{ scheduleNote }}
      </p>

      <div v-if="activeSource" class="source-card">
        <div class="source-head">
          <span class="source-kind">{{ kindText(activeSource.kind) }}</span>
          <span class="source-name">{{ activeSource.label }}</span>
          <span v-if="activeSource.requires_key" class="source-tag">需配置 Key</span>
          <span v-if="!activeSource.available" class="source-tag warn">当前不可用</span>
        </div>
        <p class="source-desc">{{ activeSource.description }}</p>
        <details class="source-compliance">
          <summary>合规护栏（{{ activeSource.compliance.length }} 条，点击展开）</summary>
          <ul><li v-for="(c, i) in activeSource.compliance" :key="i">{{ c }}</li></ul>
        </details>
      </div>

      <details class="adv-crawl">
        <summary>高级采集参数与全局配置（城市 / 区县 / 页数 / 间隔 / 目标 URL / 定时周期）</summary>
        <div class="crawl-config">
          <label class="cfg-item"><span>城市</span><input v-model="crawlCity" class="inp" placeholder="默认 深圳" aria-label="城市" /></label>
          <label class="cfg-item"><span>区县</span><input v-model="crawlDistrict" class="inp" placeholder="留空 = 全市" aria-label="区县" /></label>
          <label class="cfg-item"><span>关键词</span><input v-model="crawlKeyword" class="inp" placeholder="留空 = 按类别全量" aria-label="关键词" /></label>
          <label class="cfg-item"><span>最大页数</span><input v-model.number="maxPages" type="number" min="1" max="100" class="inp" aria-label="最大页数" /></label>
          <label class="cfg-item"><span>页间间隔 (ms)</span><input v-model.number="intervalMs" type="number" min="500" max="60000" step="500" class="inp" aria-label="页间间隔" /></label>
          <!-- P2 合同项：deep（深度全覆盖）此前只有后端参数，运营页从不发送。
               仅银行 · 未指定区县 · 高德/种子源时生效：深圳按区县逐一检索，
               低密度区补得进来，耗时约 9 倍；小区一直按区县拆分，无需勾选。 -->
          <label class="cfg-item cfg-check"><span>深度全覆盖</span><input v-model="deepCrawl" type="checkbox" :disabled="!deepApplicable" aria-label="深度全覆盖" /><small>仅银行 · 未指定区县 · 高德/种子源时生效（深圳按区县逐一检索，耗时约 9 倍）</small></label>
          <label class="cfg-item cfg-wide"><span>目标页面 URL（分号分隔；留空使用内置离线演示镜像）</span><input v-model="crawlTargets" class="inp" placeholder="留空 = 随仓库分发的离线镜像，无需外网" aria-label="目标页面" /></label>
        </div>
        <p class="hint">合规旋钮只能调得更保守：实际间隔取 robots.txt 的 Crawl-delay 与服务端下限的较大者，页数与体积均有上限，禁止暴力抓取。</p>

        <!-- 全局采集配置子组件（落库 · 热更新） -->
        <AdminGlobalConfigPanel ref="globalCfgRef" @saved="loadSchedule" />
      </details>

      <p v-if="activeTask" class="hint drawer-entry">
        最近查看：任务 #{{ activeTask.id }}（{{ statusText(activeTask.status) }}）
        <button type="button" class="link-btn" @click="openTaskDrawer(activeTask.id, $event)">重新打开详情抽屉</button>
      </p>
      <div v-if="crawlProgress" class="progress-bar" role="status" aria-live="polite">
        <span class="spinner"></span> {{ crawlProgress }}
      </div>

      <div v-if="tasks.length" class="task-list" role="list" aria-label="抓取任务历史">
        <div
          v-for="t in tasks"
          :key="t.id"
          class="task-row clickable"
          role="listitem"
          tabindex="0"
          :aria-label="`任务 #${t.id}，${statusText(t.status)}，点击查看进度、抓取内容与合规日志`"
          title="点击查看该任务的进度、抓取内容与合规日志"
          @click="openTaskDrawer(t.id, $event)"
          @keydown.enter.prevent="openTaskDrawer(t.id, $event)"
          @keydown.space.prevent="openTaskDrawer(t.id, $event)"
        >
          <span class="t-cat">{{ t.category === 'bank' ? '银行' : '小区' }}</span>
          <span class="t-status" :class="t.status">{{ statusText(t.status) }}</span>
          <span class="t-source" :class="t.source">{{ t.source_label || t.source }}</span>
          <span v-if="t.status === 'running'" class="t-mini-track"><i :style="{ width: (t.progress || 0) + '%' }"></i></span>
          <span class="t-count">新增 {{ t.new_count }} / 共 {{ t.total_count }}</span>
          <span class="t-time">{{ fmtTime(t.created_at) }}</span>
          <span v-if="t.status === 'failed' && t.error" class="t-error" :title="t.error">{{ t.error }}</span>
          <button
            v-if="t.status === 'failed'"
            class="btn btn-ghost t-retry"
            :disabled="retryingTaskId === t.id"
            :title="`用原配置重跑任务 ${t.id}`"
            @click.stop="retryTask(t)"
          >
            {{ retryingTaskId === t.id ? '重跑中…' : '重跑' }}
          </button>
          <button
            v-if="isCancellable(t)"
            class="btn btn-ghost t-cancel"
            :disabled="cancellingId === t.id"
            title="协作式停止该任务，已入库数据保留"
            @click.stop="cancelTask(t)"
          >
            {{ cancellingId === t.id ? '停止中…' : '停止' }}
          </button>
        </div>
      </div>
      <p v-if="tasksLoading" class="state-line" role="status">正在加载任务记录…</p>
      <div v-else-if="tasksError" class="state-line err" role="alert">
        <span>{{ tasksError }}</span>
        <button class="btn btn-ghost" title="重新加载任务列表" @click="loadTasks">重试</button>
      </div>
      <p v-else-if="!tasks.length" class="state-line empty">
        还没有采集任务，点上方「手动触发抓取」开始一次；跑起来后点任务行就能看过程与抓取内容。
      </p>
    </div>

    <!-- 独立分区子组件：data-section 均通过属性透传挂在各自单根 .panel 上，用 v-show 保持 ref 与锚点常驻 -->
    <PriceCrawlPanel v-show="showSection('price')" data-section="price" />
    <AdminReviewPanel
      ref="reviewPanelRef"
      v-show="showSection('review')"
      data-section="review"
      @reviewed="onReviewed"
      @pending-count="pendingCount = $event"
    />
    <AdminNewPoiPanel v-show="showSection('new')" data-section="new" @submitted="onNewPoiSubmitted" />
    <AdminVersionPanel ref="versionPanelRef" v-show="showSection('version')" data-section="version" />
    <AdminEditsPanel ref="editsPanelRef" v-show="showSection('edits')" data-section="edits" />
    <AdminInactivePanel ref="inactivePanelRef" v-show="showSection('inactive')" data-section="inactive" @restored="onRestored" />

    <!-- 抓取任务详情抽屉：Teleport 到 body 的右侧浮层，带 data-overlay 走地图遮挡护栏 -->
    <TaskDetailDrawer
      :open="drawerOpen"
      :task="activeTask"
      :loading="taskDetailLoading"
      :error="taskDetailError"
      :items="taskItems"
      :logs="taskLogs"
      :config="taskConfig"
      :cancellable="!!activeTask && isCancellable(activeTask)"
      :cancelling="!!activeTask && cancellingId === activeTask.id"
      :retrying="!!activeTask && retryingTaskId === activeTask.id"
      :items-rows="itemsRows"
      :items-total="itemsTotal"
      :items-page="itemsPage"
      :items-page-count="itemsPageCount"
      :items-loading="itemsLoading"
      :items-error="itemsError"
      :items-action="itemsAction"
      :items-page-no="itemsPageNo"
      @close="closeTaskDrawer"
      @reload="reloadTaskDetail"
      @cancel="cancelTask"
      @retry="retryTask"
      @load-items="loadItems"
      @toggle-items="onItemsToggle"
      @update:items-action="itemsAction = $event"
      @update:items-page-no="itemsPageNo = $event"
    />
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { describeError } from '../utils/apiError.js'
import { adminErrText, fmtTime, statusText } from '../utils/adminFormat.js'
import {
  ADMIN_SECTIONS, ADMIN_GROUPS, normalizeAdminGroup, isSectionVisible,
  pickActiveSection, isScrolledToBottom,
} from '../utils/adminSections.js'
import { useToast } from '../composables/useToast.js'
import { useCity } from '../composables/useCity.js'
import TaskDetailDrawer from '../components/TaskDetailDrawer.vue'
import AdminGlobalConfigPanel from '../components/admin/AdminGlobalConfigPanel.vue'
import AdminNewPoiPanel from '../components/admin/AdminNewPoiPanel.vue'
import AdminReviewPanel from '../components/admin/AdminReviewPanel.vue'
import AdminVersionPanel from '../components/admin/AdminVersionPanel.vue'
import AdminEditsPanel from '../components/admin/AdminEditsPanel.vue'
import AdminInactivePanel from '../components/admin/AdminInactivePanel.vue'
import PriceCrawlPanel from './PriceCrawlPanel.vue'
import {
  triggerCrawl, listCrawlTasks, listCrawlSources, getCrawlSourceStats, getCrawlTask,
  getCrawlSchedule, setCrawlSchedule,
  setAdminToken, getAdminToken,
  retryCrawlTask, cancelCrawlTask, getCrawlItems,
  clearAdminAuthNotice, fetchHealth,
} from '../api/poi.js'

const props = defineProps({
  initialGroup: { type: String, default: '' },
  initialSource: { type: String, default: '' },
  authMode: { type: String, default: '' },
})
const emit = defineEmits(['token-changed'])

// 四分组工作台（默认首屏聚焦「纠错审核」，支持切「全部展开」兼容原 8 区滚动）
// 分组 → 分区映射放在 adminSections.js，由单测保证 8 个分区无一遗漏。
const WORKSPACE_GROUPS = ADMIN_GROUPS
const activeGroup = ref(normalizeAdminGroup(props.initialGroup))
const pendingCount = ref(0)
watch(() => props.initialGroup, (g) => { if (g) activeGroup.value = normalizeAdminGroup(g) })
function showSection(sectionKey) {
  return isSectionVisible(activeGroup.value, sectionKey)
}

// 部署端开启匿名演示（auth=demo）时不需要令牌，只读提示条不该出现
const authMode = ref(props.authMode || '')
watch(() => props.authMode, (m) => { if (m) authMode.value = m })
const showReadonlyBanner = computed(() => !tokenSaved.value && authMode.value !== 'demo')
async function loadAuthMode() {
  try {
    const h = await fetchHealth()
    authMode.value = h?.auth || ''
  } catch {
    authMode.value = ''
  }
}

// 子面板引用：保存令牌或关联操作完成后统一触发局部重载
const globalCfgRef = ref(null)
const reviewPanelRef = ref(null)
const versionPanelRef = ref(null)
const editsPanelRef = ref(null)
const inactivePanelRef = ref(null)

// 采集控制台配置
const { currentCity } = useCity()
const crawlCategory = ref('bank')
const sources = ref([])
const sourceStats = ref([])
const availableCrawlerSources = ref(0)
const selectedSource = ref(props.initialSource || 'web')
watch(() => props.initialSource, (s) => { if (s) selectedSource.value = s })
const crawlCity = ref('')
const crawlDistrict = ref('')
const crawlKeyword = ref('')
const maxPages = ref(20)
const intervalMs = ref(1000)
const crawlTargets = ref('')
// 深度全覆盖：只在银行 · 未指定区县 · 高德/种子源时真正生效（后端 _bank_scopes），
// 其余组合后端会静默忽略，故 doCrawl 里按同一条件才发送，避免误导操作者。
const deepCrawl = ref(false)
const deepApplicable = computed(
  () => crawlCategory.value === 'bank' && !crawlDistrict.value.trim()
    && (selectedSource.value === 'amap' || selectedSource.value === 'seed'),
)
const scheduleEnabled = ref(false)
const scheduleLoading = ref(false)
const scheduleNote = ref('')
const scheduleIntervalHours = ref(6)
const activeSource = computed(() => sources.value.find((s) => s.key === selectedSource.value) || null)

// 当前任务与任务历史
const activeTask = ref(null)
const taskItems = ref([])
const taskLogs = ref([])
const taskConfig = ref(null)
const crawling = ref(false)
const polling = ref(false)
const crawlProgress = ref('')
const activeTaskId = ref(null)
const tasks = ref([])
const tasksLoading = ref(false)
const tasksError = ref('')
const retryingTaskId = ref(null)

// ============ 统一提示 ============
const {
  success: toastSuccess, error: toastError, warning: toastWarning, info: toastInfo,
} = useToast()

const TOAST_SENDERS = {
  success: toastSuccess, error: toastError, warning: toastWarning, info: toastInfo,
}
function showToast(type, text) {
  const send = TOAST_SENDERS[type] || toastInfo
  send(text)
}

// ============ 分区导航 ============
const sections = ADMIN_SECTIONS
const scrollRoot = ref(null)
const activeSection = ref(ADMIN_SECTIONS[0].key)
let sectionObserver = null
let syncRaf = 0
const TOC_LINE = 52

// ============ 任务详情抽屉与明细 ============
const drawerOpen = ref(false)
const taskDetailLoading = ref(false)
const taskDetailError = ref('')

const cancellingId = ref(null)
const CANCELLABLE = new Set(['pending', 'running'])
function isCancellable(task) {
  return !!task && CANCELLABLE.has(task.status) && !task.cancel_requested
}

const itemsRows = ref([])
const itemsTotal = ref(0)
const itemsPage = ref(1)
const itemsPageSize = 10
const itemsAction = ref('')
const itemsPageNo = ref(null)
const itemsLoading = ref(false)
const itemsError = ref('')
const itemsPageCount = computed(() => Math.max(1, Math.ceil(itemsTotal.value / itemsPageSize)))

function resetItems() {
  itemsRows.value = []
  itemsTotal.value = 0
  itemsPage.value = 1
  itemsAction.value = ''
  itemsPageNo.value = null
  itemsError.value = ''
}

async function loadItems(page = 1) {
  const id = activeTask.value && activeTask.value.id
  if (!id) return
  itemsLoading.value = true
  itemsError.value = ''
  try {
    const params = { page, page_size: itemsPageSize }
    if (itemsAction.value) params.action = itemsAction.value
    if (itemsPageNo.value !== null && itemsPageNo.value !== '' && !Number.isNaN(itemsPageNo.value)) {
      params.page_no = itemsPageNo.value
    }
    const res = await getCrawlItems(id, params)
    itemsRows.value = res.items || []
    itemsTotal.value = res.total || 0
    itemsPage.value = res.page || page
  } catch (e) {
    itemsError.value = adminErrText(e, '抓取明细读取失败')
  } finally {
    itemsLoading.value = false
  }
}

function onItemsToggle(event) {
  if (event.target.open && !itemsRows.value.length) loadItems(1)
}

async function cancelTask(task) {
  if (!isCancellable(task) || cancellingId.value != null) return
  cancellingId.value = task.id
  try {
    await cancelCrawlTask(task.id, '运营页手动停止')
    showToast('success', `已请求停止任务 ${task.id}：下一页前收尾，已入库数据保留不回滚`)
    if (activeTask.value && activeTask.value.id === task.id) {
      activeTask.value = { ...activeTask.value, cancel_requested: true }
      try {
        applyTaskDetail(await getCrawlTask(task.id))
      } catch { /* 详情由后续轮询刷新 */ }
    }
    await loadTasks()
    window.dispatchEvent(new CustomEvent('poi:crawl-changed'))
  } catch (e) {
    showToast('error', adminErrText(e, '停止采集失败'))
  } finally {
    cancellingId.value = null
  }
}

// 管理令牌（仅本次会话）
const adminTokenInput = ref(getAdminToken() || '')
const tokenSaved = ref(!!getAdminToken())

const POLL_INTERVAL = 2000
const POLL_MAX = 40
let pollTimer = null
let pollCount = 0
let pollGeneration = 0
let destroyed = false

onMounted(() => {
  loadAuthMode()
  loadSources()
  loadSourceStats()
  loadSchedule()
  loadTasks()
  setupSectionSpy()
  window.addEventListener('poi:admin-token-saved', onAdminTokenSaved)
})

onBeforeUnmount(() => {
  destroyed = true
  pollGeneration++
  stopPolling()
  teardownSectionSpy()
  window.removeEventListener('poi:admin-token-saved', onAdminTokenSaved)
})

// ============ 分区导航：滚动定位与高亮 ============
function sectionEl(key) {
  const root = scrollRoot.value
  return root ? root.querySelector(`[data-section="${key}"]`) : null
}

function measureSections() {
  const root = scrollRoot.value
  if (!root) return []
  const rootTop = root.getBoundingClientRect().top
  const entries = []
  for (const s of sections) {
    const el = sectionEl(s.key)
    if (!el) continue
    entries.push({ key: s.key, top: el.getBoundingClientRect().top - rootTop })
  }
  return entries
}

function syncActiveSection() {
  const root = scrollRoot.value
  if (!root) return
  const atBottom = isScrolledToBottom(root.scrollTop, root.clientHeight, root.scrollHeight)
  const picked = pickActiveSection(measureSections(), TOC_LINE, { atBottom })
  if (picked) activeSection.value = picked
}

function scheduleSync() {
  if (syncRaf) return
  syncRaf = requestAnimationFrame(() => {
    syncRaf = 0
    syncActiveSection()
  })
}

function setupSectionSpy() {
  const root = scrollRoot.value
  if (!root) return
  root.addEventListener('scroll', scheduleSync, { passive: true })
  if (typeof IntersectionObserver === 'function') {
    sectionObserver = new IntersectionObserver(scheduleSync, {
      root,
      threshold: [0, 0.25, 0.5, 1],
      rootMargin: `-${TOC_LINE}px 0px -40% 0px`,
    })
    for (const s of sections) {
      const el = sectionEl(s.key)
      if (el) sectionObserver.observe(el)
    }
  }
  syncActiveSection()
}

function teardownSectionSpy() {
  const root = scrollRoot.value
  if (root) root.removeEventListener('scroll', scheduleSync)
  if (sectionObserver) {
    sectionObserver.disconnect()
    sectionObserver = null
  }
  if (syncRaf) {
    cancelAnimationFrame(syncRaf)
    syncRaf = 0
  }
}

function scrollToSection(key) {
  const el = sectionEl(key)
  if (!el) return
  const reduce = typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  el.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' })
  activeSection.value = key
}

// ============ 采集控制台 ============
async function loadSources() {
  try {
    const res = await listCrawlSources()
    sources.value = res.items || []
    if (res.default) selectedSource.value = res.default
  } catch (e) {
    showToast('error', '数据源清单加载失败：' + describeError(e))
  }
}

async function loadSourceStats() {
  try {
    const res = await getCrawlSourceStats()
    sourceStats.value = Array.isArray(res?.items) ? res.items : []
    availableCrawlerSources.value = Number(res?.available_crawler_sources || 0)
  } catch {
    sourceStats.value = []
    availableCrawlerSources.value = 0
  }
}

function pickSourceFromCard(item) {
  if (!item) return
  if (item.key === 'price_web') {
    scrollToSection('prices')
    return
  }
  if (item.key === 'manual') {
    activeGroup.value = 'review'
    return
  }
  if (!item.available) {
    showToast('info', `${item.label} 暂不可用，请先在服务端 .env 配置对应密钥`)
    return
  }
  selectedSource.value = item.key
  onSourceChange()
}

async function loadSchedule() {
  try {
    const res = await getCrawlSchedule()
    scheduleEnabled.value = !!res.enabled
    scheduleNote.value = res.note ? String(res.note) : ''
    if (res.interval_hours != null) scheduleIntervalHours.value = res.interval_hours
  } catch {
    scheduleNote.value = ''
  }
}

async function toggleSchedule() {
  if (scheduleLoading.value) return
  scheduleLoading.value = true
  try {
    const res = await setCrawlSchedule(!scheduleEnabled.value)
    scheduleEnabled.value = !!res.enabled
    showToast('success', scheduleEnabled.value ? '定时自动抓取已开启' : '定时自动抓取已关闭')
  } catch (e) {
    showToast('error', adminErrText(e, '自动抓取开关设置失败'))
  } finally {
    scheduleLoading.value = false
  }
}

function onSourceChange() {
  if (selectedSource.value !== 'web' && crawlTargets.value.trim()) {
    showToast('info', '目标页面 URL 仅对网页爬虫源生效，已保留但不会下发')
  }
}

function applyTaskDetail(d) {
  const prevId = activeTask.value && activeTask.value.id
  activeTask.value = d
  taskItems.value = d.items || []
  taskLogs.value = d.logs || []
  taskConfig.value = d.config || null
  taskDetailLoading.value = false
  taskDetailError.value = ''
  if (prevId !== d.id) resetItems()
}

async function openTaskDrawer(id, event) {
  if (event && event.currentTarget && typeof event.currentTarget.focus === 'function') {
    event.currentTarget.focus({ preventScroll: true })
  }
  drawerOpen.value = true
  activeTaskId.value = id
  if (!activeTask.value || activeTask.value.id !== id) {
    activeTask.value = null
    taskItems.value = []
    taskLogs.value = []
    taskConfig.value = null
    resetItems()
  }
  await loadTaskDetail(id)
}

async function loadTaskDetail(id) {
  if (id == null) return
  taskDetailLoading.value = true
  taskDetailError.value = ''
  try {
    applyTaskDetail(await getCrawlTask(id))
  } catch (e) {
    taskDetailError.value = adminErrText(e, '任务详情加载失败')
  } finally {
    taskDetailLoading.value = false
  }
}

function reloadTaskDetail() {
  loadTaskDetail(activeTaskId.value)
}

function closeTaskDrawer() {
  drawerOpen.value = false
}

function kindText(k) {
  return {
    official_api: '官方 API', open_data: '开源零额度', web_crawler: '网页爬虫',
    fixture: '离线 Fixture', manual: '人工录入',
  }[k] || k
}

async function loadTasks() {
  tasksLoading.value = true
  tasksError.value = ''
  try {
    const res = await listCrawlTasks()
    tasks.value = res.items || []
  } catch (e) {
    tasksError.value = adminErrText(e, '任务列表加载失败')
  } finally {
    tasksLoading.value = false
  }
}

async function doCrawl() {
  if (crawling.value || polling.value) return
  crawling.value = true
  crawlProgress.value = ''
  activeTask.value = null
  taskItems.value = []
  taskLogs.value = []
  taskConfig.value = null
  const params = {
    category: crawlCategory.value,
    source: selectedSource.value,
    city: crawlCity.value.trim() || currentCity.value || undefined,
    district: crawlDistrict.value.trim() || undefined,
    keyword: crawlKeyword.value.trim() || undefined,
    max_pages: Number(maxPages.value) || 20,
    interval_ms: Number(intervalMs.value) || 1000,
    deep: deepCrawl.value && deepApplicable.value ? true : undefined,
    targets: selectedSource.value === 'web' ? (crawlTargets.value.trim() || undefined) : undefined,
  }
  try {
    const res = await triggerCrawl(params)
    activeTaskId.value = res?.task_id ?? res?.id ?? null
    showToast('success', '抓取任务已启动，右侧抽屉会实时显示进度与抓取内容')
    await loadTasks()
    drawerOpen.value = true
    taskDetailLoading.value = true
    taskDetailError.value = ''
    window.dispatchEvent(new CustomEvent('poi:crawl-changed'))
    startPolling()
  } catch (e) {
    showToast('error', adminErrText(e, '抓取启动失败，请检查配置或管理令牌'))
  } finally {
    crawling.value = false
  }
}

function startPolling() {
  stopPolling()
  pollGeneration++
  polling.value = true
  pollCount = 0
  crawlProgress.value = '抓取进行中，正在同步任务状态…'
  pollTimer = setTimeout(pollOnce, POLL_INTERVAL)
}

function stopPolling() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

function pollStale(gen) {
  return destroyed || gen !== pollGeneration
}

async function pollOnce() {
  const gen = pollGeneration
  if (pollStale(gen)) return
  try {
    const id = activeTaskId.value
    const [detail, list] = await Promise.all([
      id ? getCrawlTask(id) : Promise.resolve(null),
      listCrawlTasks(),
    ])
    if (pollStale(gen)) return
    tasks.value = list.items || []
    if (detail) applyTaskDetail(detail)
    const status = detail?.status
    if (status && status !== 'running' && status !== 'pending') {
      finishPolling(status)
      return
    }
    pollCount += 1
    crawlProgress.value = `抓取进行中… ${detail?.current_step || ''}（${detail?.progress || 0}%，已同步 ${pollCount}/${POLL_MAX} 次）`
    if (pollCount >= POLL_MAX) {
      finishPolling('running', true)
      return
    }
    if (pollStale(gen)) return
    pollTimer = setTimeout(pollOnce, POLL_INTERVAL)
  } catch (e) {
    if (pollStale(gen)) return
    finishPolling('', false, '任务状态同步失败：' + describeError(e))
  }
}

function finishPolling(status, timeout = false, errMsg = '') {
  stopPolling()
  polling.value = false
  crawlProgress.value = ''
  if (status === 'done' || status === 'cancelled') {
    loadSourceStats()
    versionPanelRef.value?.reload()
    window.dispatchEvent(new CustomEvent('poi:crawl-changed'))
  }
  if (errMsg) showToast('error', errMsg)
  else if (timeout) showToast('info', '任务仍在运行，可在任务列表继续查看进度')
  else if (status === 'done') showToast('success', '抓取任务已完成')
  else if (status === 'failed') showToast('error', '抓取任务执行失败，请查看任务列表')
}

async function retryTask(t) {
  if (retryingTaskId.value != null) return
  retryingTaskId.value = t.id
  try {
    const res = await retryCrawlTask(t.id)
    showToast('success', `已按原配置重跑任务 ${t.id}，新任务号 ${res.task_id}`)
    await loadTasks()
    window.dispatchEvent(new CustomEvent('poi:crawl-changed'))
  } catch (e) {
    showToast('error', adminErrText(e, '重跑失败'))
  } finally {
    retryingTaskId.value = null
  }
}

// ============ 子面板跨区联动 ============
function onNewPoiSubmitted() {
  reviewPanelRef.value?.reload()
}

function onReviewed() {
  versionPanelRef.value?.reload()
}

function onRestored() {
  editsPanelRef.value?.reload()
  versionPanelRef.value?.reload()
}

// ============ 管理令牌与统一重载 ============
function saveAdminToken() {
  const t = adminTokenInput.value.trim()
  setAdminToken(t)
  tokenSaved.value = !!t
  if (t) clearAdminAuthNotice()
  emit('token-changed')
  showToast(t ? 'success' : 'info', t ? '管理令牌已保存到本次会话' : '已清除管理令牌')
  refreshAdminData()
}

function refreshAdminData() {
  loadSourceStats()
  loadTasks()
  loadSchedule()
  globalCfgRef.value?.reload()
  reviewPanelRef.value?.reload()
  versionPanelRef.value?.reload()
  editsPanelRef.value?.reload()
  inactivePanelRef.value?.reload()
}

function onAdminTokenSaved() {
  adminTokenInput.value = getAdminToken() || ''
  tokenSaved.value = !!adminTokenInput.value
  emit('token-changed')
  refreshAdminData()
  if (drawerOpen.value && taskDetailError.value) reloadTaskDetail()
}
</script>

<style scoped>
.admin-view { display: flex; flex-direction: column; gap: 16px; overflow-y: auto; min-width: 0; }
.admin-view :deep([data-section]) { scroll-margin-top: 58px; }

.admin-toc {
  position: sticky;
  top: 0;
  z-index: 8;
  flex: 0 0 auto;
  display: flex;
  gap: 6px;
  padding: 8px;
  overflow-x: auto;
  overflow-y: hidden;
  scrollbar-width: none;
  background: rgba(255, 255, 255, 0.98);
  border: 1px solid var(--border);
  border-radius: var(--radius-pill);
  box-shadow: var(--shadow-1);
}
.admin-toc::-webkit-scrollbar { display: none; }

.toc-chip {
  flex: 0 0 auto;
  min-height: 32px;
  padding: 0 14px;
  border: 1px solid transparent;
  border-radius: var(--radius-pill);
  background: transparent;
  color: var(--t2);
  font-size: 12.5px;
  white-space: nowrap;
  transition: background 0.16s ease, color 0.16s ease, border-color 0.16s ease;
}
.toc-chip:hover { background: var(--brand-50); color: var(--brand); }
.toc-chip.on {
  background: var(--brand-grad);
  color: var(--brand-ink);
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(37, 99, 235, 0.35);
}
.toc-chip:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }

.panel {
  background: var(--surface-grad, var(--surface));
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 18px;
  box-shadow: var(--shadow-1);
  max-width: 100%;
  transition: box-shadow 0.18s ease;
}
.panel:hover { box-shadow: var(--shadow-2); }

/* 面板标题：左侧品蓝信号条；使用 :deep 统一覆盖拆出的子面板 h4 */
.admin-view :deep(.panel h4) {
  position: relative;
  font-size: 14px;
  letter-spacing: 0.02em;
  margin-bottom: 14px;
  padding-left: 10px;
}
.admin-view :deep(.panel h4::before) {
  content: "";
  position: absolute;
  left: 0;
  top: 2px;
  bottom: 2px;
  width: 3px;
  border-radius: 2px;
  background: var(--brand-grad, var(--brand));
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.08);
}

.crawl-controls { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }

.source-card {
  margin-top: 12px; padding: 12px 14px;
  border: 1px solid var(--border); border-radius: var(--radius-sm);
  background: var(--surface);
}
.source-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.source-kind { padding: 2px 9px; border-radius: 999px; font-size: 11px; background: var(--brand-50); color: var(--brand); }
.source-name { font-weight: 600; font-size: 13px; }
.source-tag { padding: 2px 8px; border-radius: 999px; font-size: 11px; background: var(--surface-2); color: var(--t3); }
.source-tag.warn { background: rgba(220, 38, 38, 0.12); color: var(--danger); }
.source-desc { margin: 8px 0 0; font-size: 12px; color: var(--t2); line-height: 1.65; }
.source-compliance { margin-top: 8px; font-size: 12px; color: var(--t2); }
.source-compliance summary { cursor: pointer; color: var(--brand); }
.source-compliance ul { margin: 6px 0 0; padding-left: 18px; line-height: 1.7; }

.crawl-config { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-top: 12px; }
.cfg-item { display: flex; flex-direction: column; gap: 5px; font-size: 11.5px; color: var(--t3); min-width: 0; }
.cfg-item .inp { width: 100%; box-sizing: border-box; }
.cfg-check { flex-direction: row; align-items: center; flex-wrap: wrap; }
.cfg-check input[type="checkbox"] { width: 16px; height: 16px; accent-color: var(--brand); }
.cfg-check small { flex-basis: 100%; color: var(--t3); line-height: 1.5; }
.cfg-wide { grid-column: 1 / -1; }

.t-source { padding: 2px 9px; border-radius: 999px; font-size: 11px; background: var(--brand-50); color: var(--brand); }
.t-source.web { background: rgba(13, 148, 136, 0.12); color: #0d9488; }
.t-source.seed { background: rgba(124, 58, 237, 0.12); color: #7c3aed; }
.t-source.manual { background: var(--accent-50); color: var(--warning); }
.task-row.clickable { cursor: pointer; }
.t-mini-track { width: 60px; height: 5px; border-radius: 999px; background: var(--surface-2); overflow: hidden; }
.t-mini-track i { display: block; height: 100%; background: var(--brand); }

.token-controls { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.token-controls .inp { flex: 1; min-width: 220px; }
.inp {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 13px;
  background: var(--surface);
  box-shadow: inset 0 1px 2px rgba(15, 23, 42, 0.04);
  color: var(--t1);
  min-width: 0;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.inp:focus {
  border-color: var(--brand);
  box-shadow: var(--ring, 0 0 0 3px rgba(37, 99, 235, 0.12));
}
.inp.sel { min-width: 120px; cursor: pointer; }
.hint { font-size: 12px; color: var(--t3); margin-top: 10px; }
.hint.ok { color: var(--success); }
.hint.note {
  color: var(--t2);
  background: var(--surface-muted);
  border-left: 2px solid var(--border-strong);
  border-radius: var(--radius-xs);
  padding: 7px 10px;
}
.drawer-entry { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.drawer-entry .link-btn { min-height: 32px; }

.progress-bar {
  margin-top: 12px;
  padding: 9px 12px;
  background: var(--brand-50);
  color: var(--brand);
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  display: flex;
  align-items: center;
  gap: 8px;
  word-break: break-word;
}
.spinner {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  border: 2px solid var(--brand-100);
  border-top-color: var(--brand);
  animation: spin 0.8s linear infinite;
  flex-shrink: 0;
}
@keyframes spin { to { transform: rotate(360deg); } }

.task-list { margin-top: 14px; display: flex; flex-direction: column; gap: 8px; }
.task-row {
  display: flex; align-items: center; gap: 12px;
  padding: 10px 12px; background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-sm);
  font-size: 12.5px; flex-wrap: wrap;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6);
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.task-row:hover { border-color: var(--border-strong); box-shadow: var(--shadow-1); }
.task-row:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.t-cat { font-weight: 600; }
.t-status { padding: 2px 9px; border-radius: 999px; font-size: 11px; }
.t-status.done { background: rgba(22, 163, 74, 0.12); color: var(--success); }
.t-status.running { background: var(--brand-50); color: var(--brand); }
.t-status.failed { background: rgba(220, 38, 38, 0.12); color: var(--danger); }
.t-status.pending { background: var(--accent-50); color: var(--warning); }
.t-count { color: var(--t2); font-family: var(--mono); font-variant-numeric: tabular-nums; }
.t-time { margin-left: auto; color: var(--t3); font-family: var(--mono); font-variant-numeric: tabular-nums; }
.t-error { flex-basis: 100%; font-size: 11.5px; color: var(--danger); word-break: break-word; }
.t-retry { padding: 3px 10px; font-size: 11px; margin-left: auto; }
.t-cancel { padding: 3px 10px; font-size: 11px; margin-left: 6px; color: var(--danger); }

.state-line { margin-top: 12px; font-size: 12.5px; color: var(--t3); word-break: break-word; }
.state-line.err { color: var(--danger); display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.state-line.empty { text-align: center; padding: 18px; }
.btn:disabled { opacity: 0.55; cursor: not-allowed; }

/* 友好只读引导条 + 分组分隔线 + 折叠高级参数 */
.readonly-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border-radius: var(--radius);
  background: rgba(37, 99, 235, 0.06);
  border: 1px solid rgba(37, 99, 235, 0.18);
  font-size: 12.5px;
  color: var(--t2);
}
.readonly-btn {
  padding: 5px 12px;
  font-size: 12px;
  color: var(--brand);
  white-space: nowrap;
}
.toc-sep {
  width: 1px;
  background: var(--border);
  margin: 4px 2px;
  flex-shrink: 0;
}
.toc-all {
  margin-left: auto;
  color: var(--t3);
}
.toc-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 17px;
  height: 17px;
  padding: 0 5px;
  margin-left: 5px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  background: #dc2626;
  color: #fff;
  line-height: 1;
}
.admin-sub-toc {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  padding: 2px 4px;
}
.sub-chip {
  padding: 4px 10px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--t2);
  font-size: 12px;
}
.sub-chip.on {
  border-color: var(--brand);
  color: var(--brand);
  background: var(--brand-50);
  font-weight: 600;
}
.adv-crawl {
  margin-top: 12px;
  border: 1px dashed var(--border-strong);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
  background: var(--surface-muted);
}
.adv-crawl > summary {
  cursor: pointer;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--t2);
  user-select: none;
}
.adv-crawl[open] > summary {
  margin-bottom: 10px;
  color: var(--brand);
}

.crawl-panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.crawl-panel-head h4 {
  margin: 0;
}
.multi-src-pill {
  display: inline-flex;
  align-items: center;
  padding: 3px 10px;
  border-radius: var(--radius-pill);
  font-size: 11.5px;
  font-weight: 600;
  color: #0f766e;
  background: #f0fdfa;
  border: 1px solid #99f6e4;
}
.source-overview {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(146px, 1fr));
  align-items: stretch;
  gap: 10px;
  margin-bottom: 12px;
}
.src-stat-card {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 6px;
  min-height: 82px;
  padding: 10px 12px;
  text-align: left;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface-grad, var(--surface));
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
  transition: border-color 0.18s var(--ease-out), background 0.18s var(--ease-out), transform 0.18s var(--ease-out), box-shadow 0.18s var(--ease-out);
  cursor: pointer;
}
.src-stat-card:hover {
  border-color: var(--brand);
  background: var(--brand-50);
  transform: translateY(-2px);
  box-shadow: var(--shadow-1);
}
.src-stat-card.active {
  border-color: var(--brand);
  background: var(--brand-50);
  box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.14);
}
.src-stat-card.muted {
  opacity: 0.68;
  background: var(--surface-muted);
}
.ssc-top {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.ssc-dot {
  flex: none;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #cbd5e1;
}
.ssc-dot.on {
  background: #10b981;
}
.ssc-name {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--t1);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ssc-nums {
  display: flex;
  align-items: baseline;
  gap: 4px;
}
.ssc-nums strong {
  font-size: 17px;
  font-variant-numeric: tabular-nums;
  color: var(--t1);
}
.ssc-unit {
  font-size: 11px;
  color: var(--t3);
}
.ssc-foot {
  font-size: 11px;
  color: var(--t3);
}

@media (max-width: 768px) {
  .panel { padding: 14px; }
  .t-time { margin-left: 0; }
}
</style>
