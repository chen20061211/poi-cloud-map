<template>
  <div class="panel">
    <h4>纠错审核队列</h4>
    <div class="correction-list" role="list" aria-label="纠错审核队列">
      <div v-for="c in corrections" :key="c.id" class="correction-item" role="listitem">
        <div class="corr-main">
          <template v-if="isNewPoi(c.target_type)">
            <span class="corr-name">新增申请：{{ c.poi_name || c.new_value || '（新POI）' }}</span>
            <span class="corr-field">{{ targetText(c.target_type) }}</span>
          </template>
          <template v-else>
            <span class="corr-name">{{ c.poi_name || '（新POI）' }}</span>
            <span class="corr-field">{{ targetText(c.target_type) }}</span>
            <span class="corr-field">{{ fieldText(c.field) }}</span>
            <span class="corr-old">{{ c.old_value || '（空）' }}</span>
            <span class="corr-arrow">→</span>
            <span class="corr-new">{{ c.new_value }}</span>
          </template>
        </div>
        <p v-if="c.note" class="corr-note">{{ c.note }}</p>

        <div v-if="c.ai_suggestion" class="ai-suggestion">
          <span class="ai-label">AI 审核建议</span>
          <span class="ai-text">{{ c.ai_suggestion }}</span>
        </div>

        <div class="corr-actions">
          <template v-if="c.status === 'pending'">
            <button class="btn ok" :disabled="reviewingId === c.id" title="通过该纠错" @click="review(c.id, true)">通过</button>
            <button class="btn reject" :disabled="reviewingId === c.id" title="拒绝该纠错" @click="review(c.id, false)">拒绝</button>
            <span class="corr-status-text">当前状态：{{ statusText(c.status) }}</span>
          </template>
          <span v-else class="corr-status" :class="c.status">{{ statusText(c.status) }}</span>
        </div>
      </div>

      <p v-if="corrLoading" class="state-line" role="status">正在加载审核队列…</p>
      <div v-else-if="corrError" class="state-line err" role="alert">
        <span>{{ corrError }}</span>
        <button class="btn btn-ghost" title="重新加载审核队列" @click="reload">重试</button>
      </div>
      <p v-else-if="!corrections.length" class="state-line empty">
        审核队列是空的：用户提交的纠错或「新增 POI 申请」会排到这里，通过后系统会按名称重新采集补齐字段。
      </p>
    </div>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { fetchCorrections, reviewCorrection } from '../../api/poi.js'
import { useToast } from '../../composables/useToast.js'
import { describeError } from '../../utils/apiError.js'
import {
  adminErrText, fieldText, isNewPoi, statusText, targetText,
} from '../../utils/adminFormat.js'

const emit = defineEmits(['reviewed'])
const { success: toastSuccess, error: toastError } = useToast()

const corrections = ref([])
const corrLoading = ref(false)
const corrError = ref('')
const reviewingId = ref(null)

async function reload() {
  corrLoading.value = true
  corrError.value = ''
  try {
    const res = await fetchCorrections('pending')
    corrections.value = res.items || []
  } catch (e) {
    corrError.value = adminErrText(e, '审核队列加载失败')
  } finally {
    corrLoading.value = false
  }
}

async function review(id, approve) {
  if (reviewingId.value !== null) return
  reviewingId.value = id
  try {
    await reviewCorrection(id, approve)
    toastSuccess(approve ? '已通过该纠错' : '已拒绝该纠错')
    await reload()
    emit('reviewed')
  } catch (e) {
    toastError('审核操作失败：' + describeError(e, '请稍后重试'))
  } finally {
    reviewingId.value = null
  }
}

onMounted(reload)
defineExpose({ reload })
</script>

<style scoped>
.correction-list { display: flex; flex-direction: column; gap: 10px; }
.correction-item {
  padding: 12px; border: 1px solid var(--border); border-radius: var(--radius-sm);
  background: var(--surface); box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6);
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.correction-item:hover { border-color: var(--border-strong); box-shadow: var(--shadow-1); }
.corr-main { display: flex; align-items: center; gap: 10px; font-size: 13px; flex-wrap: wrap; }
.corr-name { font-weight: 600; word-break: break-word; min-width: 0; }
.corr-field { color: var(--t3); font-size: 12px; }
.corr-new { color: var(--brand); word-break: break-word; }
.corr-old { color: var(--t3); font-size: 12px; word-break: break-word; }
.corr-arrow { color: var(--t3); font-size: 12px; }
.corr-note { font-size: 12px; color: var(--t3); margin-top: 6px; word-break: break-word; }
.ai-suggestion {
  margin-top: 8px; padding: 9px 11px;
  background: linear-gradient(180deg, var(--brand-50), rgba(255, 255, 255, 0.9));
  border: 1px solid var(--brand-100); border-left: 3px solid var(--brand);
  border-radius: var(--radius-sm); font-size: 12.5px; color: var(--t2);
  display: flex; align-items: flex-start; gap: 8px;
}
.ai-label { flex-shrink: 0; color: var(--brand); font-weight: 600; }
.ai-text { word-break: break-word; white-space: pre-wrap; }
.corr-actions { display: flex; gap: 8px; margin-top: 10px; align-items: center; flex-wrap: wrap; }
.btn.ok { background: var(--success); color: #f0fdf4; font-weight: 600; }
.btn.reject { background: var(--danger); color: #fef2f2; font-weight: 600; }
.btn.ok:disabled, .btn.reject:disabled { opacity: 0.55; cursor: not-allowed; }
.corr-status { font-size: 12px; }
.corr-status.approved { color: var(--success); }
.corr-status.rejected { color: var(--danger); }
.corr-status-text { font-size: 12px; color: var(--t3); }
.state-line { margin-top: 12px; font-size: 12.5px; color: var(--t3); word-break: break-word; }
.state-line.err { color: var(--danger); display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.state-line.empty { text-align: center; padding: 18px; }
</style>
