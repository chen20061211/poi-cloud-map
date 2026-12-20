<template>
  <Teleport to="body">
    <!-- 底部悬浮评估胶囊 -->
    <Transition name="pill-pop">
      <div v-if="compareList.length && !compareOpen" class="cmp-pill" data-overlay role="region" aria-label="候选社区横向评估栏">
        <span class="cmp-count">候选评估 {{ compareList.length }}/{{ MAX_COMPARE }}</span>
        <span class="cmp-names">{{ compareList.map((c) => c.name).join(' vs ') }}</span>
        <button type="button" class="btn btn-primary cmp-go" @click="openCompare">横向评估</button>
        <button type="button" class="cmp-clear" title="清空候选列表" @click="clearCompare">清空</button>
      </div>
    </Transition>

    <!-- 并排对比抽屉弹窗 -->
    <Transition name="modal-fade">
      <div
        v-if="compareOpen"
        class="cmp-mask"
        data-overlay
        role="dialog"
        aria-modal="true"
        aria-label="候选社区横向评估"
        @click.self="compareOpen = false"
      >
        <div class="cmp-card">
          <header class="cmp-head">
            <h3>候选社区横向评估（{{ compareList.length }}/{{ MAX_COMPARE }}）</h3>
            <div class="cmp-head-actions">
              <button type="button" class="btn btn-ghost" @click="clearCompare">清空</button>
              <button type="button" class="cmp-close" aria-label="关闭评估" @click="compareOpen = false">×</button>
            </div>
          </header>

          <div v-if="compareList.length === 1" class="cmp-single-tip" role="note">
            再加入 1~2 个社区即可并排对比
          </div>
          <div v-else-if="hasMixedPriceOrigins" class="cmp-single-tip warn" role="note">
            不同价格来源混排，已关闭价格最优标注
          </div>

        <!-- SVG 五维雷达图（≥2 个社区时展示） -->
        <div v-if="compareList.length >= 2 && radar.series.length" class="cmp-radar-box" role="region" aria-label="五维能力雷达对比">
          <svg :viewBox="`0 0 ${radar.size} ${radar.size}`" class="cmp-radar-svg" aria-hidden="true">
            <polygon
              v-for="(pts, idx) in radar.rings"
              :key="'ring-' + idx"
              :points="pts"
              class="radar-ring"
            />
            <line
              v-for="ax in radar.axes"
              :key="'ax-' + ax.key"
              :x1="ax.x1" :y1="ax.y1" :x2="ax.x2" :y2="ax.y2"
              class="radar-axis"
            />
            <polygon
              v-for="s in radar.series"
              :key="'poly-' + s.id"
              :points="s.points"
              :stroke="s.color"
              :fill="s.fill"
              stroke-width="2"
            />
            <g v-for="s in radar.series" :key="'dots-' + s.id">
              <circle
                v-for="(d, di) in s.dots"
                :key="di"
                :cx="d.x" :cy="d.y" r="3"
                :fill="s.color"
              />
            </g>
            <text
              v-for="ax in radar.axes"
              :key="'lbl-' + ax.key"
              :x="ax.lx" :y="ax.ly"
              text-anchor="middle"
              dominant-baseline="central"
              class="radar-label"
            >
              {{ ax.label }}
            </text>
          </svg>
            <div class="cmp-radar-legend">
              <div v-for="s in radar.series" :key="'lg-' + s.id" class="rl-item">
                <span class="rl-dot" :style="{ background: s.color }"></span>
                <span class="rl-name">{{ s.name }}</span>
              </div>
            </div>
        </div>

        <div class="cmp-table-wrap">
          <table class="cmp-table">
            <thead>
              <tr>
                <th class="dim-col">评估维度</th>
                <th v-for="c in compareList" :key="c.id" class="item-col">
                  <div class="col-title">{{ c.name }}</div>
                  <div class="col-sub">{{ c.district || '未知区县' }}</div>
                </th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td class="dim-col">客群均价基准</td>
                <td v-for="c in compareList" :key="c.id" :class="{ best: isBestPrice(c) }">
                  <strong class="mono">{{ c.avg_price ? `${formatWan(c.avg_price)} 万/㎡` : '暂无' }}</strong>
                  <span v-if="c.avg_price" class="origin-tag" :class="priceOriginMeta(c).cls">{{ priceOriginMeta(c).label }}</span>
                  <span v-if="isBestPrice(c)" class="best-tag">同口径最低</span>
                </td>
              </tr>
              <tr>
                <td class="dim-col">1km 金融饱和度</td>
                <td v-for="c in compareList" :key="c.id" :class="{ best: isBestScore(c) }">
                  <template v-if="scores[c.id]">
                    <strong class="mono">{{ scores[c.id].score }} 分</strong>
                    <span class="sub-tag">{{ scores[c.id].grade }}</span>
                    <span v-if="isBestScore(c)" class="best-tag">覆盖最高</span>
                  </template>
                  <span v-else class="muted">计算中…</span>
                </td>
              </tr>
              <tr>
                <td class="dim-col">1km 竞对网点</td>
                <td v-for="c in compareList" :key="c.id">
                  <template v-if="scores[c.id]">
                    <span class="mono">{{ scores[c.id].bank_count }} 家（{{ scores[c.id].brand_count }} 品牌）</span>
                  </template>
                  <span v-else class="muted">—</span>
                </td>
              </tr>
              <tr>
                <td class="dim-col">最近银行</td>
                <td v-for="c in compareList" :key="c.id">
                  <template v-if="scores[c.id]?.nearest_bank">
                    {{ scores[c.id].nearest_bank }}
                    <span class="muted mono">({{ Math.round(scores[c.id].nearest_distance_m || 0) }}m)</span>
                  </template>
                  <span v-else class="muted">1km 内暂无</span>
                </td>
              </tr>
              <tr>
                <td class="dim-col">建成年份</td>
                <td v-for="c in compareList" :key="c.id" :class="{ best: isNewestYear(c) }">
                  <span class="mono">{{ c.built_year ? `${c.built_year} 年` : '暂无' }}</span>
                  <span v-if="isNewestYear(c)" class="best-tag">较新</span>
                </td>
              </tr>
              <tr>
                <td class="dim-col">物业费</td>
                <td v-for="c in compareList" :key="c.id" :class="{ best: isLowestFee(c) }">
                  <span class="mono">{{ c.property_fee ? `${c.property_fee} 元/㎡·月` : '暂无' }}</span>
                  <span v-if="isLowestFee(c)" class="best-tag">更低</span>
                </td>
              </tr>
              <tr>
                <td class="dim-col">操作</td>
                <td v-for="c in compareList" :key="c.id">
                  <div class="col-ops">
                    <button
                      v-if="c.lng && c.lat"
                      type="button"
                      class="link-btn"
                      @click="locate(c)"
                    >
                      地图定位
                    </button>
                    <a
                      v-if="amapNavUrl(c)"
                      class="link-btn"
                      :href="amapNavUrl(c)"
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      导航
                    </a>
                    <button type="button" class="link-btn danger" @click="removeCompare(c.id)">移除</button>
                  </div>
                </td>
              </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup>
import { computed, onBeforeUnmount, reactive, watch } from 'vue'
import { fetchFinanceScore } from '../api/poi.js'
import { useFavorites } from '../composables/useFavorites.js'
import { useSitePlans } from '../composables/useSitePlans.js'
import { formatWan } from '../utils/formatUnits.js'
import { amapNavUrl } from '../utils/mapActions.js'
import { buildCompareRadar } from '../utils/compareRadar.js'
import { lockScroll, unlockScroll } from '../utils/scrollLock.js'

const { compareList, compareOpen, removeCompare, clearCompare, MAX_COMPARE } = useFavorites()
const { planDrawerOpen } = useSitePlans()
function openCompare() {
  planDrawerOpen.value = false
  compareOpen.value = true
}
const scores = reactive({})
const radar = computed(() => buildCompareRadar(compareList.value, scores, 220))

async function loadMissingScores() {
  const pending = compareList.value.filter((c) => !scores[c.id])
  await Promise.all(
    pending.map(async (c) => {
      try {
        scores[c.id] = await fetchFinanceScore(c.id, 1000)
      } catch {
        scores[c.id] = { score: 0, grade: '暂无', bank_count: 0, brand_count: 0, nearest_bank: null }
      }
    }),
  )
}

// 价格来源分级：真实价（人工核实 / 合规实采）绝不与估算价 / 演示价混排标「更实惠」
function priceOriginMeta(c) {
  if (c?.is_demo_seed) return { tier: 'demo', label: '演示样本', cls: 't-demo' }
  const origin = c?.price_origin || c?.source || ''
  if (origin === 'user_verified') return { tier: 'real', label: '人工核实', cls: 't-real' }
  if (origin === 'crawled') return { tier: 'real', label: '合规实采', cls: 't-real' }
  return { tier: 'estimated', label: '公开基准预估', cls: 't-est' }
}

const pricedItems = computed(() => compareList.value.filter((x) => Number(x.avg_price) > 0))
const priceTiers = computed(() => new Set(pricedItems.value.map((x) => priceOriginMeta(x).tier)))
const hasMixedPriceOrigins = computed(() => priceTiers.value.size > 1)

function isBestPrice(c) {
  if (pricedItems.value.length < 2 || hasMixedPriceOrigins.value) return false
  if (priceOriginMeta(c).tier === 'demo') return false
  const vals = pricedItems.value.map((x) => Number(x.avg_price))
  return Number(c.avg_price) === Math.min(...vals)
}

function isBestScore(c) {
  const vals = compareList.value.map((x) => scores[x.id]?.score).filter((n) => typeof n === 'number')
  return vals.length >= 2 && scores[c.id]?.score === Math.max(...vals) && Math.max(...vals) > 0
}

function isNewestYear(c) {
  const vals = compareList.value.map((x) => Number(x.built_year)).filter((n) => n > 0)
  return vals.length >= 2 && Number(c.built_year) === Math.max(...vals)
}

function isLowestFee(c) {
  const vals = compareList.value.map((x) => Number(x.property_fee)).filter((n) => n > 0)
  return vals.length >= 2 && Number(c.property_fee) === Math.min(...vals)
}

function locate(c) {
  compareOpen.value = false
  window.dispatchEvent(new CustomEvent('poi:focus-poi', { detail: { ...c, type: 'community' } }))
}

function onKeyDown(e) {
  if (e.key === 'Escape' && compareOpen.value) {
    e.stopPropagation()
    compareOpen.value = false
  }
}

let locked = false
function setLocked(on) {
  if (on && !locked) {
    lockScroll()
    locked = true
  } else if (!on && locked) {
    unlockScroll()
    locked = false
  }
}

watch(compareOpen, (isOpen) => {
  setLocked(isOpen)
  if (isOpen) {
    loadMissingScores()
    document.addEventListener('keydown', onKeyDown, true)
  } else {
    document.removeEventListener('keydown', onKeyDown, true)
  }
})

watch(
  () => compareList.value.length,
  () => {
    if (compareOpen.value) loadMissingScores()
  },
)

onBeforeUnmount(() => {
  setLocked(false)
  document.removeEventListener('keydown', onKeyDown, true)
})
</script>

<style scoped>
.cmp-pill {
  position: fixed;
  left: 18px;
  bottom: 22px;
  z-index: 86;
  display: flex;
  align-items: center;
  gap: 10px;
  max-width: min(560px, calc(100vw - 36px));
  padding: 8px 14px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.98);
  border: 1px solid rgba(37, 99, 235, 0.28);
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.16);
  font-size: 12.5px;
}
.cmp-count {
  font-weight: 700;
  color: var(--brand);
  white-space: nowrap;
}
.cmp-names {
  color: var(--t2);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 240px;
}
.cmp-go { padding: 5px 12px; font-size: 12px; white-space: nowrap; }
.cmp-clear {
  background: transparent;
  color: var(--t3);
  font-size: 12px;
  white-space: nowrap;
}
.cmp-clear:hover { color: var(--danger); }

.cmp-mask {
  position: fixed;
  inset: 0;
  z-index: 92;
  background: rgba(15, 23, 42, 0.42);
  backdrop-filter: blur(4px);
  display: grid;
  place-items: center;
  padding: 16px;
}
.cmp-card {
  width: min(820px, 100%);
  max-height: 86vh;
  display: flex;
  flex-direction: column;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 16px;
  box-shadow: 0 22px 54px rgba(15, 23, 42, 0.24);
  padding: 20px;
}
.cmp-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}
.cmp-head h3 { font-size: 16px; font-weight: 700; color: var(--t1); }
.cmp-head p { font-size: 12px; color: var(--t3); margin-top: 3px; }
.cmp-head-actions { display: flex; align-items: center; gap: 8px; }
.cmp-close {
  width: 32px;
  height: 32px;
  border-radius: 9px;
  background: transparent;
  color: var(--t3);
  font-size: 18px;
  display: grid;
  place-items: center;
  transition: background 0.16s var(--ease-out), color 0.16s var(--ease-out);
}
.cmp-close:hover { background: var(--surface-muted); color: var(--t1); }
.cmp-single-tip {
  margin-bottom: 12px;
  padding: 9px 12px;
  border-radius: 10px;
  font-size: 12px;
  color: var(--brand);
  background: rgba(37, 99, 235, 0.06);
  border: 1px solid rgba(37, 99, 235, 0.16);
}
.cmp-single-tip.warn {
  color: #b45309;
  background: rgba(245, 158, 11, 0.08);
  border-color: rgba(245, 158, 11, 0.25);
}
.origin-tag {
  display: inline-block;
  margin-left: 6px;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 500;
}
.origin-tag.t-real { color: #0f766e; background: rgba(13, 148, 136, 0.12); }
.origin-tag.t-est { color: #b45309; background: rgba(245, 158, 11, 0.12); }
.origin-tag.t-demo { color: #64748b; background: rgba(148, 163, 184, 0.18); }

.cmp-table-wrap { overflow: auto; }
.cmp-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.cmp-table th, .cmp-table td {
  padding: 10px 12px;
  border-bottom: 1px solid var(--border);
  text-align: left;
  vertical-align: top;
}
.dim-col { width: 110px; font-weight: 600; color: var(--t2); background: var(--surface-muted); white-space: nowrap; }
.item-col { min-width: 170px; }
.col-title { font-weight: 700; color: var(--t1); font-size: 14px; }
.col-sub { font-size: 11.5px; color: var(--t3); font-weight: 400; margin-top: 2px; }
.cmp-table td.best { background: rgba(22, 163, 74, 0.06); }
.best-tag {
  display: inline-block;
  margin-left: 6px;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 600;
  color: #15803d;
  background: rgba(22, 163, 74, 0.14);
}
.sub-tag {
  margin-left: 5px;
  font-size: 11.5px;
  color: var(--brand);
}
.muted { color: var(--t3); font-size: 12px; }
.col-ops { display: flex; gap: 12px; }
.link-btn { background: transparent; color: var(--brand); font-size: 12px; font-weight: 500; padding: 0; }
.link-btn:hover { text-decoration: underline; }
.link-btn.danger { color: var(--danger); }
.cmp-radar-box {
  margin-top: 12px;
  padding: 10px 14px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: #fafcff;
  display: flex;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
}
.cmp-radar-svg {
  width: 210px;
  height: 210px;
  flex-shrink: 0;
}
.radar-ring { fill: none; stroke: #cbd5e1; stroke-width: 1; }
.radar-axis { stroke: #cbd5e1; stroke-width: 1; stroke-dasharray: 2 2; }
.radar-label { font-size: 10.5px; fill: var(--t2); font-weight: 600; }
.cmp-radar-legend {
  flex: 1;
  min-width: 180px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.rl-item { display: flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 600; color: var(--t1); }
.rl-dot { width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; }
.rl-hint { margin: 4px 0 0; font-size: 11.5px; color: var(--t3); line-height: 1.45; }
</style>
