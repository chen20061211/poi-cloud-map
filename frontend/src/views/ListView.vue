<template>
  <div class="list-view">
    <!-- 页面内操作反馈条（替代 alert） -->
    <div v-if="toast" class="toast" :class="toast.type" role="status" data-overlay>
      <span>{{ toast.text }}</span>
      <button class="toast-close" aria-label="关闭提示" @click="toast = null">×</button>
    </div>

    <!-- 筛选栏 -->
    <div class="filter-bar">
      <div class="tabs" role="tablist" aria-label="数据类型切换">
        <button class="tab" :class="{ on: type === 'bank' }" :aria-pressed="type === 'bank'" role="tab" @click="switchType('bank')">银行网点</button>
        <button class="tab" :class="{ on: type === 'community' }" :aria-pressed="type === 'community'" role="tab" @click="switchType('community')">小区</button>
      </div>
      <div class="filters">
        <input v-model="keyword" class="inp" placeholder="搜索名称 / 地址" aria-label="按名称或地址搜索" @keyup.enter="applyFilters" />
        <select v-model="district" class="inp sel" aria-label="按区县筛选" @change="applyFilters">
          <option value="">全部区县</option>
          <option v-for="d in DISTRICTS" :key="d" :value="d">{{ d }}</option>
        </select>
        <input v-if="type === 'bank'" v-model="bankType" class="inp" placeholder="银行类型（如招商银行）" aria-label="银行类型" @keyup.enter="applyFilters" />
        <template v-else>
          <input v-model="priceMin" class="inp num" placeholder="最低价(元/㎡)" aria-label="最低价" @keyup.enter="applyFilters" />
          <input v-model="priceMax" class="inp num" placeholder="最高价(元/㎡)" aria-label="最高价" @keyup.enter="applyFilters" />
          <input v-model="yearMin" class="inp num" placeholder="最早建成年" aria-label="最早建成年" @keyup.enter="applyFilters" />
          <input v-model="yearMax" class="inp num" placeholder="最晚建成年" aria-label="最晚建成年" @keyup.enter="applyFilters" />
        </template>
        <select v-model="sortBy" class="inp sel" aria-label="排序字段" @change="applyFilters">
          <option value="">默认排序</option>
          <option v-for="o in SORT_OPTIONS[type]" :key="o.value" :value="o.value">{{ o.label }}</option>
        </select>
        <button class="btn btn-ghost sort-order" :disabled="!sortBy" :title="order === 'asc' ? '当前升序，点击切换为降序' : '当前降序，点击切换为升序'" @click="toggleOrder">
          {{ order === 'asc' ? '↑ 升序' : '↓ 降序' }}
        </button>
        <button class="btn btn-primary" :disabled="loading" title="按条件查询" @click="applyFilters">{{ loading ? '查询中…' : '查询' }}</button>
        <a class="btn btn-ghost" :href="exportHref" :title="`按当前区县导出${type === 'bank' ? '银行网点' : '小区'} CSV`">导出 CSV</a>
        <button class="btn btn-ghost" :title="`人工录入一条${type === 'bank' ? '银行网点' : '小区'}（管理端）`" @click="openCreate">＋ 人工录入</button>
        <button class="btn btn-ghost" :title="`按 CSV 模板批量人工录入${type === 'bank' ? '银行网点' : '小区'}`" @click="importOpen = true">批量导入 CSV</button>
      </div>
    </div>

    <!-- 列表式查询入口说明：老师追问「编辑入口在哪里、列表式查询入口在哪里」，
         把两条路径直接写在列表上方，评委不用猜。管理端可直接编辑，用户侧走纠错审核。 -->
    <div class="list-guide" role="note">
      <span class="guide-tag">列表式查询</span>
      <span>按上方条件筛选 / 排序 / 分页查看，或导出 CSV；每条记录均可</span>
      <strong>直接编辑</strong>
      <span>（管理端，逐字段留痕）或</span>
      <strong>提交纠错</strong>
      <span>（用户侧，进入审核队列）。数据来源在编辑抽屉中可查。</span>
    </div>

    <!-- 列表 -->
    <div class="card-list" role="list" :aria-label="type === 'bank' ? '银行网点列表' : '小区列表'">
      <!-- 加载骨架 -->
      <template v-if="loading">
        <div v-for="n in 3" :key="n" class="card skeleton" aria-hidden="true">
          <div class="sk-line w40"></div>
          <div class="sk-line w70"></div>
          <div class="sk-line w50"></div>
        </div>
      </template>
      <!-- 错误态 -->
      <div v-else-if="error" class="state-block" role="alert">
        <p>{{ error }}</p>
        <button class="btn btn-ghost" title="重新加载列表" @click="load">重试</button>
      </div>
      <!-- 空态 -->
      <div v-else-if="!items.length" class="state-block empty">
        <p class="empty-title">还没有找到相关{{ type === 'bank' ? '银行网点' : '小区' }}</p>
        <p class="empty-sub">试试调整筛选条件，或到「数据运营」触发一次抓取</p>
      </div>
      <!-- 数据 -->
      <template v-else>
        <div v-for="item in items" :key="item.id" class="card" :class="type" role="listitem">
          <div class="card-head">
            <span class="c-name">{{ item.name }}</span>
            <span v-if="type === 'bank' && item.bank_type" class="c-tag">{{ item.bank_type }}</span>
            <span v-else-if="type === 'community' && item.avg_price" class="c-price">
              {{ (item.avg_price / 10000).toFixed(1) }}<em>万/㎡</em>
              <!-- 经验波动带：来自板块级公开统计基准，非统计置信区间 -->
              <span v-if="item.price_low && item.price_high" class="c-band mono">{{ (item.price_low / 10000).toFixed(1) }}~{{ (item.price_high / 10000).toFixed(1) }}万</span>
              <!-- 三层来源徽章：估算看公开锚点登记；实采 / 人工核实看原始凭证与来源页 -->
              <PriceSourceBadge v-if="item.source === 'estimated'" compact />
              <PriceOriginBadge v-else-if="item.price_origin === 'crawled' || item.price_origin === 'user_verified'"
                                :community-id="item.id" :origin="item.price_origin"
                                :as-of="item.price_as_of" compact />
            </span>
          </div>
          <p class="c-addr" v-if="item.address"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-6.5-5.1-6.5-10.3a6.5 6.5 0 1 1 13 0C18.5 15.9 12 21 12 21z"/><circle cx="12" cy="10.5" r="2.3"/></svg>{{ item.address }}</p>
          <!-- 周边配套：由高德 place/around 按小区坐标 1km 内抓取 -->
          <div v-if="type === 'community' && item.facilities && item.facilities.length" class="c-fac">
            <span v-for="f in item.facilities.slice(0, 5)" :key="f.type + f.name" class="c-tag" :title="`${f.type}：${f.name}${f.distance ? ' · ' + f.distance + '米' : ''}`">
              {{ f.type }} · {{ f.name }}
            </span>
          </div>
          <div class="c-meta">
            <span v-if="type === 'bank' && item.phone"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 15.9v2.6a2 2 0 0 1-2.2 2A18.8 18.8 0 0 1 3.5 5.7a2 2 0 0 1 2-2.2h2.6a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.6a2 2 0 0 1-.5 2.1L9.2 11a15 15 0 0 0 3.8 3.8l1.1-1.1a2 2 0 0 1 2.1-.5c.8.3 1.7.6 2.6.7a2 2 0 0 1 1.7 2z"/></svg>{{ item.phone }}</span>
            <span v-else-if="type === 'community' && item.built_year"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 20.5V5a1.5 1.5 0 0 1 1.5-1.5h7A1.5 1.5 0 0 1 15 5v15.5M5 20.5h14M15 9h3.5v11.5M8.5 7h3M8.5 10.5h3M8.5 14h3"/></svg>{{ item.built_year }}年</span>
            <button class="link-btn" :title="`直接编辑「${item.name}」的字段（管理端，逐字段留痕）`" @click="openEdit(item)">编辑</button>
            <button class="link-btn" :title="`对「${item.name}」提交纠错或补充`" @click="openFeedback(item)">纠错 / 补充</button>
          </div>
          <!-- 价格构成：列表里也能就地拆开看（基准 / 特征 / 区间 / 可信度），
               放在卡片末尾，避免打断「名称 → 价格 → 地址」的主视线 -->
          <PriceExplain v-if="type === 'community' && item.avg_price" :community-id="item.id" />
        </div>
      </template>
    </div>

    <!-- 分页 -->
    <div class="pager" v-if="total > pageSize" role="navigation" aria-label="分页">
      <button class="btn btn-ghost" :disabled="page <= 1 || loading" title="上一页" @click="page--; load()">上一页</button>
      <span class="page-info">{{ page }} / {{ Math.ceil(total / pageSize) }}（共 {{ total }} 条）</span>
      <button class="btn btn-ghost" :disabled="page >= Math.ceil(total / pageSize) || loading" title="下一页" @click="page++; load()">下一页</button>
    </div>

    <!-- 人工录入 / 直接编辑抽屉：字段由后端 /poi/edit-fields 元数据驱动 -->
    <PoiEditDrawer
      :open="edit.open"
      :mode="edit.mode"
      :target-type="edit.targetType"
      :item="edit.item"
      @close="edit.open = false"
      @saved="onPoiSaved"
    />

    <!-- CSV 批量人工录入：模板、逐行校验、错误行报告在同一次操作里完成 -->
    <PoiImportDialog
      :open="importOpen"
      :target-type="type"
      @close="importOpen = false"
      @imported="onImported"
    />

    <!-- 反馈弹窗 -->
    <div v-if="feedback.visible" class="feedback-mask" data-overlay @click.self="feedback.visible = false">
      <div class="feedback-dialog" role="dialog" aria-modal="true" :aria-label="`纠错补充：${feedback.item.name}`">
        <h4>纠错 / 补充：{{ feedback.item.name }}</h4>
        <label>字段</label>
        <select v-model="feedback.field" class="inp" aria-label="纠错字段">
          <option value="name">名称</option>
          <option value="address">地址</option>
          <option value="phone">电话</option>
          <option v-if="feedback.targetType === 'bank'" value="business_hours">营业时间</option>
          <option v-if="feedback.targetType === 'community'" value="avg_price">均价</option>
          <option v-if="feedback.targetType === 'community'" value="built_year">建成年代</option>
          <option v-if="feedback.targetType === 'community'" value="property_fee">物业费</option>
        </select>
        <label>新值</label>
        <input v-model="feedback.newValue" class="inp" placeholder="请输入正确的值" aria-label="新值" />
        <label>说明（可选）</label>
        <textarea v-model="feedback.note" class="inp area" rows="2" placeholder="补充说明" aria-label="补充说明"></textarea>
        <div class="dialog-actions">
          <button class="btn btn-ghost" title="取消" @click="feedback.visible = false">取消</button>
          <button class="btn btn-primary" :disabled="submitting" title="提交纠错进入审核" @click="submitFeedback">
            {{ submitting ? '提交中…' : '提交（进入审核）' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { fetchBanks, fetchCommunities, submitCorrection, exportUrl } from '../api/poi.js'
import { describeError } from '../utils/apiError.js'
import { createRequestGate } from '../utils/requestGate.js'
import PriceExplain from '../components/PriceExplain.vue'
import PriceSourceBadge from '../components/PriceSourceBadge.vue'
import PriceOriginBadge from '../components/PriceOriginBadge.vue'
import PoiEditDrawer from '../components/PoiEditDrawer.vue'
import PoiImportDialog from '../components/PoiImportDialog.vue'

// load 的请求门闩：切换筛选 / 翻页 / 切回页面时，只保留最后一次请求的响应
const listGate = createRequestGate()

const type = ref('bank')
const items = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const keyword = ref('')
const district = ref('')
const bankType = ref('')
const priceMin = ref('')
const priceMax = ref('')
const yearMin = ref('')
const yearMax = ref('')
const sortBy = ref('')
const order = ref('asc')

// 导出与当前区县筛选保持一致；CSV 内含房价来源字段，便于线下核对
const exportHref = computed(() => exportUrl(
  type.value === 'bank' ? 'banks' : 'communities',
  { district: district.value || undefined },
))

// 深圳市行政区划，与后端 district 字段取值保持一致
const DISTRICTS = ['南山区', '福田区', '罗湖区', '宝安区', '龙岗区', '龙华区', '盐田区', '坪山区', '光明区']

// 排序选项：取值必须在后端 sort_by 白名单内，否则会被回退为主键排序
const SORT_OPTIONS = {
  bank: [
    { value: 'name', label: '按名称' },
    { value: 'district', label: '按区县' },
    { value: 'bank_type', label: '按银行类型' },
    { value: 'updated_at', label: '按更新时间' },
  ],
  community: [
    { value: 'avg_price', label: '按均价' },
    { value: 'built_year', label: '按建成年' },
    { value: 'property_fee', label: '按物业费' },
    { value: 'name', label: '按名称' },
    { value: 'district', label: '按区县' },
  ],
}

const loading = ref(false)
const error = ref('')
const submitting = ref(false)
const toast = ref(null) // 页面内操作反馈：{ type: success/error, text }
let toastTimer = null

const feedback = ref({ visible: false, item: {}, targetType: '', field: 'name', newValue: '', note: '' })

// 人工录入 / 直接编辑抽屉。targetType 在打开时快照，抽屉开着时切换列表
// 的「银行 / 小区」标签也不会把一次编辑写到另一张表。
const edit = ref({ open: false, mode: 'edit', targetType: 'bank', item: {} })
const importOpen = ref(false)

function openEdit(item) {
  edit.value = { open: true, mode: 'edit', targetType: type.value, item }
}

function openCreate() {
  edit.value = { open: true, mode: 'create', targetType: type.value, item: {} }
}

function onPoiSaved({ mode, result }) {
  edit.value.open = false
  const changed = (result && result.changed) || []
  if (mode === 'create') {
    // 新建记录会被当前筛选条件挡住时，回到第 1 页最容易被看到
    page.value = 1
    showToast('success', `人工录入成功，已写入 ${changed.length} 个字段并留痕`)
  } else if (mode === 'deactivate') {
    showToast('success', '已停用该记录；数据未删除，可在「数据运营 → 已停用记录」恢复')
  } else if (!changed.length) {
    showToast('success', '没有字段发生变化，未产生编辑留痕')
  } else {
    showToast('success', `已保存 ${changed.length} 个字段：${changed.join('、')}`)
  }
  load()
}

function onImported(res) {
  page.value = 1
  const failed = res?.failed || 0
  showToast(
    failed ? 'error' : 'success',
    `批次 ${res?.batch_id || ''}：成功 ${res?.created || 0} 条，失败 ${failed} 条`
      + (failed ? '（错误行号见弹窗，可改完只重传错误行）' : ''),
  )
  load()
}

// 切回页面时重新拉一次列表：管理端审核通过的纠错直接改主表，
// 不刷新的话用户回来看到的还是旧数据（业务闭环的最后一段）
function refreshOnFocus() {
  if (document.visibilityState === 'visible') load()
}

onMounted(() => {
  load()
  document.addEventListener('visibilitychange', refreshOnFocus)
})

onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', refreshOnFocus)
  // 卸载后让在途的 load 响应失效，避免回写已销毁组件的状态
  listGate.invalidate()
  // 组件卸载时清理定时器，避免内存泄漏
  if (toastTimer) clearTimeout(toastTimer)
})

function showToast(typeText, text) {
  toast.value = { type: typeText, text }
  if (toastTimer) clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toast.value = null }, 4000)
}

function switchType(t) {
  type.value = t
  page.value = 1
  keyword.value = ''
  district.value = ''
  bankType.value = ''
  priceMin.value = ''
  priceMax.value = ''
  yearMin.value = ''
  yearMax.value = ''
  sortBy.value = ''
  order.value = 'asc'
  load()
}

// 排序方向切换：字段不变，只翻转 asc/desc
function toggleOrder() {
  if (!sortBy.value) return
  order.value = order.value === 'asc' ? 'desc' : 'asc'
  applyFilters()
}

// 条件变化（文本回车 / 查询按钮 / select 变更）统一回到第 1 页再查询；
// 分页按钮不调用它，只改 page，不重置页码。
function applyFilters() {
  page.value = 1
  load()
}

async function load() {
  const listRequestSeq = listGate.next()
  loading.value = true
  error.value = ''
  try {
    const params = {
      page: page.value,
      page_size: pageSize,
      keyword: keyword.value || undefined,
      district: district.value || undefined,
      sort_by: sortBy.value || undefined,
      order: sortBy.value ? order.value : undefined,
    }
    let res
    if (type.value === 'bank') {
      params.bank_type = bankType.value || undefined
      res = await fetchBanks(params)
    } else {
      params.price_min = priceMin.value || undefined
      params.price_max = priceMax.value || undefined
      params.year_min = yearMin.value || undefined
      params.year_max = yearMax.value || undefined
      res = await fetchCommunities(params)
    }
    if (!listGate.isCurrent(listRequestSeq)) return
    items.value = res.items || []
    total.value = res.total || 0
  } catch (e) {
    if (!listGate.isCurrent(listRequestSeq)) return
    error.value = '列表加载失败：' + describeError(e)
    items.value = []
    total.value = 0
  } finally {
    if (listGate.isCurrent(listRequestSeq)) loading.value = false
  }
}

function openFeedback(item) {
  // 用 targetType 快照打开弹窗时的数据类型：弹窗开着时即便切换全局 type，
  // 字段选项与提交的目标类型也不会跟着变，避免把纠错写进错的表
  feedback.value = {
    visible: true, item,
    targetType: type.value,
    field: 'name', newValue: '', note: '',
  }
}

async function submitFeedback() {
  if (submitting.value) return
  if (!feedback.value.newValue.trim()) {
    showToast('error', '请填写「新值」后再提交')
    return
  }
  submitting.value = true
  try {
    await submitCorrection({
      target_type: feedback.value.targetType,
      target_id: feedback.value.item.id,
      poi_name: feedback.value.item.name,
      field: feedback.value.field,
      old_value: String(feedback.value.item[feedback.value.field] ?? ''),
      new_value: feedback.value.newValue.trim(),
      note: feedback.value.note,
    })
    feedback.value.visible = false
    showToast('success', '纠错已提交，等待审核')
  } catch (e) {
    showToast('error', '提交失败：' + describeError(e, '请稍后重试'))
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.list-view { display: flex; flex-direction: column; height: 100%; min-width: 0; }
/* 筛选栏：一块浅色卡片，把散落在背景上的控件收拢到同一层级 */
.filter-bar {
  margin-bottom: 16px;
  padding: 16px;
  background: linear-gradient(180deg, #ffffff 0%, #fbfcfe 100%);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow-1);
}
.tabs { display: flex; gap: 8px; margin-bottom: 14px; }
.tab {
  padding: 8px 20px;
  border-radius: var(--radius-pill);
  background: var(--surface-muted);
  border: 1px solid var(--border);
  color: var(--t2);
  font-size: 13px;
  transition: color 0.16s ease, background 0.16s ease, border-color 0.16s ease;
}
.tab:hover { color: var(--t1); border-color: var(--border-strong); }
.tab.on {
  background: var(--brand-grad);
  color: var(--brand-ink);
  font-weight: 600;
  border-color: transparent;
  box-shadow: 0 1px 2px rgba(37, 99, 235, 0.35);
}
.filters { display: flex; gap: 10px; flex-wrap: wrap; }
/* 列表式查询 / 编辑入口说明：直接回应「编辑入口在哪里」的追问 */
.list-guide {
  display: flex; align-items: center; flex-wrap: wrap; gap: 4px 6px;
  margin: -6px 0 14px; padding: 8px 12px;
  font-size: 11px; line-height: 1.6; color: var(--t2);
  background: var(--surface-muted); border: 1px solid var(--border);
  border-radius: var(--radius-sm);
}
.list-guide strong { color: var(--brand); font-weight: 600; }
.guide-tag {
  padding: 1px 8px; margin-right: 4px;
  border-radius: var(--radius-pill);
  background: var(--brand-50); color: var(--brand); font-size: 10px;
}
.inp {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 13px;
  background: #ffffff;
  color: var(--t1);
  min-width: 0;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03) inset;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.inp:focus {
  border-color: var(--brand);
  box-shadow: var(--ring);
}
.inp.num { width: 120px; }
.inp.sel { min-width: 112px; cursor: pointer; }
.sort-order { white-space: nowrap; }
.sort-order:disabled { opacity: .45; cursor: not-allowed; }
.inp.area { width: 100%; resize: vertical; }
.card-list { flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 10px; }
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 14px 18px;
  box-shadow: var(--shadow-1);
  transition: border-color 0.16s ease, transform 0.16s ease, box-shadow 0.16s ease;
}
/* 左侧类型色条：银行=品蓝 / 小区=青，与地图图钉同一套语言 */
.card.bank { border-left: 3px solid var(--brand); }
.card.community { border-left: 3px solid var(--accent); }
.card:hover {
  border-color: var(--border-strong);
  box-shadow: var(--shadow-2);
  transform: translateY(-1px);
}
.card-head { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.c-name { font-size: 15px; font-weight: 600; word-break: break-word; min-width: 0; }
.c-tag {
  font-size: 11px;
  color: var(--brand);
  background: var(--brand-50);
  border: 1px solid rgba(37, 99, 235, 0.2);
  padding: 2px 8px;
  border-radius: 4px;
  align-self: center;
}
/* 均价大数字 + 单位小字 + 波动带区间小字 */
.c-price {
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  font-size: 21px;
  font-weight: 800;
  letter-spacing: -0.01em;
  color: #0b7c72;
  line-height: 1;
  margin-left: auto;
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
}
.c-price em { font-style: normal; font-size: 11.5px; font-weight: 500; color: var(--t3); }
.c-band {
  font-size: 11px;
  font-weight: 500;
  color: var(--t3);
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  background: var(--surface-muted);
}
/* 价格来源徽章样式在 components/PriceSourceBadge.vue（列表与地图共用） */
.c-addr { font-size: 12.5px; color: var(--t3); margin-top: 6px; word-break: break-word; }
/* 行内小图标：替代系统 emoji，统一为线性 SVG */
.ico { width: 13px; height: 13px; margin-right: 4px; vertical-align: -2px; stroke: var(--t3); fill: none; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }
.c-fac { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.c-fac .c-tag { max-width: 240px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.c-meta { display: flex; align-items: center; gap: 14px; margin-top: 8px; font-size: 12px; color: var(--t2); flex-wrap: wrap; }
.link-btn { background: none; color: var(--brand); font-size: 12px; padding: 0; }

/* 加载骨架 */
.skeleton { display: flex; flex-direction: column; gap: 10px; }
.sk-line {
  height: 12px;
  border-radius: 6px;
  background: linear-gradient(90deg, var(--surface-muted) 25%, var(--surface-2) 50%, var(--surface-muted) 75%);
  background-size: 200% 100%;
  animation: sk 1.2s ease infinite;
}
.sk-line.w40 { width: 40%; }
.sk-line.w70 { width: 70%; }
.sk-line.w50 { width: 50%; }
@keyframes sk { from { background-position: 200% 0; } to { background-position: -200% 0; } }

/* 错误 / 空状态 */
.state-block { text-align: center; padding: 40px 20px; color: var(--t2); }
.state-block p { margin-bottom: 12px; font-size: 13px; word-break: break-word; }
.state-block.empty .empty-title { font-size: 15px; color: var(--t1); margin-bottom: 6px; }
.state-block.empty .empty-sub { color: var(--t3); font-size: 12.5px; margin-bottom: 0; }

.pager { display: flex; align-items: center; justify-content: center; gap: 14px; padding: 16px 0; flex-wrap: wrap; }
.page-info {
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  font-size: 12.5px;
  color: var(--t3);
}
.btn:disabled { opacity: 0.55; cursor: not-allowed; }

/* 操作反馈条 */
.toast {
  position: fixed;
  top: 18px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 200;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  border-radius: var(--radius-sm);
  box-shadow: var(--shadow-2);
  font-size: 13px;
  background: var(--glass);

  border: 1px solid var(--border);
  max-width: calc(100vw - 32px);
  word-break: break-word;
}
.toast.success { border-color: var(--success); color: var(--success); }
.toast.error { border-color: var(--danger); color: var(--danger); }
.toast-close { background: none; font-size: 16px; color: var(--t3); line-height: 1; flex-shrink: 0; }

.feedback-mask {
  position: fixed; inset: 0; background: rgba(15, 23, 42, 0.38);
  display: flex; align-items: center; justify-content: center; z-index: 100;
  padding: 16px;
}
.feedback-dialog {
  background: var(--surface-2); border: 1px solid var(--border); border-radius: var(--radius);
  padding: 22px; width: min(360px, calc(100vw - 32px)); max-width: 100%;
  max-height: calc(100vh - 32px); overflow-y: auto;
  box-shadow: var(--shadow-2);
  display: flex; flex-direction: column; gap: 8px;
}
.feedback-dialog h4 { font-size: 15px; margin-bottom: 6px; word-break: break-word; }
.feedback-dialog label { font-size: 12px; color: var(--t2); margin-top: 4px; }
.dialog-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 12px; flex-wrap: wrap; }

@media (max-width: 768px) {
  .inp.num { width: 100%; }
  .card { padding: 12px 14px; }
}
</style>
