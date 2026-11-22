<template>
  <!-- 全局采集配置（落库 · 热更新）：改完下一次抓取 / 下一轮定时调度即生效 -->
  <div class="global-cfg">
    <div class="gc-head">
      <h5>全局采集配置（落库 · 热更新）</h5>
      <span v-if="cfgUpdatedAt" class="gc-stamp">上次更新 {{ fmtStamp(cfgUpdatedAt) }}</span>
      <button class="btn btn-ghost" :disabled="cfgLoading" title="重新从服务端读取当前生效值" @click="reload">
        {{ cfgLoading ? '读取中…' : '重新读取' }}
      </button>
      <button class="btn btn-primary" :disabled="cfgSaving || !cfgFieldKeys.length" title="写入数据库，下一次抓取即生效，无需重启容器" @click="saveCrawlConfig">
        {{ cfgSaving ? '保存中…' : '保存并生效' }}
      </button>
    </div>
    <p class="hint">
      这些是<strong>全站生效</strong>的护栏与周期，写入数据库后<strong>下一次抓取 / 下一轮定时调度立即生效</strong>，不需要重启容器。
      接口只能把护栏调得<strong>更保守</strong>：白名单只能收窄，间隔只能更慢，页数 / 体积 / 超时只能更小。
    </p>
    <div v-if="cfgFieldKeys.length" class="crawl-config">
      <label v-for="key in cfgFieldKeys" :key="key" class="cfg-item" :class="{ 'cfg-wide': cfgFields[key].type === 'str' }">
        <span>{{ cfgFields[key].label }}<template v-if="cfgFields[key].unit">（{{ cfgFields[key].unit }}）</template></span>
        <input
          v-model="cfgDraft[key]"
          :type="cfgFields[key].type === 'str' ? 'text' : 'number'"
          :step="cfgFields[key].type === 'float' ? 'any' : 1"
          :min="cfgFields[key].min != null ? cfgFields[key].min : undefined"
          :max="cfgFields[key].max != null ? cfgFields[key].max : undefined"
          class="inp"
          :aria-label="cfgFields[key].label"
          :title="cfgFields[key].description || ''"
        />
      </label>
    </div>
    <p v-else-if="!cfgLoading" class="state-line empty">配置字段加载失败或为空，可用「重新读取」重试。</p>
    <ul v-if="cfgRejected.length" class="gc-rejected" role="alert">
      <li v-for="(item, i) in cfgRejected" :key="i"><strong>{{ item.key }}</strong>：{{ item.reason }}</li>
    </ul>
    <details v-if="cfgLockCount" class="source-compliance">
      <summary>部署级锁定项（{{ cfgLockCount }} 项，只能在 .env 改并重启）</summary>
      <ul><li v-for="lock in cfgLocks" :key="lock.key"><strong>{{ lock.key }}</strong>：{{ lock.reason }}</li></ul>
    </details>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { getCrawlConfig, updateCrawlConfig } from '../../api/poi.js'
import { useToast } from '../../composables/useToast.js'
import { describeError } from '../../utils/apiError.js'
import { adminErrText, fmtStamp } from '../../utils/adminFormat.js'

const emit = defineEmits(['saved'])
const { success: toastSuccess, error: toastError } = useToast()

const cfgFields = ref({})
const cfgDraft = ref({})
const cfgLocks = ref([])
const cfgRejected = ref([])
const cfgUpdatedAt = ref('')
const cfgLoading = ref(false)
const cfgSaving = ref(false)
const cfgFieldKeys = computed(() => Object.keys(cfgFields.value || {}))
const cfgLockCount = computed(() => cfgLocks.value.length)

async function reload() {
  if (cfgLoading.value) return
  cfgLoading.value = true
  try {
    const res = await getCrawlConfig()
    cfgFields.value = res.fields || {}
    const next = {}
    for (const key of Object.keys(cfgFields.value)) {
      next[key] = (res.config && res.config[key] != null) ? res.config[key] : ''
    }
    cfgDraft.value = next
    cfgLocks.value = Object.entries(res.deploy_locks || {}).map(([key, reason]) => ({ key, reason }))
    cfgUpdatedAt.value = res.updated_at || ''
    cfgRejected.value = []
  } catch (e) {
    toastError('全局配置读取失败：' + describeError(e))
  } finally {
    cfgLoading.value = false
  }
}

async function saveCrawlConfig() {
  if (cfgSaving.value) return
  cfgSaving.value = true
  cfgRejected.value = []
  try {
    const payload = {}
    for (const key of cfgFieldKeys.value) {
      const meta = cfgFields.value[key]
      const raw = cfgDraft.value[key]
      if (raw === '' || raw == null) continue
      payload[key] = meta.type === 'str' ? String(raw) : Number(raw)
    }
    const res = await updateCrawlConfig(payload)
    cfgRejected.value = res.rejected || []
    const next = {}
    for (const key of Object.keys(cfgFields.value)) {
      next[key] = (res.config && res.config[key] != null) ? res.config[key] : ''
    }
    cfgDraft.value = next
    cfgUpdatedAt.value = res.updated_at || ''
    if (cfgRejected.value.length) {
      toastError(`${cfgRejected.value.length} 项未生效（原因见下方红色清单），其余已保存并生效`)
    } else {
      toastSuccess('全局配置已保存，下一次抓取 / 下一轮调度即生效（无需重启）')
    }
    emit('saved')
  } catch (e) {
    toastError(adminErrText(e, '全局配置保存失败'))
  } finally {
    cfgSaving.value = false
  }
}

onMounted(reload)
defineExpose({ reload })
</script>

<style scoped>
.global-cfg {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px dashed var(--border);
}
.gc-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.gc-head h5 { margin: 0; font-size: 12.5px; font-weight: 600; color: var(--t2); }
.gc-stamp { font-size: 11px; color: var(--t3); }
.gc-head .btn { margin-left: auto; }
.gc-head .btn + .btn { margin-left: 0; }
.gc-rejected {
  margin: 10px 0 0; padding: 9px 12px; list-style: none;
  border: 1px solid var(--danger-border, #e6b7b7); border-radius: var(--radius-sm);
  background: var(--danger-bg, #fdf2f2); color: var(--danger, #b3261e);
  font-size: 12px; display: flex; flex-direction: column; gap: 4px;
}
.crawl-config { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-top: 12px; }
.cfg-item { display: flex; flex-direction: column; gap: 5px; font-size: 11.5px; color: var(--t3); min-width: 0; }
.cfg-item .inp { width: 100%; box-sizing: border-box; }
.cfg-wide { grid-column: 1 / -1; }
.inp {
  padding: 8px 12px; border: 1px solid var(--border); border-radius: var(--radius-sm);
  font-size: 13px; background: var(--surface); box-shadow: inset 0 1px 2px rgba(15, 23, 42, 0.04);
  color: var(--t1); min-width: 0; transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.inp:focus { border-color: var(--brand); box-shadow: var(--ring, 0 0 0 3px rgba(37, 99, 235, 0.12)); }
.hint { font-size: 12px; color: var(--t3); margin-top: 10px; }
.state-line { margin-top: 12px; font-size: 12.5px; color: var(--t3); word-break: break-word; }
.state-line.empty { text-align: center; padding: 18px; }
.source-compliance { margin-top: 8px; font-size: 12px; color: var(--t2); }
.source-compliance summary { cursor: pointer; color: var(--brand); }
.source-compliance ul { margin: 6px 0 0; padding-left: 18px; line-height: 1.7; }
.btn:disabled { opacity: 0.55; cursor: not-allowed; }
</style>
