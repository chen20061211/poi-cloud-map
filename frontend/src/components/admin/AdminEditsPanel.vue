<template>
  <div class="panel">
    <div class="panel-title-row">
      <h4>人工录入 / 直接编辑记录</h4>
      <div class="panel-title-actions">
        <button class="btn btn-ghost" :disabled="exportingEdits" title="导出字段级变更审计 CSV（含操作者与改前改后）" @click="exportEdits">
          {{ exportingEdits ? '导出中…' : '导出变更记录 CSV' }}
        </button>
        <button class="btn btn-ghost" :disabled="editLoading" title="重新加载变更记录" @click="reload">刷新</button>
      </div>
    </div>
    <p class="hint">
      「列表查询」页的每条记录都可人工录入或直接编辑。这里按时间倒序列出逐字段改动（改前 → 改后）、操作者与说明；合规采集的原始价格凭证另见「房价采集」控制台。
    </p>
    <div v-if="editLogs.length" class="edit-log" role="list" aria-label="人工录入与编辑记录">
      <div v-for="e in editLogs" :key="e.id" class="edit-row" role="listitem">
        <div class="edit-row-head">
          <span class="e-action" :class="e.action">{{ e.action === 'create' ? '人工录入' : '直接编辑' }}</span>
          <span class="e-type">{{ e.target_type === 'bank' ? '银行网点' : '小区' }}</span>
          <span class="e-name">{{ e.poi_name }}</span>
          <span class="e-actor">{{ e.actor || 'admin' }}</span>
          <span class="v-time">{{ fmtTime(e.created_at) }}</span>
        </div>
        <div class="e-changes">
          <span v-for="(c, i) in e.changes" :key="i" class="e-change">
            {{ c.label }}：<em>{{ c.old == null || c.old === '' ? '空' : c.old }}</em> → <b>{{ c.new == null || c.new === '' ? '空' : c.new }}</b>
          </span>
        </div>
        <p v-if="e.reason" class="e-reason">说明：{{ e.reason }}</p>
      </div>
    </div>
    <p v-if="editLoading" class="state-line" role="status">正在加载变更记录…</p>
    <div v-else-if="editError" class="state-line err" role="alert">
      <span>{{ editError }}</span>
      <button class="btn btn-ghost" title="重新加载变更记录" @click="reload">重试</button>
    </div>
    <p v-else-if="!editLogs.length" class="state-line empty">暂无人工录入 / 编辑记录，可到「列表查询」页试一次</p>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { downloadEditsCsv, fetchEdits } from '../../api/poi.js'
import { useToast } from '../../composables/useToast.js'
import { adminErrText, fmtTime } from '../../utils/adminFormat.js'

const { success: toastSuccess, error: toastError } = useToast()

const editLogs = ref([])
const editLoading = ref(false)
const editError = ref('')
const exportingEdits = ref(false)

async function reload() {
  editLoading.value = true
  editError.value = ''
  try {
    const res = await fetchEdits({ limit: 20 })
    editLogs.value = res.items || []
  } catch (e) {
    editError.value = adminErrText(e, '变更记录加载失败')
    editLogs.value = []
  } finally {
    editLoading.value = false
  }
}

async function exportEdits() {
  if (exportingEdits.value) return
  exportingEdits.value = true
  try {
    await downloadEditsCsv({})
    toastSuccess('字段级变更记录 CSV 已导出')
  } catch (e) {
    toastError(adminErrText(e, '导出失败'))
  } finally {
    exportingEdits.value = false
  }
}

onMounted(reload)
defineExpose({ reload })
</script>

<style scoped>
.panel-title-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.panel-title-row h4 { margin-bottom: 0; }
.panel-title-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.hint { font-size: 12px; color: var(--t3); margin-top: 10px; }
.edit-log { display: flex; flex-direction: column; gap: 8px; margin-top: 12px; }
.edit-row {
  padding: 10px 12px; background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-sm); font-size: 12px;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.edit-row:hover { border-color: var(--border-strong); box-shadow: var(--shadow-1); }
.edit-row-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.e-action { padding: 2px 8px; border-radius: var(--radius-pill); font-size: 11px; background: var(--brand-50); color: var(--brand); }
.e-action.update { background: var(--accent-50); color: var(--accent); }
.e-type { color: var(--t3); }
.e-name { font-weight: 600; color: var(--t1); }
.e-actor { color: var(--t2); }
.v-time { margin-left: auto; color: var(--t3); font-family: var(--mono); font-variant-numeric: tabular-nums; }
.e-changes { display: flex; flex-wrap: wrap; gap: 6px 8px; margin-top: 8px; }
.e-change { padding: 3px 8px; border-radius: var(--radius-xs); background: var(--surface-muted); color: var(--t2); font-size: 11px; }
.e-change em { font-style: normal; color: var(--t3); text-decoration: line-through; }
.e-change b { font-weight: 600; color: var(--brand); }
.e-reason { margin: 8px 0 0; font-size: 11px; color: var(--t3); }
.state-line { margin-top: 12px; font-size: 12.5px; color: var(--t3); word-break: break-word; }
.state-line.err { color: var(--danger); display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.state-line.empty { text-align: center; padding: 18px; }
.btn:disabled { opacity: 0.55; cursor: not-allowed; }
</style>
