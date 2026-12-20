<template>
  <section class="ai-card" :class="{ streaming }" aria-label="AI 选址研报">
    <div v-if="streaming" class="ai-stream-bar" aria-hidden="true"><i></i></div>
    <header class="ai-head">
      <div class="ai-title-wrap">
        <span class="ai-orb" :class="{ active: streaming }" aria-hidden="true">✦</span>
        <h4>AI 选址研报</h4>
        <span v-if="streaming" class="ai-live-pill" role="status" aria-live="polite">
          <span class="ai-live-dot" aria-hidden="true"></span>{{ streamStageLabel }}
        </span>
      </div>

      <div class="ai-controls">
        <label class="think-switch" title="开启深度思考推理过程">
          <input v-model="enableThinking" type="checkbox" :disabled="streaming" />
          <span class="sw-track" aria-hidden="true"><i class="sw-thumb"></i></span>
          <span class="sw-label">深度思考</span>
        </label>

        <button
          v-if="!streaming"
          type="button"
          class="btn btn-primary ai-go"
          :disabled="!plans.length"
          @click="generate(false)"
        >
          {{ content ? '重新生成' : '生成研报' }}
        </button>
        <button
          v-else
          type="button"
          class="btn btn-ghost ai-stop"
          @click="stopStream"
        >
          停止
        </button>
      </div>
    </header>

    <div v-if="meta || errorMsg" class="ai-meta-bar">
      <span v-if="meta" class="ai-badge" :class="meta.source === 'llm' ? 'llm' : 'rules'">
        {{ meta.source === 'llm' ? `DeepSeek · ${meta.model || '大模型'}` : '本地规则研报' }}
      </span>
      <span v-if="meta?.cached" class="ai-chip">版本缓存秒出</span>
      <span v-if="meta?.truncated" class="ai-chip warn">生成中断 · 已保留部分正文</span>
      <span v-else-if="meta?.degraded" class="ai-chip warn">大模型不可用 · 已自动降级</span>
      <span v-if="elapsedMs != null" class="ai-elapsed mono">{{ elapsedMs < 1000 ? `${elapsedMs}ms` : `${(elapsedMs / 1000).toFixed(1)}s` }}</span>
      <div class="ai-meta-actions">
        <button v-if="content && !streaming" type="button" class="link-btn" @click="copyReport">
          {{ copied ? '已复制 ✓' : '复制研报' }}
        </button>
        <button v-if="content && !streaming && meta?.cached" type="button" class="link-btn" @click="generate(true)">
          绕过缓存重算
        </button>
      </div>
    </div>

    <div v-if="errorMsg" class="ai-err" role="alert">{{ errorMsg }}</div>

    <!-- DeepSeek 深度思考链折叠区 -->
    <Transition name="ai-reveal">
      <div v-if="thinking" class="ai-think-box">
        <button
          type="button"
          class="ai-think-toggle"
          :aria-expanded="thinkOpen"
          @click="thinkOpen = !thinkOpen"
        >
          <span class="think-dot" :class="{ spinning: streaming && !content }" aria-hidden="true"></span>
          <span>{{ streaming && !content ? '深度推理中…' : '思考过程' }}</span>
          <span class="think-chevron" :class="{ open: thinkOpen }" aria-hidden="true">›</span>
        </button>
        <div v-if="thinkOpen" class="ai-think-body">{{ thinking }}</div>
      </div>
    </Transition>

    <!-- 流式研报正文 -->
    <Transition name="ai-reveal">
      <div v-if="content || streaming" class="ai-body">
        <p v-if="streaming && !content && !thinking" class="ai-placeholder">
          <span class="spinner" aria-hidden="true"></span>正在连接模型并分析方案指标…
        </p>
        <pre v-else class="ai-pre">{{ content }}<span v-if="streaming" class="ai-cursor" aria-hidden="true"></span></pre>
      </div>
    </Transition>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { streamAiSiteReport } from '../api/poi.js'

const props = defineProps({
  plans: { type: Array, default: () => [] },
  city: { type: String, default: '' },
  mode: { type: String, default: 'compare' },
})

const enableThinking = ref(false)
const streaming = ref(false)
const content = ref('')
const thinking = ref('')
const thinkOpen = ref(true)
const meta = ref(null)
const elapsedMs = ref(null)
const errorMsg = ref('')
const copied = ref(false)

const streamStageLabel = computed(() => {
  if (!streaming.value) return ''
  if (content.value) return '生成中…'
  if (thinking.value) return '推理中…'
  return '连接中…'
})

let controller = null
let copyTimer = null

function stopStream() {
  if (controller) {
    controller.abort()
    controller = null
  }
  streaming.value = false
}

function toPayloadPlans(list) {
  return list.map((p) => ({
    label: String(p.label || '候选片区').slice(0, 120),
    kind: p.kind === 'box' ? 'box' : 'point',
    radius: Number.isFinite(Number(p.radius)) ? Math.round(Number(p.radius)) : null,
    diagnosis_label: String(p.diagnosisLabel || p.diagnosis_label || ''),
    potential_score: Number.isFinite(Number(p.potentialScore)) ? Number(p.potentialScore) : null,
    bank_count: Math.max(0, Number(p.bankCount) || 0),
    brand_count: Math.max(0, Number(p.brandCount) || 0),
    community_count: Math.max(0, Number(p.communityCount) || 0),
    avg_price: Number.isFinite(Number(p.avgPrice)) && Number(p.avgPrice) > 0 ? Number(p.avgPrice) : null,
    factors: p.factors || null,
  }))
}

async function generate(forceRefresh = false) {
  if (!props.plans.length) return
  stopStream()
  streaming.value = true
  content.value = ''
  thinking.value = ''
  thinkOpen.value = true
  meta.value = null
  elapsedMs.value = null
  errorMsg.value = ''

  controller = new AbortController()
  try {
    await streamAiSiteReport(
      {
        mode: props.plans.length > 1 ? 'compare' : props.mode,
        city: props.city || '',
        plans: toPayloadPlans(props.plans),
        enable_thinking: enableThinking.value,
        force_refresh: forceRefresh,
      },
      {
        signal: controller.signal,
        onEvent(ev, data) {
          if (ev === 'meta') {
            meta.value = data
          } else if (ev === 'thinking' && data?.delta) {
            thinking.value += data.delta
          } else if (ev === 'delta' && data?.delta) {
            if (!content.value && thinking.value) thinkOpen.value = false
            content.value += data.delta
          } else if (ev === 'done') {
            meta.value = { ...(meta.value || {}), ...data }
            if (typeof data?.elapsed_ms === 'number') elapsedMs.value = data.elapsed_ms
          }
        },
      },
    )
  } catch (e) {
    if (e?.name !== 'AbortError') {
      errorMsg.value = e?.message || 'AI 研报生成失败，请稍后重试'
    }
  } finally {
    streaming.value = false
    controller = null
  }
}

async function copyReport() {
  if (!content.value) return
  try {
    await navigator.clipboard.writeText(content.value)
    copied.value = true
    if (copyTimer) clearTimeout(copyTimer)
    copyTimer = setTimeout(() => { copied.value = false }, 1800)
  } catch { /* ignore */ }
}

// 方案数量变化时清掉旧研报，避免把旧组合的结论张冠李戴
watch(() => props.plans.map((p) => p.id).join(','), () => {
  stopStream()
  content.value = ''
  thinking.value = ''
  meta.value = null
  elapsedMs.value = null
  errorMsg.value = ''
})

onBeforeUnmount(() => {
  stopStream()
  if (copyTimer) clearTimeout(copyTimer)
})
</script>

<style scoped>
.ai-card {
  position: relative;
  overflow: hidden;
  margin-top: 16px;
  padding: 14px 16px;
  border-radius: 14px;
  border: 1px solid rgba(37, 99, 235, 0.16);
  background: linear-gradient(180deg, rgba(248, 250, 255, 0.96) 0%, #ffffff 100%);
  box-shadow: var(--highlight-inset), var(--shadow-1);
  transition: border-color 0.22s var(--ease-out), box-shadow 0.22s var(--ease-out);
}
.ai-card.streaming {
  border-color: rgba(37, 99, 235, 0.36);
  box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.08), var(--shadow-1);
}
.ai-stream-bar {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  height: 2.5px;
  background: rgba(37, 99, 235, 0.1);
  overflow: hidden;
}
.ai-stream-bar i {
  display: block;
  width: 38%;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, transparent, #2563eb, #7c3aed, #0d9488, transparent);
  animation: ai-sweep 1.35s ease-in-out infinite;
}
@keyframes ai-sweep {
  from { transform: translateX(-110%); }
  to { transform: translateX(280%); }
}
.ai-live-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  color: var(--brand);
  background: var(--brand-50);
}
.ai-live-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--brand);
  animation: orb-glow 1.1s ease-in-out infinite;
}
.ai-placeholder {
  margin: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--t3);
}
.ai-reveal-enter-active,
.ai-reveal-leave-active {
  transition: opacity 0.2s var(--ease-out), transform 0.22s var(--ease-spring);
}
.ai-reveal-enter-from,
.ai-reveal-leave-to {
  opacity: 0;
  transform: translateY(4px);
}
.ai-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.ai-title-wrap {
  display: flex;
  align-items: center;
  gap: 10px;
}
.ai-orb {
  width: 32px;
  height: 32px;
  border-radius: 10px;
  display: grid;
  place-items: center;
  font-size: 15px;
  color: #fff;
  background: linear-gradient(135deg, #2563eb 0%, #7c3aed 55%, #0d9488 100%);
  box-shadow: 0 3px 10px rgba(37, 99, 235, 0.25);
  flex-shrink: 0;
}
.ai-orb.active {
  animation: orb-glow 1.5s ease-in-out infinite;
}
@keyframes orb-glow {
  0%, 100% { transform: scale(1); filter: brightness(1); }
  50% { transform: scale(1.06); filter: brightness(1.15); }
}
.ai-title-wrap h4 {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
  color: var(--t1);
}
.ai-title-wrap p {
  margin: 2px 0 0;
  font-size: 11.5px;
  color: var(--t3);
}
.ai-controls {
  display: flex;
  align-items: center;
  gap: 10px;
}

/* Apple iOS 风格切换开关 */
.think-switch {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  user-select: none;
  font-size: 12px;
  color: var(--t2);
}
.think-switch input {
  position: absolute;
  opacity: 0;
  width: 0;
  height: 0;
}
.sw-track {
  position: relative;
  width: 34px;
  height: 20px;
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.16);
  transition: background 0.22s var(--ease-spring);
}
.sw-thumb {
  position: absolute;
  top: 2px;
  left: 2px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.25);
  transition: transform 0.24s var(--ease-spring);
}
.think-switch input:checked + .sw-track {
  background: linear-gradient(135deg, #2563eb 0%, #7c3aed 100%);
}
.think-switch input:checked + .sw-track .sw-thumb {
  transform: translateX(14px);
}
.sw-label { font-weight: 500; }

.ai-go, .ai-stop {
  padding: 6px 14px;
  font-size: 12.5px;
  border-radius: 999px;
}

.ai-meta-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px solid var(--border);
  font-size: 11.5px;
}
.ai-badge {
  padding: 2px 9px;
  border-radius: 999px;
  font-weight: 600;
}
.ai-badge.llm {
  background: rgba(124, 58, 237, 0.1);
  color: #6d28d9;
}
.ai-badge.rules {
  background: rgba(245, 158, 11, 0.14);
  color: #b45309;
}
.ai-chip {
  padding: 2px 8px;
  border-radius: 999px;
  background: rgba(13, 148, 136, 0.1);
  color: #0f766e;
  font-weight: 500;
}
.ai-chip.warn {
  background: rgba(245, 158, 11, 0.12);
  color: #b45309;
}
.ai-elapsed { color: var(--t4); }
.ai-meta-actions {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 12px;
}

.ai-err {
  margin-top: 10px;
  padding: 8px 10px;
  border-radius: 9px;
  background: var(--danger-bg);
  border: 1px solid var(--danger-border);
  color: var(--danger);
  font-size: 12px;
}

.ai-think-box {
  margin-top: 10px;
  border-radius: 10px;
  background: rgba(15, 23, 42, 0.035);
  border: 1px solid var(--border);
  overflow: hidden;
}
.ai-think-toggle {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 7px 10px;
  background: transparent;
  font-size: 12px;
  font-weight: 600;
  color: var(--t2);
  text-align: left;
}
.think-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #7c3aed;
}
.think-dot.spinning {
  animation: orb-glow 1s ease-in-out infinite;
}
.think-chevron {
  margin-left: auto;
  font-size: 14px;
  color: var(--t4);
  transition: transform 0.2s var(--ease-spring);
}
.think-chevron.open { transform: rotate(90deg); }
.ai-think-body {
  padding: 0 11px 10px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--t3);
  white-space: pre-wrap;
  max-height: 160px;
  overflow-y: auto;
}

.ai-body {
  margin-top: 10px;
  padding: 12px 14px;
  border-radius: 11px;
  background: #ffffff;
  border: 1px solid var(--border);
}
.ai-pre {
  margin: 0;
  font-family: var(--font);
  font-size: 13px;
  line-height: 1.72;
  color: var(--t1);
  white-space: pre-wrap;
  word-break: break-word;
}
.ai-cursor {
  display: inline-block;
  width: 2px;
  height: 1em;
  margin-left: 2px;
  vertical-align: -2px;
  background: var(--brand);
  animation: blink-cur 0.9s steps(2) infinite;
}
@keyframes blink-cur {
  50% { opacity: 0; }
}
</style>
