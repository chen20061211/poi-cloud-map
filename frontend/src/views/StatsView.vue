<template>
  <div class="stats-view">
    <!-- 加载 / 错误状态条 -->
    <div v-if="error" class="state-bar" role="alert">
      <span>{{ error }}</span>
      <button class="btn btn-ghost" title="重新加载统计数据" @click="loadAll">重试</button>
    </div>
    <div v-else-if="loading" class="state-bar" role="status" aria-live="polite">正在加载统计数据…</div>

    <div class="stats-grid">
      <div class="stat-card" role="region" aria-label="银行网点密度（按区县）">
        <h4>银行网点密度（按区县）</h4>
        <div class="chart-sum" v-if="!loading && bankDensity.length">
          <span>合计 <b>{{ total(bankDensity) }}</b> 家</span>
          <span class="chip">最高 {{ top(bankDensity).label }} · {{ top(bankDensity).count }}</span>
        </div>
        <div class="bar-chart" role="list" aria-label="银行网点密度">
          <template v-if="loading">
            <div v-for="n in 3" :key="n" class="bar-row skeleton-row" aria-hidden="true">
              <span class="sk-bar label"></span>
              <div class="bar-track"><div class="sk-bar fill"></div></div>
              <span class="sk-bar val"></span>
            </div>
          </template>
          <template v-else-if="bankDensity.length">
            <div class="axis" aria-hidden="true" title="条形按本图最高值归一，右侧为占总量比例">
              <span v-for="(t, i) in axisTicks(bankDensity)" :key="i">{{ t }}</span>
            </div>
            <div v-for="d in bankDensity" :key="d.district" class="bar-row" role="listitem">
              <span class="bar-label">{{ d.district }}</span>
              <div class="bar-track">
                <div class="bar-fill bank" :style="{ width: barWidth(d.count, bankDensity) }"></div>
              </div>
              <span class="bar-val" :title="`${d.district}：${d.count} 家，占全市 ${percent(d.count, bankDensity)}%`">
                {{ d.count }}<em>{{ percent(d.count, bankDensity) }}%</em>
              </span>
            </div>
          </template>
          <p v-else class="empty">暂时没有银行密度数据，触发抓取后即可查看</p>
        </div>
      </div>

      <!-- 小区价格分布：SVG 环图 + 联动图例 -->
      <div class="stat-card" role="region" aria-label="小区价格分布">
        <h4>小区价格分布</h4>
        <div class="chart-sum" v-if="!loading && priceDist.length">
          <span>合计 <b>{{ total(priceDist) }}</b> 个小区</span>
          <span class="chip">最多价位 {{ top(priceDist).label }} · {{ top(priceDist).count }}</span>
        </div>
        <div class="donut-wrap" role="list" aria-label="小区价格分布">
          <template v-if="loading">
            <div class="donut-skeleton" aria-hidden="true"></div>
          </template>
          <template v-else-if="donutSegs.length">
            <div class="donut-box">
              <svg viewBox="0 0 140 140" class="donut" aria-hidden="true">
                <circle cx="70" cy="70" r="52" class="donut-bg" />
                <circle
                  v-for="s in donutSegs"
                  :key="s.label"
                  cx="70" cy="70" r="52"
                  class="donut-seg"
                  :stroke="s.color"
                  :stroke-dasharray="`${s.len} ${donutC - s.len}`"
                  :stroke-dashoffset="s.offset"
                />
              </svg>
              <div class="donut-center">
                <b class="mono">{{ total(priceDist) }}</b>
                <span>小区</span>
              </div>
            </div>
            <div class="donut-legend" role="list">
              <div
                v-for="s in donutSegs"
                :key="s.label"
                class="legend-row"
                role="listitem"
                :title="`${s.label}：${s.count} 个小区，占 ${s.pct}%`"
              >
                <span class="lg-dot" :style="{ background: s.color }"></span>
                <span class="lg-label">{{ s.label }}</span>
                <span class="lg-count mono">{{ s.count }}</span>
                <span class="lg-pct mono">{{ s.pct }}%</span>
              </div>
            </div>
          </template>
          <p v-else class="empty">暂时没有价格分布数据，用户纠错补充后会更完整</p>
        </div>
        <p class="hint">均价依据双期公开月报锚点校准的板块价格带 + 小区特征加权，非官方成交价；点价格旁「来源」可查看完整登记，也可由用户纠错更正</p>
      </div>

      <!-- 查询热点区域：名次徽章 + 进度条 -->
      <div class="stat-card" role="region" aria-label="查询热点区域">
        <h4>查询热点区域</h4>
        <div class="chart-sum" v-if="!loading && hotRegions.length">
          <span>合计 <b>{{ total(hotRegions) }}</b> 次查询</span>
          <span class="chip">最热 {{ top(hotRegions).label }} · {{ top(hotRegions).count }}</span>
        </div>
        <div class="bar-chart hot-chart" role="list" aria-label="查询热点区域">
          <template v-if="loading">
            <div v-for="n in 3" :key="n" class="bar-row skeleton-row" aria-hidden="true">
              <span class="sk-bar label"></span>
              <div class="bar-track"><div class="sk-bar fill"></div></div>
              <span class="sk-bar val"></span>
            </div>
          </template>
          <template v-else-if="hotRegions.length">
            <div class="axis" aria-hidden="true" title="条形按本图最高值归一，右侧为占总量比例">
              <span v-for="(t, i) in axisTicks(hotRegions)" :key="i">{{ t }}</span>
            </div>
            <div v-for="(d, i) in hotRegions" :key="d.district" class="bar-row" role="listitem">
              <span class="rank-badge" :class="`r${i + 1}`" aria-hidden="true">{{ i + 1 }}</span>
              <span class="bar-label">{{ d.district }}</span>
              <div class="bar-track">
                <div class="bar-fill hot" :style="{ width: barWidth(d.count, hotRegions) }"></div>
              </div>
              <span class="bar-val" :title="`${d.district}：${d.count} 次查询，占 ${percent(d.count, hotRegions)}%`">
                {{ d.count }}<em>{{ percent(d.count, hotRegions) }}%</em>
              </span>
            </div>
          </template>
          <p v-else class="empty">还没有查询记录，热点区域会随着使用逐步产生</p>
        </div>
        <p class="hint"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M9.5 18h5M10.5 21h3M12 3a5.8 5.8 0 0 0-3.6 10.3c.8.7 1.1 1.4 1.1 2.2v.5h5v-.5c0-.8.3-1.5 1.1-2.2A5.8 5.8 0 0 0 12 3z"/></svg>热门区域将优先更新数据（查询驱动的运营闭环）</p>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, onMounted } from 'vue'
import { fetchBankDensity, fetchPriceDistribution, fetchHotRegions } from '../api/poi.js'

const bankDensity = ref([])
const priceDist = ref([])
const hotRegions = ref([])
const loading = ref(false)
const error = ref('')

onMounted(loadAll)

async function loadAll() {
  loading.value = true
  error.value = ''
  try {
    const [d1, d2, d3] = await Promise.all([
      fetchBankDensity('深圳'),
      fetchPriceDistribution('深圳'),
      fetchHotRegions(),
    ])
    bankDensity.value = d1.items || []
    priceDist.value = d2.items || []
    hotRegions.value = d3.items || []
  } catch (e) {
    error.value = '统计数据加载失败：' + (e?.message || '网络异常，请稍后重试')
    bankDensity.value = []
    priceDist.value = []
    hotRegions.value = []
  } finally {
    loading.value = false
  }
}

function barWidth(count, arr) {
  const max = Math.max(...arr.map((d) => d.count), 1)
  return `${Math.max((count / max) * 100, 2)}%`
}

// 条长按「本图最高值」归一，轴刻度必须同口径给出绝对数量。
// 旧版轴写死 0/25/50/75/100%，会被读成占总量百分比，与右侧的
// percent()（占总量）互相矛盾：最高项条长 100% 却标着 30%。
function axisTicks(arr) {
  const max = Math.max(...arr.map((d) => d.count), 1)
  return [0, 0.25, 0.5, 0.75, 1].map((f) => String(Math.round(max * f)))
}

// 三个图表的数据结构不同（district / range / district），统一取展示标签
function labelOf(d) {
  return d.district || d.range || ''
}

function total(arr) {
  return arr.reduce((sum, d) => sum + (d.count || 0), 0)
}

function top(arr) {
  if (!arr.length) return { label: '', count: 0 }
  let best = arr[0]
  for (const d of arr) {
    if ((d.count || 0) > (best.count || 0)) best = d
  }
  return { label: labelOf(best), count: best.count || 0 }
}

// 占比用于坐标轴刻度对齐与 tooltip，分母为 0 时按 1 兜底避免 NaN
function percent(count, arr) {
  const sum = total(arr) || 1
  return Math.round(((count || 0) / sum) * 100)
}

// ============ 价格分布环图（手写 SVG，零依赖） ============
// 半径 52 的圆周长；各分段用 stroke-dasharray 画弧，dashoffset 累计偏移。
// 前三/四分位数区间色与热力图同语言（蓝→青→黄→橙→红），低段用中性蓝灰。
const donutC = 2 * Math.PI * 52
const DONUT_COLORS = ['#94a3b8', '#3b82f6', '#0d9488', '#f59e0b', '#dc2626']
const donutSegs = computed(() => {
  const sum = total(priceDist.value)
  if (!sum) return []
  let acc = 0 // 已占弧长，用于下一段的负向偏移
  return priceDist.value.map((d, i) => {
    const frac = (d.count || 0) / sum
    const len = frac * donutC
    const seg = {
      label: d.range,
      count: d.count || 0,
      pct: Math.round(frac * 100),
      color: DONUT_COLORS[i % DONUT_COLORS.length],
      len,
      // dashoffset 越大弧越往逆时针退：-acc 让各段顺次排列
      offset: -acc,
    }
    acc += len
    return seg
  })
})
</script>

<style scoped>
.stats-view { display: flex; flex-direction: column; height: 100%; overflow-y: auto; min-width: 0; }
.state-bar {
  margin-bottom: 16px;
  padding: 10px 14px;
  border-radius: var(--radius-sm);
  font-size: 13px;
  background: var(--surface);
  border: 1px solid var(--border);
  color: var(--t2);
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  word-break: break-word;
}
.state-bar[role="alert"] { border-color: var(--danger); color: var(--danger); }
.btn:disabled { opacity: 0.55; cursor: not-allowed; }
.stats-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 16px; }
.stat-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 18px;
  box-shadow: var(--shadow-1);
  min-width: 0;
}
/* 卡片标题：左侧信号条 */
.stat-card h4 {
  position: relative;
  font-size: 14px;
  letter-spacing: 0.02em;
  margin-bottom: 14px;
  padding-left: 10px;
}
.stat-card h4::before {
  content: "";
  position: absolute;
  left: 0;
  top: 2px;
  bottom: 2px;
  width: 3px;
  border-radius: 2px;
  background: var(--brand);
}
/* 图表摘要：总量 + 峰值，先给结论再看图形 */
.chart-sum {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--t2);
  margin-bottom: 14px;
}
.chart-sum b {
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  font-size: 15px;
  color: var(--t1);
}
.chart-sum .chip {
  background: var(--surface-muted);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 2px 8px;
  color: var(--t2);
}
.bar-chart { display: flex; flex-direction: column; gap: 10px; }
/* 刻度尺与条形对齐：label 70 + gap 10 ｜ track ｜ gap 10 + val 86 */
.axis {
  display: flex;
  justify-content: space-between;
  margin-left: 80px;
  margin-right: 96px;
  font-size: 10.5px;
  color: var(--t3);
}
/* 热点区每行多一枚 20px 名次徽章 + 10px 间距，刻度尺要一起右移才对齐条形 */
.hot-chart .axis { margin-left: 110px; }
.bar-row { display: flex; align-items: center; gap: 10px; min-width: 0; }
.bar-label { width: 70px; font-size: 12.5px; color: var(--t2); text-align: right; flex-shrink: 0; word-break: break-word; }
.bar-track {
  flex: 1;
  min-width: 0;
  height: 14px;
  background-color: var(--surface-muted);
  /* 25% 一条淡参考线，读数时有基准 */
  background-image: repeating-linear-gradient(
    to right,
    transparent 0 25%,
    rgba(15, 23, 42, 0.07) 25% calc(25% + 1px)
  );
  border-radius: 7px;
  overflow: hidden;
}
/* 渐变圆角条：银行=品蓝渐变，热点=琥珀渐变 */
.bar-fill {
  height: 100%;
  border-radius: 7px;
  transition: width 0.5s cubic-bezier(0.22, 1, 0.36, 1);
}
.bar-fill.bank {
  background: linear-gradient(90deg, var(--brand-400), var(--brand));
}
.bar-fill.hot {
  background: linear-gradient(90deg, #fbbf24, var(--series-hot));
}
/* 热点名次徽章：1 金 2 银 3 铜，其余灰 */
.rank-badge {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 11px;
  font-weight: 700;
  flex-shrink: 0;
  color: #fff;
  background: var(--t4);
}
.rank-badge.r1 { background: linear-gradient(135deg, #fbbf24, #d97706); }
.rank-badge.r2 { background: linear-gradient(135deg, #cbd5e1, #94a3b8); }
.rank-badge.r3 { background: linear-gradient(135deg, #d6a06a, #b45309); }
.bar-val {
  width: 86px;
  display: flex;
  justify-content: flex-end;
  align-items: baseline;
  gap: 4px;
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  font-size: 12px;
  color: var(--t2);
  flex-shrink: 0;
}
.bar-val em { font-style: normal; font-size: 10.5px; color: var(--t3); }
.empty { text-align: center; color: var(--t3); padding: 20px; font-size: 13px; }
.hint { font-size: 12px; color: var(--t3); margin-top: 12px; }
/* 行内小图标 */
.ico { width: 13px; height: 13px; margin-right: 4px; vertical-align: -2px; stroke: var(--t3); fill: none; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }

/* ============ 价格分布环图 ============ */
.donut-wrap {
  display: flex;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
}
.donut-box { position: relative; width: 140px; height: 140px; flex-shrink: 0; }
.donut { width: 100%; height: 100%; transform: rotate(-90deg); /* 12 点方向起步 */ }
.donut-bg { fill: none; stroke: var(--surface-muted); stroke-width: 16; }
.donut-seg {
  fill: none;
  stroke-width: 16;
  transition: stroke-dasharray 0.6s cubic-bezier(0.22, 1, 0.36, 1);
}
.donut-center {
  position: absolute;
  inset: 0;
  display: grid;
  place-content: center;
  text-align: center;
}
.donut-center b { font-size: 20px; color: var(--t1); line-height: 1.1; }
.donut-center span { font-size: 11px; color: var(--t3); }
.donut-legend { flex: 1; min-width: 150px; display: flex; flex-direction: column; gap: 6px; }
.legend-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--t2);
  padding: 3px 4px;
  border-radius: 6px;
}
.legend-row:hover { background: var(--surface-muted); }
.lg-dot { width: 10px; height: 10px; border-radius: 3px; flex-shrink: 0; }
.lg-label { flex: 1; }
.lg-count { color: var(--t1); font-weight: 600; }
.lg-pct { color: var(--t3); width: 36px; text-align: right; }
/* 环图加载骨架 */
.donut-skeleton {
  width: 140px;
  height: 140px;
  border-radius: 50%;
  border: 16px solid var(--surface-muted);
  animation: sk 1.2s ease infinite;
}

/* 加载骨架 */
.skeleton-row .sk-bar {
  display: block;
  border-radius: 6px;
  background: linear-gradient(90deg, var(--surface-muted) 25%, var(--surface-2) 50%, var(--surface-muted) 75%);
  background-size: 200% 100%;
  animation: sk 1.2s ease infinite;
}
.sk-bar.label { width: 70px; height: 12px; flex-shrink: 0; }
.sk-bar.fill { width: 60%; height: 100%; }
.sk-bar.val { width: 36px; height: 12px; flex-shrink: 0; }
@keyframes sk { from { background-position: 200% 0; } to { background-position: -200% 0; } }

@media (max-width: 768px) {
  /* 窄屏改单列，避免 minmax(320px) 造成横向溢出 */
  .stats-grid { grid-template-columns: minmax(0, 1fr); }
  .bar-label { width: 56px; }
  .axis { margin-left: 66px; margin-right: 96px; }
  /* 窄屏：徽章 20 + gap 10 + 标签 48 + gap 10 = 88 */
  .hot-chart .axis { margin-left: 88px; }
  .rank-badge + .bar-label { width: 48px; }
  .stat-card { padding: 14px; }
}
</style>
