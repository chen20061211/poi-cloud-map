<template>
  <div class="panel">
    <h4>数据版本记录</h4>
    <div v-if="versions.length" class="version-list" role="list" aria-label="数据版本记录">
      <div v-for="v in versions" :key="v.id" class="version-row" role="listitem">
        <span class="v-src" :class="v.source">{{ sourceText(v.source) }}</span>
        <span class="v-cat">{{ categoryText(v.category) }}</span>
        <span class="v-count">{{ v.record_count }} 条</span>
        <span class="v-time">{{ fmtTime(v.created_at) }}</span>
      </div>
    </div>
    <p v-if="verLoading" class="state-line" role="status">正在加载版本记录…</p>
    <div v-else-if="verError" class="state-line err" role="alert">
      <span>{{ verError }}</span>
      <button class="btn btn-ghost" title="重新加载版本记录" @click="reload">重试</button>
    </div>
    <p v-else-if="!versions.length" class="state-line empty">
      暂无版本记录：完成一次采集、审核或人工编辑后，这里会记下「哪次操作改了多少条」。
    </p>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { fetchDataVersions } from '../../api/poi.js'
import { adminErrText, categoryText, fmtTime, sourceText } from '../../utils/adminFormat.js'

const versions = ref([])
const verLoading = ref(false)
const verError = ref('')

async function reload() {
  verLoading.value = true
  verError.value = ''
  try {
    const res = await fetchDataVersions(20)
    versions.value = res.items || []
  } catch (e) {
    verError.value = adminErrText(e, '版本记录加载失败')
    versions.value = []
  } finally {
    verLoading.value = false
  }
}

onMounted(reload)
defineExpose({ reload })
</script>

<style scoped>
.version-list { display: flex; flex-direction: column; gap: 8px; }
.version-row {
  display: flex; align-items: center; gap: 12px;
  padding: 10px 12px; background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-sm);
  font-size: 12.5px; flex-wrap: wrap;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6);
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.version-row:hover { border-color: var(--border-strong); box-shadow: var(--shadow-1); }
.v-src { padding: 2px 9px; border-radius: 999px; font-size: 11px; background: var(--brand-50); color: var(--brand); }
.v-src.user_correction { background: var(--accent-50); color: var(--warning); }
.v-src.estimated { background: var(--surface-2); color: var(--t3); }
.v-cat { font-weight: 600; }
.v-count { color: var(--t2); font-family: var(--mono); font-variant-numeric: tabular-nums; }
.v-time { margin-left: auto; color: var(--t3); font-family: var(--mono); font-variant-numeric: tabular-nums; }
.state-line { margin-top: 12px; font-size: 12.5px; color: var(--t3); word-break: break-word; }
.state-line.err { color: var(--danger); display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.state-line.empty { text-align: center; padding: 18px; }
</style>
