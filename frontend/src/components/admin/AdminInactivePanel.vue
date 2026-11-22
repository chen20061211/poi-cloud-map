<template>
  <div class="panel">
    <div class="panel-title-row">
      <h4>已停用记录（可恢复）</h4>
      <button class="btn btn-ghost" :disabled="inactiveLoading" title="重新加载已停用记录" @click="reload">刷新</button>
    </div>
    <p class="hint">
      在「列表查询」编辑抽屉里点「停用此记录」后，该行不再出现在列表 / 地图 / 统计与导出中，但不会被删除；这里可逐条恢复，避免停用后记录失联。
    </p>
    <div v-if="inactiveRows.length" class="inactive-list" role="list" aria-label="已停用记录">
      <div v-for="row in inactiveRows" :key="`${row.target_type}-${row.id}`" class="inactive-row" role="listitem">
        <span class="i-type">{{ row.target_type === 'bank' ? '银行网点' : '小区' }}</span>
        <span class="i-name">{{ row.name }}</span>
        <span class="i-district">{{ row.district || '—' }}</span>
        <span class="v-time">{{ fmtTime(row.updated_at) }}</span>
        <button
          class="btn btn-ghost"
          :disabled="restoringId === row.target_type + '-' + row.id"
          :title="`恢复「${row.name}」到列表与地图`"
          @click="restore(row)"
        >
          {{ restoringId === row.target_type + '-' + row.id ? '恢复中…' : '恢复' }}
        </button>
      </div>
    </div>
    <p v-if="inactiveLoading" class="state-line" role="status">正在加载已停用记录…</p>
    <div v-else-if="inactiveError" class="state-line err" role="alert">
      <span>{{ inactiveError }}</span>
      <button class="btn btn-ghost" title="重新加载已停用记录" @click="reload">重试</button>
    </div>
    <p v-else-if="!inactiveRows.length" class="state-line empty">
      暂无已停用记录：在「列表查询」编辑抽屉里点「停用此记录」后，可在这里逐条恢复。
    </p>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { fetchInactive, setPoiActive } from '../../api/poi.js'
import { useToast } from '../../composables/useToast.js'
import { adminErrText, fmtTime } from '../../utils/adminFormat.js'

const emit = defineEmits(['restored'])
const { success: toastSuccess, error: toastError } = useToast()

const inactiveRows = ref([])
const inactiveLoading = ref(false)
const inactiveError = ref('')
const restoringId = ref(null)

async function reload() {
  inactiveLoading.value = true
  inactiveError.value = ''
  try {
    const res = await fetchInactive({ limit: 100 })
    inactiveRows.value = res.items || []
  } catch (e) {
    inactiveError.value = adminErrText(e, '已停用记录加载失败')
    inactiveRows.value = []
  } finally {
    inactiveLoading.value = false
  }
}

async function restore(row) {
  const key = `${row.target_type}-${row.id}`
  if (restoringId.value != null) return
  restoringId.value = key
  try {
    await setPoiActive(row.target_type, row.id, true, '运营页恢复', row.revision)
    toastSuccess(`已恢复「${row.name}」，列表与地图已同步`)
    await reload()
    emit('restored')
  } catch (e) {
    toastError(adminErrText(e, '恢复失败'))
  } finally {
    restoringId.value = null
  }
}

onMounted(reload)
defineExpose({ reload })
</script>

<style scoped>
.panel-title-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.panel-title-row h4 { margin-bottom: 0; }
.hint { font-size: 12px; color: var(--t3); margin-top: 10px; }
.inactive-list { display: flex; flex-direction: column; gap: 8px; margin-top: 12px; }
.inactive-row {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  padding: 9px 12px; background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-sm); font-size: 12px;
}
.i-type { padding: 2px 8px; border-radius: var(--radius-pill); font-size: 11px; background: var(--surface-2); color: var(--t3); }
.i-name { font-weight: 600; color: var(--t1); }
.i-district { color: var(--t3); }
.v-time { margin-left: auto; color: var(--t3); font-family: var(--mono); font-variant-numeric: tabular-nums; }
.state-line { margin-top: 12px; font-size: 12.5px; color: var(--t3); word-break: break-word; }
.state-line.err { color: var(--danger); display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.state-line.empty { text-align: center; padding: 18px; }
.btn:disabled { opacity: 0.55; cursor: not-allowed; }
</style>
