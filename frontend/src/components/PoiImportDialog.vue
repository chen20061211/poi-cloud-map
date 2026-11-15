<template>
  <Teleport to="body">
    <div v-if="open" class="pid-mask" data-overlay @click.self="close">
      <section class="pid-panel" role="dialog" aria-modal="true" aria-label="CSV 批量人工录入">
        <header class="pid-head">
          <div>
            <h3 class="pid-title">批量人工录入 · {{ targetLabel }}</h3>
            <p class="pid-sub">数据血缘与单条录入完全一致：逐行校验、逐行写变更审计与版本留痕</p>
          </div>
          <button class="pid-x" aria-label="关闭批量导入" @click="close">×</button>
        </header>

        <div class="pid-body">
          <div class="pid-steps">
            <div class="pid-step">
              <span class="pid-num">1</span>
              <div>
                <strong>下载模板</strong>
                <p>表头由后端字段白名单一同生成，中文列名与英文字段名都识别。</p>
                <a class="pid-link" :href="templateHref" :download="`poi-import-${targetType}-template.csv`">
                  下载 CSV 模板
                </a>
              </div>
            </div>
            <div class="pid-step">
              <span class="pid-num">2</span>
              <div>
                <strong>选择填写好的 CSV</strong>
                <p>也可以直接把表格内容粘贴到下方文本框，改完错误行即可重传。</p>
                <input type="file" accept=".csv,text/csv" aria-label="选择 CSV 文件" @change="onFile" />
                <span v-if="fileName" class="pid-file mono">{{ fileName }}</span>
              </div>
            </div>
          </div>

          <label for="pid-csv" class="pid-label">CSV 内容（首行为表头）</label>
          <textarea id="pid-csv" v-model="csvText" class="pid-textarea mono" rows="7"
                    spellcheck="false" placeholder="网点名称,区县,经度,纬度,联系电话&#10;示例支行,南山区,113.95,22.54,0755-12345678" />
          <label for="pid-reason" class="pid-label">批次说明（写入每行变更审计）</label>
          <input id="pid-reason" v-model="reason" class="pid-inp" maxlength="200"
                 placeholder="如：2026-11 网点现场核实补录" />
          <p class="pid-hint">单次最多 200 行 / 200 KB。一行失败不影响其他行；填写均价的小区会标记为人工核实价（优先级最高），不会被后续采集或兜底预估覆盖。</p>

          <div v-if="result" class="pid-result" role="status">
            <p class="pid-result-head">
              批次 <span class="mono">{{ result.batch_id }}</span>：
              共 {{ result.total }} 行，成功 <strong>{{ result.created }}</strong> 条，
              失败 <strong :class="{ 'is-bad': result.failed }">{{ result.failed }}</strong> 条。
            </p>
            <ul v-if="result.errors && result.errors.length" class="pid-errors">
              <li v-for="err in result.errors" :key="err.row">
                第 {{ err.row }} 行<span v-if="err.name">（{{ err.name }}）</span>：{{ err.message }}
              </li>
            </ul>
            <p v-else class="pid-ok">全部导入成功，可在列表和变更记录中逐条核对。</p>
          </div>
          <p v-if="errorMsg" class="pid-error" role="alert">{{ errorMsg }}</p>
        </div>

        <footer class="pid-foot">
          <span class="pid-meta">{{ lineCount }} 行数据 · {{ targetLabel }}</span>
          <div class="pid-actions">
            <button class="pid-btn ghost" @click="close">关闭</button>
            <button class="pid-btn primary" :disabled="!csvText.trim() || importing" @click="doImport">
              {{ importing ? '导入中…' : '开始导入' }}
            </button>
          </div>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<script setup>
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { importCsv, importTemplateUrl } from '../api/poi.js'
import { describeError } from '../utils/apiError.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  targetType: { type: String, default: 'bank' }, // bank | community
})
const emit = defineEmits(['close', 'imported'])

const csvText = ref('')
const reason = ref('')
const fileName = ref('')
const importing = ref(false)
const result = ref(null)
const errorMsg = ref('')

const targetLabel = computed(() => props.targetType === 'bank' ? '银行网点' : '小区')
const templateHref = computed(() => importTemplateUrl(props.targetType))
const lineCount = computed(() => {
  const text = csvText.value.trim()
  return text ? Math.max(0, text.split(/\r?\n/).length - 1) : 0
})

function onFile(e) {
  const file = e?.target?.files?.[0]
  if (!file) return
  fileName.value = file.name
  const reader = new FileReader()
  reader.onload = () => {
    csvText.value = String(reader.result || '').replace(/^\uFEFF/, '')
    result.value = null
    errorMsg.value = ''
  }
  reader.onerror = () => { errorMsg.value = '文件读取失败，请改用粘贴 CSV 内容' }
  reader.readAsText(file, 'UTF-8')
}

async function doImport() {
  if (importing.value || !csvText.value.trim()) return
  importing.value = true
  errorMsg.value = ''
  result.value = null
  try {
    const res = await importCsv(props.targetType, csvText.value, reason.value.trim())
    result.value = res
    emit('imported', res)
  } catch (e) {
    const status = e?.response?.status
    if (status === 401 || status === 503) {
      errorMsg.value = '管理端未授权：请到「数据运营」页填写 ADMIN_TOKEN 后再导入。'
    } else {
      errorMsg.value = '导入失败：' + describeError(e, '请检查 CSV 内容后重试')
    }
  } finally {
    importing.value = false
  }
}

function close() { emit('close') }
function onKeyDown(e) { if (e.key === 'Escape' && props.open) close() }
onMounted(() => document.addEventListener('keydown', onKeyDown))
onBeforeUnmount(() => document.removeEventListener('keydown', onKeyDown))
watch(() => props.open, (v) => {
  if (v) { result.value = null; errorMsg.value = '' }
})
</script>

<style scoped>
.pid-mask {
  position: fixed; inset: 0; z-index: 90; display: flex;
  align-items: center; justify-content: center; padding: 20px;
  background: rgba(15, 23, 42, .42);
}
.pid-panel {
  width: min(640px, 100%); max-height: 88vh; display: flex; flex-direction: column;
  background: var(--surface); border: 1px solid var(--border-strong);
  border-radius: var(--radius-sm); box-shadow: var(--shadow-3);
  font-family: var(--font); color: var(--t1);
}
.pid-head {
  display: flex; align-items: flex-start; justify-content: space-between;
  gap: 12px; padding: 16px 20px; border-bottom: 1px solid var(--border);
}
.pid-title { margin: 0; font-size: 15px; font-weight: 650; }
.pid-sub { margin: 5px 0 0; font-size: 11.5px; color: var(--t2); line-height: 1.6; }
.pid-x {
  border: 0; background: transparent; color: var(--t3); cursor: pointer;
  font-size: 22px; line-height: 1; padding: 0 4px;
}
.pid-x:hover { color: var(--t1); }
.pid-body { padding: 16px 20px; overflow: auto; }
.pid-steps { display: grid; gap: 12px; margin-bottom: 16px; }
.pid-step { display: flex; gap: 10px; align-items: flex-start; }
.pid-num {
  flex: none; width: 20px; height: 20px; border-radius: 50%;
  background: var(--brand-50); color: var(--brand); font-size: 11px;
  display: grid; place-items: center; font-weight: 700;
}
.pid-step strong { font-size: 12.5px; }
.pid-step p { margin: 3px 0 5px; font-size: 11.5px; color: var(--t2); line-height: 1.6; }
.pid-link { font-size: 12px; color: var(--brand); text-decoration: underline; }
.pid-file { display: block; margin-top: 5px; font-size: 11px; color: var(--t3); }
.pid-label { display: block; margin: 12px 0 6px; font-size: 12px; font-weight: 600; }
.pid-textarea, .pid-inp {
  width: 100%; box-sizing: border-box; padding: 9px 11px; font-size: 12px;
  font-family: var(--font); color: var(--t1); background: var(--surface);
  border: 1px solid var(--border-strong); border-radius: var(--radius-xs);
}
.pid-textarea { resize: vertical; line-height: 1.6; }
.pid-textarea:focus, .pid-inp:focus { outline: 2px solid var(--ring); outline-offset: 1px; }
.pid-hint { margin: 10px 0 0; font-size: 11.5px; line-height: 1.7; color: var(--t3); }
.pid-result {
  margin-top: 14px; padding: 11px 13px; border-radius: var(--radius-xs);
  border: 1px solid var(--border-strong); background: var(--surface-muted);
}
.pid-result-head { margin: 0; font-size: 12px; line-height: 1.7; }
.pid-result-head .is-bad { color: var(--danger); }
.pid-errors { margin: 8px 0 0; padding-left: 18px; font-size: 11.5px; line-height: 1.8; color: var(--danger); }
.pid-ok { margin: 7px 0 0; font-size: 11.5px; color: var(--t2); }
.pid-error { margin: 12px 0 0; font-size: 12px; line-height: 1.6; color: var(--danger); }
.pid-foot {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 12px 20px; border-top: 1px solid var(--border);
}
.pid-meta { font-size: 11.5px; color: var(--t3); }
.pid-actions { display: flex; gap: 8px; }
.pid-btn {
  padding: 8px 16px; font-size: 12px; font-family: var(--font); cursor: pointer;
  border-radius: var(--radius-xs); border: 1px solid var(--border-strong);
  background: var(--surface); color: var(--t1);
}
.pid-btn.primary { background: var(--brand); border-color: var(--brand); color: var(--brand-ink); }
.pid-btn:disabled { opacity: .55; cursor: not-allowed; }
.mono { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; }
</style>
