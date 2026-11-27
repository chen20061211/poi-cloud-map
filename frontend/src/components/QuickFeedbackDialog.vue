<template>
  <Teleport to="body">
    <div
      v-if="open"
      class="qf-mask"
      data-overlay
      role="dialog"
      aria-modal="true"
      aria-label="补充网点或反馈纠错"
      @click.self="close"
    >
      <div class="qf-card">
        <header class="qf-head">
          <div>
            <h3>反馈与补充</h3>
            <p>提交后立刻生成回执编号，无需登录即可随时查询审核进度。</p>
          </div>
          <button type="button" class="qf-close" aria-label="关闭" @click="close">×</button>
        </header>

        <div class="qf-tabs" role="tablist" aria-label="反馈模式切换">
          <button
            type="button"
            class="qf-tab"
            :class="{ on: mode === 'submit' }"
            role="tab"
            :aria-selected="mode === 'submit'"
            @click="mode = 'submit'"
          >
            提交新补充
          </button>
          <button
            type="button"
            class="qf-tab"
            :class="{ on: mode === 'receipts' }"
            role="tab"
            :aria-selected="mode === 'receipts'"
            @click="openReceipts"
          >
            我的回执<template v-if="receipts.length"> ({{ receipts.length }})</template>
          </button>
        </div>

        <!-- 刚提交成功的回执条 -->
        <div v-if="lastReceipt && mode === 'submit'" class="qf-receipt-ok" role="status">
          <div>
            <strong>提交成功 · 回执编号 #{{ lastReceipt.id }}</strong>
            <span class="qf-badge" :class="lastReceipt.status">{{ statusLabel(lastReceipt.status) }}</span>
          </div>
          <p>
            {{ lastReceipt.poi_name }}
            <template v-if="lastReceipt.deduplicated">（与已有待审记录合并，复用原编号）</template>
          </p>
          <button type="button" class="link-btn" @click="openReceipts">查看全部回执与审核进度 →</button>
        </div>

        <form v-if="mode === 'submit'" class="qf-form" @submit.prevent="submit">
          <div class="qf-type-row" role="group" aria-label="补充类别">
            <button
              type="button"
              class="type-chip"
              :class="{ on: targetType === 'new_bank' }"
              @click="targetType = 'new_bank'"
            >
              补充新银行网点
            </button>
            <button
              type="button"
              class="type-chip"
              :class="{ on: targetType === 'new_community' }"
              @click="targetType = 'new_community'"
            >
              补充新小区
            </button>
          </div>

          <label class="qf-field">
            <span>{{ targetType === 'new_bank' ? '银行网点名称' : '小区名称' }} *</span>
            <input
              v-model="poiName"
              class="inp"
              maxlength="200"
              :placeholder="targetType === 'new_bank' ? '如：招商银行（深圳高新园支行）' : '如：万科云城（一期）'"
              required
            />
          </label>

          <label class="qf-field">
            <span>所在区县（可选）</span>
            <select v-model="district" class="inp">
              <option value="">不确定 / 暂不选择</option>
              <option v-for="d in DISTRICTS" :key="d" :value="d">{{ d }}</option>
            </select>
          </label>

          <label class="qf-field">
            <span>补充说明（可选）</span>
            <textarea
              v-model="note"
              class="inp area"
              rows="2"
              maxlength="400"
              placeholder="可填写大概地址、周边地标或参考均价，方便审核人员核实"
            ></textarea>
          </label>

          <div class="qf-tip">
            提交后进入审核队列并生成<strong>回执编号</strong>；审核通过即自动补全真实坐标并上线。如需修改已有记录字段，可在列表页点「纠错 / 补充」。
          </div>

          <footer class="qf-foot">
            <button type="button" class="link-btn" @click="gotoList">去列表页纠错已有记录 →</button>
            <div class="qf-actions">
              <button type="button" class="btn btn-ghost" @click="close">取消</button>
              <button type="submit" class="btn btn-primary" :disabled="submitting || !poiName.trim()">
                {{ submitting ? '提交中…' : '提交反馈' }}
              </button>
            </div>
          </footer>
        </form>

        <!-- 回执查询与进度跟踪 -->
        <div v-else class="qf-receipts">
          <div class="qf-lookup">
            <input
              v-model="lookupId"
              class="inp"
              type="number"
              min="1"
              placeholder="输入回执编号（如 12）查询审核状态"
              @keyup.enter="queryById"
            />
            <button type="button" class="btn btn-primary" :disabled="checking || !String(lookupId).trim()" @click="queryById">
              {{ checking ? '查询中…' : '查询' }}
            </button>
          </div>

          <div v-if="lookupResult" class="qf-receipt-row highlight">
            <div class="qr-top">
              <strong class="mono">#{{ lookupResult.id }}</strong>
              <span class="qr-name">{{ lookupResult.poi_name }}</span>
              <span class="qf-badge" :class="lookupResult.status">{{ statusLabel(lookupResult.status) }}</span>
            </div>
          </div>

          <div v-if="receipts.length" class="qf-receipt-list">
            <div class="qr-list-head">
              <span>本机近期提交（{{ receipts.length }}）</span>
              <button type="button" class="link-btn" :disabled="checking" @click="refreshAllReceipts">
                {{ checking ? '刷新中…' : '刷新全部状态' }}
              </button>
            </div>
            <div v-for="r in receipts" :key="r.id" class="qf-receipt-row">
              <div class="qr-top">
                <strong class="mono">#{{ r.id }}</strong>
                <span class="qr-name">{{ r.poi_name }}</span>
                <span class="qf-badge" :class="r.status">{{ statusLabel(r.status) }}</span>
              </div>
            </div>
          </div>
          <p v-else class="qf-empty">本机暂无提交记录；可在上方输入回执编号查询进度，或切回「提交新补充」。</p>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { ref, watch, onBeforeUnmount } from 'vue'
import { submitCorrection, fetchCorrectionStatus } from '../api/poi.js'
import { useToast } from '../composables/useToast.js'
import { useCity } from '../composables/useCity.js'
import { describeError } from '../utils/apiError.js'
import { lockScroll, unlockScroll } from '../utils/scrollLock.js'

const RECEIPTS_KEY = 'poiYuntuMyFeedbacks:v1'

function loadReceipts() {
  try {
    if (typeof localStorage === 'undefined') return []
    const raw = localStorage.getItem(RECEIPTS_KEY)
    const arr = raw ? JSON.parse(raw) : []
    return Array.isArray(arr) ? arr.filter((x) => x && x.id) : []
  } catch {
    return []
  }
}

function saveReceipts(list) {
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem(RECEIPTS_KEY, JSON.stringify(list))
    }
  } catch { /* ignore */ }
}

const props = defineProps({
  open: { type: Boolean, default: false },
})
const emit = defineEmits(['close', 'goto-list'])

const { currentDistricts: DISTRICTS } = useCity()
const { success: toastSuccess, error: toastError } = useToast()

const mode = ref('submit')
const targetType = ref('new_bank')
const poiName = ref('')
const district = ref('')
const note = ref('')
const submitting = ref(false)
const lastReceipt = ref(null)
const receipts = ref(loadReceipts())
const lookupId = ref('')
const lookupResult = ref(null)
const checking = ref(false)

function statusLabel(s) {
  return { pending: '待审核', approved: '已采纳', rejected: '已驳回' }[s] || s || '待审核'
}

function close() {
  if (submitting.value) return
  emit('close')
}

function gotoList() {
  emit('close')
  emit('goto-list')
}

function upsertReceipt(entry) {
  receipts.value = [entry, ...receipts.value.filter((x) => x.id !== entry.id)].slice(0, 10)
  saveReceipts(receipts.value)
}

async function submit() {
  const name = poiName.value.trim()
  if (!name || submitting.value) return
  submitting.value = true
  try {
    const fullNote = [district.value ? `区县：${district.value}` : '', note.value.trim()]
      .filter(Boolean)
      .join('；')
    const res = await submitCorrection({
      target_type: targetType.value,
      poi_name: name,
      new_value: name,
      note: fullNote,
    })
    const entry = {
      id: res.id,
      poi_name: name,
      target_type: targetType.value,
      status: res.status || 'pending',
      deduplicated: !!res.deduplicated,
    }
    lastReceipt.value = entry
    upsertReceipt(entry)
    toastSuccess(`已提交，回执编号 #${res.id}（可在「我的回执」随时查进度）`)
    poiName.value = ''
    district.value = ''
    note.value = ''
  } catch (e) {
    toastError('提交失败：' + describeError(e, '请稍后重试'))
  } finally {
    submitting.value = false
  }
}

async function openReceipts() {
  mode.value = 'receipts'
  if (receipts.value.length) await refreshAllReceipts()
}

async function refreshAllReceipts() {
  if (checking.value || !receipts.value.length) return
  checking.value = true
  try {
    const updated = await Promise.all(
      receipts.value.map(async (r) => {
        try {
          const res = await fetchCorrectionStatus(r.id)
          return { ...r, status: res.status || r.status, poi_name: res.poi_name || r.poi_name }
        } catch {
          return r
        }
      }),
    )
    receipts.value = updated
    saveReceipts(updated)
  } finally {
    checking.value = false
  }
}

async function queryById() {
  const id = Number(lookupId.value)
  if (!Number.isInteger(id) || id <= 0 || checking.value) return
  checking.value = true
  lookupResult.value = null
  try {
    const res = await fetchCorrectionStatus(id)
    lookupResult.value = res
    upsertReceipt({ id: res.id, poi_name: res.poi_name, target_type: res.target_type, status: res.status })
  } catch (e) {
    toastError('查询失败：' + describeError(e, '未找到该回执编号'))
  } finally {
    checking.value = false
  }
}

function onKeyDown(e) {
  if (e.key === 'Escape' && props.open) {
    e.stopPropagation()
    close()
  }
}

let locked = false
function setLocked(on) {
  if (on && !locked) {
    lockScroll()
    locked = true
  } else if (!on && locked) {
    unlockScroll()
    locked = false
  }
}

watch(
  () => props.open,
  (isOpen) => {
    setLocked(isOpen)
    if (isOpen) document.addEventListener('keydown', onKeyDown, true)
    else document.removeEventListener('keydown', onKeyDown, true)
  },
)

onBeforeUnmount(() => {
  setLocked(false)
  document.removeEventListener('keydown', onKeyDown, true)
})
</script>

<style scoped>
.qf-mask {
  position: fixed;
  inset: 0;
  z-index: 90;
  background: rgba(15, 23, 42, 0.38);
  display: grid;
  place-items: center;
  padding: 16px;
}
.qf-card {
  width: min(500px, 100%);
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 16px;
  box-shadow: 0 20px 50px rgba(15, 23, 42, 0.22);
  padding: 20px;
}
.qf-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}
.qf-head h3 { font-size: 16px; font-weight: 700; color: var(--t1); }
.qf-head p { font-size: 12px; color: var(--t3); margin-top: 3px; }
.qf-close {
  width: 28px; height: 28px; border-radius: 8px;
  background: var(--surface-muted); color: var(--t2); font-size: 18px; line-height: 1;
}
.qf-close:hover { background: var(--border); color: var(--t1); }

.qf-tabs {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
  padding: 4px;
  border-radius: 10px;
  background: var(--surface-muted);
  border: 1px solid var(--border);
  margin-bottom: 14px;
}
.qf-tab {
  padding: 8px 12px; border-radius: 7px; font-size: 13px; font-weight: 500;
  color: var(--t2); background: transparent; transition: all 0.16s ease;
}
.qf-tab.on {
  background: var(--surface); color: var(--brand); font-weight: 600;
  box-shadow: 0 1px 4px rgba(15, 23, 42, 0.08);
}

.qf-receipt-ok {
  margin-bottom: 12px;
  padding: 10px 12px;
  border-radius: 10px;
  background: rgba(22, 163, 74, 0.08);
  border: 1px solid rgba(22, 163, 74, 0.24);
  font-size: 12.5px;
  color: var(--t1);
}
.qf-receipt-ok > div { display: flex; align-items: center; gap: 8px; }
.qf-receipt-ok p { margin: 4px 0 6px; color: var(--t2); font-size: 12px; }

.qf-type-row { display: flex; gap: 8px; }
.type-chip {
  flex: 1; padding: 7px 10px; border-radius: 8px; font-size: 12.5px;
  border: 1px solid var(--border); background: var(--surface-muted); color: var(--t2);
}
.type-chip.on {
  border-color: var(--brand); background: var(--brand-50); color: var(--brand); font-weight: 600;
}

.qf-form { display: flex; flex-direction: column; gap: 12px; }
.qf-field { display: flex; flex-direction: column; gap: 5px; }
.qf-field span { font-size: 12px; font-weight: 600; color: var(--t2); }
.inp {
  width: 100%; box-sizing: border-box; padding: 9px 12px;
  border: 1px solid var(--border); border-radius: var(--radius-sm);
  font-size: 13px; color: var(--t1); background: var(--surface);
}
.inp:focus { border-color: var(--brand); outline: none; box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12); }
.area { resize: vertical; font-family: inherit; }
.qf-tip {
  font-size: 12px; line-height: 1.55; color: var(--t2);
  background: rgba(37, 99, 235, 0.05); border: 1px solid rgba(37, 99, 235, 0.14);
  border-radius: 10px; padding: 9px 12px;
}
.qf-foot {
  display: flex; align-items: center; justify-content: space-between;
  gap: 10px; margin-top: 4px; flex-wrap: wrap;
}
.qf-actions { display: flex; gap: 8px; }
.link-btn { background: transparent; color: var(--brand); font-size: 12px; font-weight: 500; padding: 4px 0; }
.link-btn:hover { text-decoration: underline; }

.qf-receipts { display: flex; flex-direction: column; gap: 12px; }
.qf-lookup { display: flex; gap: 8px; }
.qf-lookup .inp { flex: 1; }
.qr-list-head {
  display: flex; justify-content: space-between; align-items: center;
  font-size: 12px; color: var(--t3); margin-bottom: 6px;
}
.qf-receipt-list { display: flex; flex-direction: column; gap: 6px; max-height: 220px; overflow-y: auto; }
.qf-receipt-row {
  padding: 8px 10px; border-radius: 8px;
  background: var(--surface-muted); border: 1px solid var(--border);
  font-size: 12.5px;
}
.qf-receipt-row.highlight { border-color: var(--brand); background: var(--brand-50); }
.qr-top { display: flex; align-items: center; gap: 8px; }
.qr-name { flex: 1; color: var(--t1); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.qf-badge {
  padding: 1px 7px; border-radius: 999px; font-size: 11px; font-weight: 600; white-space: nowrap;
}
.qf-badge.pending { background: rgba(245, 158, 11, 0.14); color: #b45309; }
.qf-badge.approved { background: rgba(22, 163, 74, 0.14); color: #15803d; }
.qf-badge.rejected { background: rgba(220, 38, 38, 0.12); color: var(--danger); }
.qf-empty { text-align: center; color: var(--t3); font-size: 12.5px; padding: 18px 8px; }
</style>
