<template>
  <div class="panel">
    <h4>新增 POI 申请</h4>
    <div class="new-controls">
      <select v-model="newType" class="inp sel" aria-label="新增类别">
        <option value="new_bank">新增银行</option>
        <option value="new_community">新增小区</option>
      </select>
      <input
        v-model="newName"
        class="inp"
        maxlength="200"
        placeholder="输入银行或小区名称，如「招商银行科技园支行」"
        aria-label="名称"
        @keyup.enter="doSubmitNew"
      />
      <button
        class="btn btn-primary"
        :disabled="newSubmitting || !newName.trim()"
        title="提交后进入审核队列"
        @click="doSubmitNew"
      >
        {{ newSubmitting ? '提交中…' : '提交申请' }}
      </button>
    </div>
    <input
      v-model="newNote"
      class="inp full"
      maxlength="500"
      placeholder="补充说明（可选）：地址、所属区县等，便于审核判断"
      aria-label="补充说明"
    />
    <p class="hint">
      提交后进入审核队列，审核通过会按该名称自动重新抓取，用合规采集补全真实坐标与字段。若已掌握完整信息，也可到「列表查询」页用「＋ 人工录入」直接建档，两种方式都会逐字段留痕、标注数据来源。
    </p>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { submitCorrection } from '../../api/poi.js'
import { useToast } from '../../composables/useToast.js'
import { describeError } from '../../utils/apiError.js'

const emit = defineEmits(['submitted'])
const { success: toastSuccess, error: toastError } = useToast()

const newType = ref('new_bank')
const newName = ref('')
const newNote = ref('')
const newSubmitting = ref(false)

async function doSubmitNew() {
  const name = newName.value.trim()
  if (!name || newSubmitting.value) return
  newSubmitting.value = true
  try {
    await submitCorrection({
      target_type: newType.value,
      poi_name: name,
      new_value: name,
      note: newNote.value.trim(),
    })
    toastSuccess('申请已提交，等待审核')
    newName.value = ''
    newNote.value = ''
    emit('submitted')
  } catch (e) {
    toastError('提交失败：' + describeError(e, '请稍后重试'))
  } finally {
    newSubmitting.value = false
  }
}
</script>

<style scoped>
.new-controls { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.new-controls .inp { flex: 1; min-width: 220px; }
.inp.full { width: 100%; margin-top: 10px; box-sizing: border-box; }
.inp.sel { min-width: 120px; cursor: pointer; }
.inp {
  padding: 8px 12px; border: 1px solid var(--border); border-radius: var(--radius-sm);
  font-size: 13px; background: var(--surface); box-shadow: inset 0 1px 2px rgba(15, 23, 42, 0.04);
  color: var(--t1); min-width: 0; transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.inp:focus { border-color: var(--brand); box-shadow: var(--ring, 0 0 0 3px rgba(37, 99, 235, 0.12)); }
.hint { font-size: 12px; color: var(--t3); margin-top: 10px; }
.btn:disabled { opacity: 0.55; cursor: not-allowed; }
</style>
