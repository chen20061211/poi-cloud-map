<template>
  <span class="ps-wrap" :class="{ compact }">
    <button
      ref="btn"
      type="button"
      class="ps-badge"
      :class="{ active: open }"
      :title="`${info.badge} · 点击查看完整来源与口径`"
      aria-haspopup="dialog"
      :aria-expanded="open"
      @click.stop="toggle"
    >
      <svg class="ps-ico" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="9" />
        <path d="M12 11v5M12 8h.01" />
      </svg>
      <span>{{ info.badge }}</span>
      <span v-if="info.period" class="ps-period mono">{{ info.period }}</span>
    </button>

    <!-- Teleport 到 body：地图信息卡有 overflow-y:auto，浮层放里面会被裁切。
         fixed 定位按徽章位置摆放，下方空间不足时改贴上方。 -->
    <Teleport to="body">
      <div
        v-if="open"
        class="ps-pop"
        data-overlay
        :style="popStyle"
        role="dialog"
        aria-label="房价数据来源与口径"
        @click.stop
      >
        <header class="ps-head">
          <div>
            <strong>房价数据来源</strong>
            <span v-if="info.baselineId" class="ps-id mono">{{ info.baselineId }}</span>
          </div>
          <button type="button" class="ps-x" aria-label="关闭来源卡" @click.stop="open = false">×</button>
        </header>

        <div class="ps-body">
          <p class="ps-headline">{{ info.headline }}</p>
          <p v-if="!info.loaded" class="ps-warn">未读到后端来源登记，此处不展示任何未经登记的数值。</p>
          <!-- P2：锚点过期警告（账龄自锚点所在月月末起算，超过 45 天即过期；
               未过期时不显示，避免常驻噪音；文案与下期刷新日均来自后端登记） -->
          <p v-if="info.staleness.stale" class="ps-warn">
            {{ info.staleness.warning }}下期刷新应在 {{ info.staleness.nextRefreshDue }} 前完成。
          </p>

          <template v-if="info.loaded">
            <section v-if="info.anchors.length">
              <h5>
                双期公开锚点
                <span v-if="info.factor" class="mono">校准系数 {{ info.factor }}</span>
              </h5>
              <div v-for="a in info.anchors" :key="a.period" class="ps-anchor">
                <div class="ps-anchor-top">
                  <span class="ps-tag mono">{{ a.period }}</span>
                  <span class="mono">{{ a.value }}</span>
                </div>
                <a v-if="a.url" :href="a.url" target="_blank" rel="noopener noreferrer">{{ a.source }} ↗</a>
                <span v-else>{{ a.source }}</span>
                <small>{{ a.role }}</small>
              </div>
            </section>

            <section v-if="info.sources.length">
              <h5>来源清单 <span class="mono">{{ info.sources.length }} 条</span></h5>
              <ul class="ps-sources">
                <li v-for="s in info.sources" :key="s.layer + s.name">
                  <span class="ps-layer" :class="`lv-${s.layer.toLowerCase()}`">{{ s.layer }}</span>
                  <div>
                    <a v-if="s.url" :href="s.url" target="_blank" rel="noopener noreferrer">{{ s.name }} ↗</a>
                    <span v-else class="ps-local">{{ s.name }}</span>
                    <small>提供：{{ s.provides }}</small>
                    <small class="ps-not">不提供：{{ s.notProvides }}</small>
                  </div>
                </li>
              </ul>
            </section>

            <section v-if="info.caveats.length">
              <h5>口径边界</h5>
              <ul class="ps-caveats">
                <li v-for="(c, i) in info.caveats" :key="i">{{ c }}</li>
              </ul>
            </section>

            <footer class="ps-foot">
              完整登记：<span class="mono">{{ info.docPath }}</span><br />
              可复核：<span class="mono">GET /api/poi/price-baseline</span>
            </footer>
          </template>
        </div>
      </div>
    </Teleport>
  </span>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { fetchPriceBaseline } from '../api/poi.js'
import { formatPriceSource } from '../utils/priceSource.js'

defineProps({
  compact: { type: Boolean, default: false },
})

const btn = ref(null)
const open = ref(false)
const view = ref(null)
const popStyle = ref({})
let alive = true

const info = computed(() => formatPriceSource(view.value))

// 模块级 promise 缓存放在 api 层：地图 / 列表 / 统计页共用一次请求，
// 失败时缓存会清空，下次点开还能重试。
onMounted(() => {
  fetchPriceBaseline()
    .then((v) => { if (alive) view.value = v })
    .catch(() => { /* 兜底文案已由 formatPriceSource 提供，不打断页面 */ })
})

function place() {
  const r = btn.value?.getBoundingClientRect?.()
  const vw = window.innerWidth || 1440
  const vh = window.innerHeight || 900
  const width = Math.min(340, vw - 16)
  const left = Math.max(8, Math.min(r ? r.left : 8, vw - width - 8))
  const style = { left: `${Math.round(left)}px`, width: `${width}px` }
  if (!r) {
    style.top = '16px'
  } else if (r.bottom + 260 <= vh - 8) {
    style.top = `${Math.round(r.bottom + 8)}px`
  } else {
    // 下方空间不足：贴到徽章上方，用 bottom 定位避免依赖浮层实际高度
    style.bottom = `${Math.round(Math.max(8, vh - r.top + 8))}px`
  }
  popStyle.value = style
}

function toggle(e) {
  e?.stopPropagation?.()
  if (open.value) {
    open.value = false
    return
  }
  place()
  open.value = true
}

// 点浮层外 / 按 Esc 收起；浮层内部与徽章自身不算「点空白」。
function onDocClick(e) {
  if (!open.value) return
  const t = e.target
  if (t?.closest?.('.ps-pop') || btn.value?.contains?.(t)) return
  open.value = false
}
function onKeyDown(e) {
  if (e.key === 'Escape' && open.value) open.value = false
}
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
.ps-wrap { display: inline-flex; align-items: center; }

.ps-badge {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: 10.5px;
  font-weight: 500;
  line-height: 1.5;
  color: var(--accent);
  background: var(--accent-50);
  border: 1px solid rgba(13, 148, 136, 0.3);
  border-radius: var(--radius-xs);
  padding: 0 6px;
  cursor: pointer;
  white-space: nowrap;
  font-family: var(--font);
  transition: background 0.16s ease, border-color 0.16s ease;
}
.ps-badge:hover, .ps-badge.active {
  background: rgba(13, 148, 136, 0.16);
  border-color: rgba(13, 148, 136, 0.5);
}
.ps-ico {
  width: 11px; height: 11px; flex: none;
  stroke: currentColor; fill: none; stroke-width: 1.8;
  stroke-linecap: round; stroke-linejoin: round;
}
.ps-period { font-size: 10px; color: var(--t3); }
.compact .ps-badge { font-size: 10px; }

/* Teleport 到 body 后 scoped 样式不生效，见下方全局块 */
</style>

<style>
/* 浮层挂在 body 下，需要非 scoped 选择器；类名统一加 ps- 前缀避免污染。 */
.ps-pop {
  position: fixed;
  z-index: 60;
  max-height: min(60vh, 420px);
  overflow-y: auto;
  background: var(--surface);
  color: var(--t1);
  border: 1px solid var(--border-strong);
  border-radius: var(--radius);
  box-shadow: var(--shadow-3);
  font-family: var(--font);
  font-size: 12px;
  line-height: 1.6;
}
.ps-head {
  position: sticky; top: 0; z-index: 1;
  display: flex; align-items: flex-start; justify-content: space-between; gap: 8px;
  padding: 10px 12px;
  background: var(--surface-2);
  border-bottom: 1px solid var(--border);
}
.ps-head strong { font-size: 13px; }
.ps-id { display: block; font-size: 10.5px; color: var(--t3); margin-top: 2px; }
.ps-x {
  border: 0; background: transparent; color: var(--t3);
  font-size: 18px; line-height: 1; cursor: pointer; padding: 0 2px;
}
.ps-x:hover { color: var(--t1); }
.ps-body { padding: 10px 12px 12px; }
.ps-headline { margin: 0 0 10px; color: var(--t2); }
.ps-warn { margin: 0; color: var(--warning); }
.ps-pop section { margin-top: 10px; }
.ps-pop h5 {
  display: flex; align-items: baseline; justify-content: space-between; gap: 8px;
  margin: 0 0 6px; font-size: 11.5px; font-weight: 700; color: var(--t1);
  padding-bottom: 4px; border-bottom: 1px dashed var(--border);
}
.ps-pop h5 .mono { font-size: 10.5px; font-weight: 500; color: var(--t3); }
.ps-anchor { padding: 4px 0 6px; border-bottom: 1px solid var(--border); }
.ps-anchor:last-child { border-bottom: 0; }
.ps-anchor-top { display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; }
.ps-tag {
  background: var(--brand-50); color: var(--brand-600);
  border-radius: 3px; padding: 0 4px; font-size: 10.5px;
}
.ps-anchor a, .ps-sources a { color: var(--brand-600); text-decoration: none; }
.ps-anchor a:hover, .ps-sources a:hover { text-decoration: underline; }
.ps-pop small { display: block; color: var(--t3); font-size: 10.5px; }
.ps-sources, .ps-caveats { list-style: none; margin: 0; padding: 0; }
.ps-sources li { display: flex; gap: 6px; padding: 5px 0; border-bottom: 1px solid var(--border); }
.ps-sources li:last-child { border-bottom: 0; }
.ps-layer {
  flex: none; height: 16px; line-height: 16px; padding: 0 4px;
  border-radius: 3px; font-size: 10px; font-weight: 700; color: #fff;
  background: var(--t4);
}
.ps-layer.lv-l1 { background: var(--brand); }
.ps-layer.lv-l2 { background: var(--accent); }
.ps-local { color: var(--t2); }
.ps-not { color: var(--warning) !important; }
.ps-caveats li { position: relative; padding-left: 12px; color: var(--t2); margin-bottom: 4px; }
.ps-caveats li::before { content: '·'; position: absolute; left: 3px; color: var(--warning); }
.ps-foot {
  margin-top: 10px; padding-top: 8px;
  border-top: 1px solid var(--border);
  color: var(--t3); font-size: 10.5px;
}
</style>
