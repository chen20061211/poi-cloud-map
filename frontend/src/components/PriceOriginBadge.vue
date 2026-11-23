<template>
  <span class="po-wrap" :class="{ compact }">
    <button
      ref="btn"
      type="button"
      class="po-badge"
      :class="[origin, { active: open }]"
      :title="`${label} · 点击查看原始采集凭证与来源页`"
      aria-haspopup="dialog"
      :aria-expanded="open"
      @click.stop="toggle"
    >
      <svg class="po-ico" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M3 17l5-5 4 3 8-8" />
        <path d="M15 7h5v5" />
      </svg>
      <span>{{ label }}</span>
      <span v-if="asOf" class="po-period mono">{{ asOf }}</span>
    </button>

    <Teleport to="body">
      <div v-if="open" class="po-pop" data-overlay :style="popStyle" role="dialog"
           aria-label="房价来源与原始采集凭证" @click.stop>
        <header class="po-head">
          <div>
            <strong>房价来源与原始凭证</strong>
            <span v-if="trace" class="po-name">{{ trace.name }}</span>
          </div>
          <button type="button" class="po-x" aria-label="关闭来源卡" @click.stop="open = false">×</button>
        </header>
        <div class="po-body">
          <p v-if="loading" class="state-line" role="status">正在读取溯源记录…</p>
          <p v-else-if="error" class="po-warn">溯源接口暂不可用：{{ error }}</p>
          <template v-else-if="trace">
            <div class="po-current">
              <div><span>当前均价</span><strong class="mono">{{ priceWan }}</strong></div>
              <div><span>来源判定</span><strong>{{ trace.origin_label }}</strong></div>
              <div><span>数据期 / 样本</span><strong class="mono">{{ trace.price_as_of || '—' }} / {{ trace.price_sample_count || '—' }}</strong></div>
            </div>
            <p class="po-priority">
              优先级：<span v-for="(p, i) in trace.priority" :key="p" :class="{ on: p === trace.price_origin }">
                {{ priorityLabel(p) }}{{ i < trace.priority.length - 1 ? ' › ' : '' }}
              </span>
            </p>
            <section v-if="trace.price_ref_url">
              <h5>公开来源页（已脱敏）</h5>
              <p class="po-url mono">{{ trace.price_ref_url }}</p>
            </section>
            <section>
              <h5>{{ trace.is_demo_seed ? '演示样本凭证（非真实采集）' : '原始采集凭证' }} <span class="mono">{{ trace.quotes.length }} 条</span></h5>
              <div v-if="trace.quotes.length" class="po-quotes">
                <div v-for="q in trace.quotes" :key="q.id" class="po-quote">
                  <span class="po-tag mono">{{ q.as_of || '期未登记' }}</span>
                  <span class="mono">{{ (q.avg_price / 10000).toFixed(1) }}万/㎡</span>
                  <span v-if="q.listing_count" class="po-sub">{{ q.listing_count }} 套样本</span>
                  <span v-if="q.applied" class="po-applied">已回写</span>
                  <span class="po-url mono" :title="q.source_url">{{ q.source_url }}</span>
                </div>
              </div>
              <p v-else class="po-sub">该小区暂无网页采集凭证（价格来自人工核实或公开基准预估）。</p>
            </section>
            <section>
              <h5>口径边界</h5>
              <ul class="po-caveats"><li v-for="(c, i) in trace.caveats" :key="i">{{ c }}</li></ul>
            </section>
            <footer class="po-foot">
              可复核：<span class="mono">GET /api/poi/community/{{ communityId }}/price-trace</span><br />
              全量凭证：<span class="mono">GET /api/poi/prices/quotes</span>
            </footer>
          </template>
        </div>
      </div>
    </Teleport>
  </span>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { fetchPriceTrace } from '../api/poi.js'
import { describeError } from '../utils/apiError.js'

const props = defineProps({
  communityId: { type: Number, required: true },
  origin: { type: String, default: '' },
  asOf: { type: String, default: '' },
  compact: { type: Boolean, default: false },
})

const LABELS = {
  crawled: '实采价 · 来源可查',
  user_verified: '人工核实价',
  estimated: '公开基准预估',
}
const PRIORITY_LABELS = {
  user_verified: '人工核实', crawled: '合规实采', estimated: '预估兜底', none: '无价',
}
const btn = ref(null)
const open = ref(false)
const loading = ref(false)
const error = ref('')
const trace = ref(null)
const popStyle = ref({})
let loaded = false
let alive = true

const label = computed(() =>
  trace.value?.is_demo_seed ? '演示样本' : (LABELS[props.origin] || '价格来源'))
const priceWan = computed(() => {
  const p = trace.value?.avg_price
  return p == null ? '—' : `${(p / 10000).toFixed(1)} 万/㎡`
})
function priorityLabel(k) { return PRIORITY_LABELS[k] || k }

function place() {
  const r = btn.value?.getBoundingClientRect?.()
  const vw = window.innerWidth || 1440
  const vh = window.innerHeight || 900
  const width = Math.min(390, vw - 16)
  const left = Math.max(8, Math.min(r ? r.left : 8, vw - width - 8))
  const style = { left: `${Math.round(left)}px`, width: `${width}px` }
  if (!r) style.top = '16px'
  else if (r.bottom + 280 <= vh - 8) style.top = `${Math.round(r.bottom + 8)}px`
  else style.bottom = `${Math.round(Math.max(8, vh - r.top + 8))}px`
  popStyle.value = style
}

async function load() {
  if (loaded || loading.value) return
  loading.value = true
  error.value = ''
  try {
    const data = await fetchPriceTrace(props.communityId)
    if (alive) { trace.value = data; loaded = true }
  } catch (e) {
    if (alive) error.value = describeError(e, '稍后重试')
  } finally {
    if (alive) loading.value = false
  }
}

function toggle(e) {
  e?.stopPropagation?.()
  if (open.value) { open.value = false; return }
  place()
  open.value = true
  load()
}
function onDocClick(e) {
  if (!open.value) return
  const t = e.target
  if (t?.closest?.('.po-pop') || btn.value?.contains?.(t)) return
  open.value = false
}
function onKeyDown(e) { if (e.key === 'Escape' && open.value) open.value = false }

onMounted(() => {
  document.addEventListener('click', onDocClick)
  document.addEventListener('keydown', onKeyDown)
})
onBeforeUnmount(() => {
  alive = false
  document.removeEventListener('click', onDocClick)
  document.removeEventListener('keydown', onKeyDown)
})
</script>

<style scoped>
.po-wrap { display: inline-flex; align-items: center; }
.po-badge {
  display: inline-flex; align-items: center; gap: 3px;
  font-size: 10.5px; font-weight: 600; line-height: 1.5;
  border-radius: var(--radius-xs); padding: 0 6px; cursor: pointer;
  white-space: nowrap; font-family: var(--font);
  color: #0d9488; background: var(--accent-50);
  border: 1px solid rgba(13, 148, 136, 0.35);
}
.po-badge:hover, .po-badge.active { background: rgba(13, 148, 136, 0.18); }
.po-badge.user_verified {
  color: #7c5cff; background: rgba(124, 92, 255, 0.09);
  border-color: rgba(124, 92, 255, 0.35);
}
.po-badge.user_verified:hover { background: rgba(124, 92, 255, 0.16); }
.po-badge.estimated { color: var(--t2); background: var(--surface-muted); border-color: var(--border); }
.po-ico { width: 11px; height: 11px; flex: none; stroke: currentColor; fill: none; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
.po-period { font-size: 10px; font-weight: 400; color: var(--t3); }
.compact .po-badge { font-size: 10px; }
</style>

<style>
.po-pop {
  position: fixed; z-index: 61; max-height: min(66vh, 480px); overflow-y: auto;
  background: var(--surface); color: var(--t1);
  border: 1px solid var(--border-strong); border-radius: var(--radius);
  box-shadow: var(--shadow-3); font-family: var(--font); font-size: 12px; line-height: 1.6;
}
.po-head {
  position: sticky; top: 0; z-index: 1; display: flex;
  align-items: flex-start; justify-content: space-between; gap: 8px;
  padding: 10px 12px; background: var(--surface-2); border-bottom: 1px solid var(--border);
}
.po-head strong { font-size: 13px; }
.po-name { display: block; font-size: 10.5px; color: var(--t3); }
.po-x { border: 0; background: transparent; color: var(--t3); font-size: 18px; line-height: 1; cursor: pointer; }
.po-body { padding: 10px 12px 12px; }
.po-warn, .po-sub { color: var(--t3); font-size: 10.5px; }
.po-current { display: grid; grid-template-columns: 1fr; gap: 4px; padding: 8px; background: var(--surface-2); border-radius: var(--radius-xs); }
.po-current div { display: flex; justify-content: space-between; gap: 8px; }
.po-current span { color: var(--t3); }
.po-current strong { font-weight: 600; }
.po-priority { margin: 8px 0; color: var(--t3); font-size: 10.5px; }
.po-priority .on { color: var(--accent); font-weight: 700; }
.po-pop section { margin-top: 10px; }
.po-pop h5 {
  display: flex; justify-content: space-between; margin: 0 0 6px;
  font-size: 11.5px; font-weight: 700; padding-bottom: 4px;
  border-bottom: 1px dashed var(--border);
}
.po-pop h5 .mono { font-size: 10.5px; font-weight: 500; color: var(--t3); }
.po-url { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--t3); font-size: 10.5px; }
.po-quotes { max-height: 160px; overflow-y: auto; }
.po-quote { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px; padding: 4px 0; border-bottom: 1px solid var(--border); font-size: 11px; }
.po-quote:last-child { border-bottom: 0; }
.po-quote .po-url { flex: 1 1 100%; }
.po-tag { background: var(--brand-50); color: var(--brand-600); border-radius: 3px; padding: 0 4px; font-size: 10px; }
.po-applied { color: var(--accent); font-size: 10px; }
.po-caveats { list-style: none; margin: 0; padding: 0; }
.po-caveats li { position: relative; padding-left: 12px; color: var(--t2); margin-bottom: 4px; font-size: 10.5px; }
.po-caveats li::before { content: '·'; position: absolute; left: 3px; color: var(--warning); }
.po-foot { margin-top: 10px; padding-top: 8px; border-top: 1px solid var(--border); color: var(--t3); font-size: 10px; }
</style>
