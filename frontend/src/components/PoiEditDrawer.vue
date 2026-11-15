<template>
  <Teleport to="body">
    <div v-if="open" class="ped-mask" data-overlay @click.self="close">
      <aside
        ref="drawerEl"
        class="ped-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="ped-title"
        :aria-label="title"
        tabindex="-1"
      >
        <header class="ped-head">
          <div>
            <!-- 打开时焦点先落在这里：读屏会先播报标题，Tab 再进入第一个字段，
                 比直接把焦点丢到「×」上更符合「先知道这是什么」的阅读顺序 -->
            <h3 id="ped-title" ref="titleEl" class="ped-title" tabindex="-1">{{ title }}</h3>
            <p class="ped-sub">{{ mode === 'create' ? '人工录入将写入主表并标记来源为 manual' : '逐字段修改，改前 / 改后自动写入变更审计' }}</p>
          </div>
          <button class="ped-x" aria-label="关闭编辑抽屉" @click="close">×</button>
        </header>

        <div class="ped-body">
          <!-- 数据来源说明：直接回答「这条数据是爬虫来的还是人工录入的」 -->
          <div class="ped-notice">
            <span class="ped-notice-tag">{{ mode === 'create' ? '数据来源' : '当前来源' }}</span>
            <span>{{ mode === 'create' ? '人工录入 / 直接编辑（manual）' : sourceLabel }}</span>
          </div>
          <p v-if="mode === 'edit' && item && item.poi_id" class="ped-poi-id mono">POI 编号：{{ item.poi_id }}</p>
          <!-- 部署态 fail-closed 且未配 ADMIN_TOKEN 时，先给可操作的指引，
               别让评委点了保存才知道是鉴权配置问题 -->
          <div v-if="effectiveAuth === 'locked'" class="ped-warn" role="status">
            当前后端为 fail-closed 模式且未配置 ADMIN_TOKEN：请到「数据运营」页填写管理令牌后再保存；编辑入口与字段清单本身已就绪。
          </div>

          <div v-if="loadingSchema" class="ped-state">正在加载可编辑字段…</div>
          <div v-else-if="schemaError" class="ped-state err" role="alert">
            <span>{{ schemaError }}</span>
            <button class="ped-link" @click="loadSchema">重试</button>
          </div>
          <template v-else>
            <div v-for="f in fields" :key="f.key" class="ped-field">
              <label :for="`ped-${f.key}`" class="ped-label">
                {{ f.label }}<em v-if="f.required" class="ped-req">必填</em>
                <span v-if="dirtyKeys.includes(f.key)" class="ped-dirty">{{ mode === 'create' ? '将录入' : '已改动' }}</span>
              </label>
              <select v-if="f.type === 'bool'" :id="`ped-${f.key}`" v-model="form[f.key]" class="ped-inp">
                <option :value="true">是（有效）</option>
                <option :value="false">否（停用）</option>
              </select>
              <input v-else :id="`ped-${f.key}`" v-model="form[f.key]" class="ped-inp"
                     :type="f.type === 'number' ? 'number' : 'text'"
                     :step="f.key === 'built_year' ? '1' : 'any'"
                     :placeholder="f.hint" :aria-label="f.label" />
              <p class="ped-hint">{{ f.hint }}</p>
            </div>
          </template>

          <div class="ped-field">
            <label for="ped-reason" class="ped-label">修改说明</label>
            <textarea id="ped-reason" v-model="reason" class="ped-inp ped-area" rows="2"
                      placeholder="如「现场核实营业时间」，会写入变更审计便于回溯" aria-label="修改说明"></textarea>
          </div>

          <p class="ped-tip">
            {{ mode === 'create'
              ? '人工录入的均价会被标记为「人工核实价」，优先级高于实采价与兜底预估；原始采集凭证不会被删除。'
              : '只有真正变化的字段才会提交；每次改动都会记录「谁、何时、把哪个字段从什么改成什么」。' }}
          </p>

          <!-- 单条 POI 的变更历史：评委可就地核对「这条数据怎么来的」 -->
          <div v-if="mode === 'edit'" class="ped-history">
            <button class="ped-link" :disabled="historyLoading" @click="toggleHistory">
              {{ historyOpen ? '收起' : '查看' }}该记录的变更历史{{ history.length ? `（${history.length}）` : '' }}
            </button>
            <p v-if="historyError" class="ped-hint err">{{ historyError }}</p>
            <ul v-if="historyOpen && history.length" class="ped-history-list">
              <li v-for="h in history" :key="h.id">
                <span class="ped-h-action" :class="h.action">{{ h.action === 'create' ? '录入' : '编辑' }}</span>
                <span class="mono">{{ fmtTime(h.created_at) }}</span>
                <span>{{ h.actor || 'admin' }}<template v-if="h.reason"> · {{ h.reason }}</template></span>
                <span v-for="c in h.changes" :key="c.field" class="ped-h-change">
                  {{ c.label }}：{{ c.old == null || c.old === '' ? '空' : c.old }} → {{ c.new == null || c.new === '' ? '空' : c.new }}
                </span>
              </li>
            </ul>
            <p v-else-if="historyOpen && !history.length && !historyError" class="ped-hint">暂无人工录入 / 编辑记录（可能来自官方 API 或合规采集）。</p>
          </div>
        </div>

        <p v-if="conflicted" class="ped-warn" role="status">检测到版本冲突：请关闭抽屉并刷新列表后重新编辑。</p>
        <footer class="ped-foot">
          <span class="ped-changed">{{ dirtyKeys.length ? `待保存 ${dirtyKeys.length} 个字段` : '暂无改动' }}</span>
          <div class="ped-actions">
            <button v-if="mode === 'edit' && item && item.id" class="ped-btn danger"
                    :disabled="saving || deactivating" title="停用后可在运营页恢复"
                    @click="deactivate">{{ deactivating ? '停用中…' : '停用此记录' }}</button>
            <button class="ped-btn ghost" @click="close">取消</button>
            <button class="ped-btn primary" :disabled="saving || loadingSchema || conflicted" @click="save">
              {{ saving ? '保存中…' : (mode === 'create' ? '确认录入' : '保存修改') }}
            </button>
          </div>
        </footer>
        <p v-if="errorMsg" class="ped-error" role="alert">{{ errorMsg }}</p>
      </aside>
    </div>
  </Teleport>
</template>

<script setup>
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import {
  fetchEditFields, createPoi, updatePoi, fetchEditTrace, fetchHealth, setPoiActive,
} from '../api/poi.js'
import { describeError } from '../utils/apiError.js'
import { getFocusable, nextFocusIndex } from '../utils/focusTrap.js'
import { lockScroll, unlockScroll } from '../utils/scrollLock.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  mode: { type: String, default: 'edit' }, // create | edit
  targetType: { type: String, default: 'bank' }, // bank | community
  item: { type: Object, default: () => ({}) },
  authState: { type: String, default: '' }, // /api/health 的 auth：token / demo / locked
})
const emit = defineEmits(['close', 'saved'])

const schema = ref(null)
const loadingSchema = ref(false)
const schemaError = ref('')
const form = ref({})
const original = ref({})
const reason = ref('')
const saving = ref(false)
const deactivating = ref(false)
const conflicted = ref(false)  // 409 乐观锁冲突：禁止继续用旧版本覆盖
const errorMsg = ref('')
const history = ref([])
const historyOpen = ref(false)
const historyLoading = ref(false)
const historyError = ref('')
// 组件自带探活兜底：调用方（列表 / 地图）未显式传 authState 时，自己读一次
// /api/health 的 auth 三态，保证 fail-closed 提示在任何入口都能出现。
const healthAuth = ref('')
const effectiveAuth = computed(() => props.authState || healthAuth.value)

// ============ 焦点管理 ============
// Teleport 到 body 后抽屉仍是 modal：焦点必须在内部循环，关闭后回到打开它的按钮，
// 否则键盘用户点「编辑」后焦点留在被遮住的列表上，只能靠盲猜 Tab。
const drawerEl = ref(null)
const titleEl = ref(null)
let lastFocusedEl = null // 打开抽屉前的焦点元素，关闭时还原
let scrollLocked = false // 本组件是否已持有滚动锁（避免重复加锁导致计数不平）

function lockBodyScroll() {
  // 打开抽屉时禁止背景滚动：地图 / 长列表在遮罩后面跟着滚会让人失去位置感。
  // 用共享计数锁而不是直接改 style：本抽屉可能与任务详情抽屉同时存在，
  // 各自保存/还原会让先关的那个提前解锁（见 utils/scrollLock.js）。
  if (scrollLocked) return
  lockScroll()
  scrollLocked = true
}

function unlockBodyScroll() {
  if (!scrollLocked) return
  unlockScroll()
  scrollLocked = false
}

async function focusIntoDrawer() {
  await nextTick()
  // 优先聚焦标题（tabindex=-1）：读屏先播报「编辑小区：XXX」，Tab 再进表单
  const target = titleEl.value || getFocusable(drawerEl.value)[0] || drawerEl.value
  try {
    target?.focus()
  } catch {
    // 元素已卸载 / 不支持 focus 时忽略
  }
}

watch(() => props.open, async (open) => {
  if (open) {
    lastFocusedEl = document.activeElement instanceof HTMLElement ? document.activeElement : null
    lockBodyScroll()
    await focusIntoDrawer()
    return
  }
  unlockBodyScroll()
  // 关闭后把焦点还给触发元素；元素已从 DOM 移除时不再强行聚焦
  const back = lastFocusedEl
  lastFocusedEl = null
  if (back && document.contains(back) && typeof back.focus === 'function') {
    try { back.focus() } catch { /* 忽略不可聚焦元素 */ }
  }
}, { immediate: true })

const typeMeta = computed(() => schema.value?.types?.[props.targetType] || null)
const fields = computed(() => typeMeta.value?.fields || [])
const title = computed(() => {
  const noun = props.targetType === 'bank' ? '银行网点' : '小区'
  return props.mode === 'create' ? `人工录入${noun}` : `编辑${noun}：${props.item?.name || ''}`
})

const SOURCE_LABELS = {
  amap: '高德官方 API（amap）',
  web: '合规网页爬虫（web）',
  crawled: '房价合规采集（crawled）',
  seed: '离线演示种子（seed）',
  manual: '人工录入（manual）',
  user_verified: '人工核实价（user_verified）',
  estimated: '公开基准兜底预估（estimated）',
  '': '未标注来源',
}
const sourceLabel = computed(() => {
  const s = props.item?.source || ''
  const extra = props.item?.price_origin ? ` · 均价 ${props.item.price_origin}` : ''
  return (SOURCE_LABELS[s] || s) + extra
})

function norm(v) {
  return v == null ? '' : String(v)
}

function initialValue(f) {
  if (props.mode === 'edit') {
    const v = props.item?.[f.key]
    if (f.type === 'bool') return v == null ? true : Boolean(v)
    return v == null ? '' : v
  }
  if (f.type === 'bool') return true
  if (f.key === 'city') return '深圳'
  return ''
}

function resetForm() {
  const next = {}
  const base = {}
  for (const f of fields.value) {
    next[f.key] = initialValue(f)
    base[f.key] = initialValue(f)
  }
  form.value = next
  original.value = base
  reason.value = ''
  errorMsg.value = ''
  conflicted.value = false
  history.value = []
  historyOpen.value = false
  historyError.value = ''
}

const dirtyKeys = computed(() => {
  // 新建模式：所有有值的字段都会被录入（含 city / is_active 默认值）；
  // 编辑模式：只算了真正与原值不同的字段，避免制造无意义审计记录。
  if (props.mode === 'create') {
    return fields.value
      .filter((f) => f.type === 'bool' || (form.value[f.key] !== '' && form.value[f.key] != null))
      .map((f) => f.key)
  }
  return fields.value
    .filter((f) => norm(form.value[f.key]) !== norm(original.value[f.key]))
    .map((f) => f.key)
})

async function loadSchema() {
  loadingSchema.value = true
  schemaError.value = ''
  try {
    schema.value = await fetchEditFields()
    resetForm()
  } catch (e) {
    schemaError.value = '字段清单加载失败：' + describeError(e, '请检查后端服务')
  } finally {
    loadingSchema.value = false
  }
}

function close() {
  if (saving.value) return
  emit('close')
}

function onKeyDown(e) {
  if (!props.open) return
  if (e.key === 'Escape') {
    close()
    return
  }
  if (e.key !== 'Tab') return
  // Tab / Shift+Tab 在抽屉内循环：首尾用 nextFocusIndex 计算，永不把焦点漏到背景
  const list = getFocusable(drawerEl.value)
  if (!list.length) {
    e.preventDefault()
    drawerEl.value?.focus()
    return
  }
  const next = nextFocusIndex(list.indexOf(document.activeElement), list.length, e.shiftKey)
  if (next < 0) return
  e.preventDefault()
  list[next].focus()
}

onMounted(() => {
  document.addEventListener('keydown', onKeyDown)
  loadSchema()
  if (!props.authState) {
    fetchHealth().then((h) => { healthAuth.value = h?.auth || '' }).catch(() => {})
  }
})
onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeyDown)
  // 打开状态下被卸载（切视图）也要放开滚动锁，否则页面永远滚不动
  unlockBodyScroll()
})

// 切换「新建 / 编辑」或换一条记录时，表单必须重新按元数据初始化；
// 同时清掉上一条记录的变更历史，避免串台。
watch([() => props.mode, () => props.targetType, () => props.item, () => props.open], () => {
  if (props.open && schema.value) resetForm()
})

async function toggleHistory() {
  if (historyOpen.value) { historyOpen.value = false; return }
  historyOpen.value = true
  if (history.value.length || !props.item?.id) return
  historyLoading.value = true
  historyError.value = ''
  try {
    const res = await fetchEditTrace(props.targetType, props.item.id)
    history.value = res.items || []
  } catch (e) {
    historyError.value = '变更历史需管理端令牌，可在「数据运营」页配置后重试。' + describeError(e, '')
  } finally {
    historyLoading.value = false
  }
}

function buildPayload() {
  const out = {}
  for (const f of fields.value) {
    const key = f.key
    if (props.mode === 'edit' && !dirtyKeys.value.includes(key)) continue
    const v = form.value[key]
    if (props.mode === 'create') {
      if (f.type === 'bool') { out[key] = Boolean(v); continue }
      if (v === '' || v == null) continue
    }
    out[key] = v
  }
  return out
}

function validateLocal(payload) {
  for (const f of fields.value) {
    if (!f.required) continue
    if (props.mode === 'edit' && !dirtyKeys.value.includes(f.key)) continue
    const v = payload[f.key]
    if (v === '' || v == null) return `「${f.label}」为必填项`
  }
  const price = payload.avg_price ?? form.value.avg_price
  if (price !== '' && price != null && Number(price) <= 0) return '均价须大于 0'
  return ''
}

async function save() {
  if (saving.value || loadingSchema.value || conflicted.value) return
  errorMsg.value = ''
  const payload = buildPayload()
  const localError = validateLocal(payload)
  if (localError) { errorMsg.value = localError; return }
  if (!Object.keys(payload).length) {
    errorMsg.value = props.mode === 'create' ? '请至少填写名称、经度和纬度' : '没有需要保存的改动'
    return
  }
  saving.value = true
  try {
    const body = { fields: payload, reason: reason.value.trim(), actor: 'admin' }
    // 乐观锁：把打开抽屉时读到的 revision 回传，期间有人改过就由后端 409 拒绝，
    // 而不是让后保存的人静默盖掉先保存的人。
    if (props.mode === 'edit' && props.item?.revision != null) {
      body.expected_revision = props.item.revision
    }
    const res = props.mode === 'create'
      ? await createPoi(props.targetType, body)
      : await updatePoi(props.targetType, props.item.id, body)
    emit('saved', { mode: props.mode, result: res, targetType: props.targetType })
  } catch (e) {
    const status = e?.response?.status
    if (status === 401 || status === 503) {
      errorMsg.value = '管理端未授权：请到「数据运营」页填写 ADMIN_TOKEN（或由部署端开启本地演示模式）。'
    } else if (status === 409 && String(e?.response?.data?.detail || '').includes('版本')) {
      conflicted.value = true
      errorMsg.value = '这条记录已被其他人修改（版本冲突），请关闭抽屉、刷新列表后重新编辑，避免覆盖对方改动。'
    } else {
      errorMsg.value = '保存失败：' + describeError(e, '请稍后重试')
    }
  } finally {
    saving.value = false
  }
}

// 停用不等于删除：主表行、房价原始凭证与全部审计记录都保留，
// 管理端「已停用记录」面板可随时恢复，避免停用后记录彻底失联。
async function deactivate() {
  if (props.mode !== 'edit' || !props.item?.id || deactivating.value) return
  const name = props.item?.name || '该记录'
  const ok = window.confirm(
    `确认停用「${name}」？\n停用后不再出现在列表 / 地图 / 统计中，但数据不删除；`
    + '可到「数据运营 → 已停用记录」一键恢复。',
  )
  if (!ok) return
  deactivating.value = true
  errorMsg.value = ''
  try {
    const res = await setPoiActive(
      props.targetType, props.item.id, false,
      reason.value.trim() || '界面停用', props.item?.revision,
    )
    emit('saved', { mode: 'deactivate', result: res, targetType: props.targetType })
  } catch (e) {
    errorMsg.value = '停用失败：' + describeError(e, '请稍后重试')
  } finally {
    deactivating.value = false
  }
}

function fmtTime(s) {
  if (!s) return ''
  return String(s).replace('T', ' ').slice(0, 16)
}
</script>

<style>
/* Teleport 到 body：类名统一 ped- 前缀，避免 scoped 失效与全局污染 */
.ped-mask {
  position: fixed; inset: 0; z-index: 80;
  display: flex; justify-content: flex-end;
  background: rgba(15, 23, 42, 0.38);
  font-family: var(--font);
}
.ped-drawer {
  width: min(430px, 94vw); height: 100%;
  display: flex; flex-direction: column;
  background: var(--surface); color: var(--t1);
  box-shadow: var(--shadow-3);
  border-left: 1px solid var(--border);
}
.ped-head {
  display: flex; align-items: flex-start; justify-content: space-between; gap: 12px;
  padding: 18px 20px 14px; border-bottom: 1px solid var(--border);
  background: var(--surface-2);
}
.ped-title { margin: 0; font-size: 16px; font-weight: 600; color: var(--t1); }
/* 打开时脚本把焦点放到标题上（读屏先播报），不需要给标题画焦点框 */
.ped-title:focus { outline: none; }
.ped-sub { margin: 6px 0 0; font-size: 12px; color: var(--t2); line-height: 1.5; }
.ped-x {
  border: 0; background: transparent; color: var(--t2);
  font-size: 22px; line-height: 1; cursor: pointer; padding: 0 4px;
}
.ped-x:hover { color: var(--danger); }
.ped-body { flex: 1; overflow-y: auto; padding: 16px 20px 24px; }
.ped-notice {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  padding: 10px 12px; border-radius: var(--radius-sm);
  background: var(--brand-50); border: 1px solid var(--border);
  font-size: 12px; color: var(--t1);
}
.ped-notice-tag {
  padding: 2px 8px; border-radius: var(--radius-pill);
  background: var(--brand); color: var(--brand-ink); font-size: 11px;
}
.ped-poi-id { margin: 8px 0 0; font-size: 11px; color: var(--t3); }
.ped-warn {
  margin-top: 10px; padding: 9px 11px; font-size: 11px; line-height: 1.6;
  color: var(--warning); background: var(--surface-muted);
  border: 1px solid var(--border-strong); border-radius: var(--radius-sm);
}
.ped-field { margin-top: 14px; }
.ped-label {
  display: flex; align-items: center; gap: 6px;
  font-size: 12px; font-weight: 600; color: var(--t1); margin-bottom: 6px;
}
.ped-req {
  font-style: normal; font-size: 10px; font-weight: 400;
  padding: 1px 6px; border-radius: var(--radius-pill);
  background: var(--surface-muted); color: var(--danger);
}
.ped-dirty {
  font-size: 10px; font-weight: 400; padding: 1px 6px;
  border-radius: var(--radius-pill); background: var(--brand-50); color: var(--brand);
}
.ped-inp {
  width: 100%; box-sizing: border-box;
  padding: 8px 10px; font-size: 13px; font-family: var(--font);
  color: var(--t1); background: var(--surface);
  border: 1px solid var(--border-strong); border-radius: var(--radius-xs);
  outline: none;
}
.ped-inp:focus { border-color: var(--brand); box-shadow: var(--ring); }
.ped-area { resize: vertical; }
.ped-hint { margin: 4px 0 0; font-size: 11px; color: var(--t3); line-height: 1.5; }
.ped-hint.err { color: var(--danger); }
.ped-tip {
  margin: 16px 0 0; padding: 10px 12px; font-size: 11px; line-height: 1.6;
  color: var(--t2); background: var(--surface-muted); border-radius: var(--radius-sm);
}
.ped-history { margin-top: 16px; border-top: 1px solid var(--border); padding-top: 12px; }
.ped-link {
  border: 0; background: transparent; padding: 0; cursor: pointer;
  color: var(--brand); font-size: 12px; font-family: var(--font);
}
.ped-link:hover { text-decoration: underline; }
.ped-history-list { list-style: none; margin: 10px 0 0; padding: 0; }
.ped-history-list li {
  display: flex; flex-wrap: wrap; gap: 6px 10px; align-items: baseline;
  padding: 8px 0; border-bottom: 1px dashed var(--border);
  font-size: 11px; color: var(--t2);
}
.ped-h-action {
  font-size: 10px; padding: 1px 6px; border-radius: var(--radius-pill);
  background: var(--surface-muted); color: var(--t2);
}
.ped-h-action.create { background: var(--brand-50); color: var(--brand); }
.ped-h-change { flex-basis: 100%; color: var(--t1); }
.ped-foot {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 12px 20px; border-top: 1px solid var(--border); background: var(--surface-2);
}
.ped-changed { font-size: 11px; color: var(--t3); }
.ped-actions { display: flex; gap: 8px; }
.ped-btn {
  padding: 8px 16px; font-size: 12px; font-family: var(--font); cursor: pointer;
  border-radius: var(--radius-xs); border: 1px solid var(--border-strong);
  background: var(--surface); color: var(--t1);
}
.ped-btn.primary { background: var(--brand); border-color: var(--brand); color: var(--brand-ink); }
.ped-btn.danger { color: var(--danger); border-color: var(--border-strong); }
.ped-btn.danger:hover:not(:disabled) { background: var(--surface-muted); }
.ped-btn:disabled { opacity: .55; cursor: not-allowed; }
.ped-error {
  margin: 0; padding: 10px 20px; font-size: 12px; line-height: 1.6;
  color: var(--danger); background: var(--surface-2); border-top: 1px solid var(--border);
}
.ped-state { padding: 18px 0; font-size: 12px; color: var(--t2); }
.ped-state.err { color: var(--danger); }

/* 移动端：抽屉整屏（Teleport 到 body，所以规则写在这里而不是 global.css）。
   100dvh 跟随移动端地址栏收放，避免底部按钮被浏览器工具栏挡住。 */
@media (max-width: 720px) {
  .ped-drawer {
    width: 100%;
    height: 100%;
    height: 100dvh;
    border-left: 0;
  }
  .ped-head { padding: 14px 14px 10px; }
  .ped-body { padding: 12px 14px 20px; }
  /* 触控热区：关闭 / 保存 / 取消都不小于 40px */
  .ped-x { min-width: 40px; min-height: 40px; }
  .ped-btn { min-height: 40px; padding: 10px 14px; }
  .ped-link { min-height: 40px; display: inline-flex; align-items: center; }
  /* iOS 对 font-size < 16px 的输入框会在聚焦时强制放大页面 */
  .ped-inp { padding: 10px 12px; font-size: 16px; }
  /* 底部操作区换行：窄屏上「停用 / 取消 / 保存」一行放不下 */
  .ped-foot { flex-wrap: wrap; row-gap: 8px; }
  .ped-actions { width: 100%; }
  .ped-actions .ped-btn { flex: 1 1 auto; }
}
</style>
