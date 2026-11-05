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
            <div class="axis" aria-hidden="true">
              <span>0</span><span>25%</span><span>50%</span><span>75%</span><span>100%</span>
            </div>
            <div v-for="d in bankDensity" :key="d.district" class="bar-row" role="listitem">
              <span class="bar-label">{{ d.district }}</span>
              <div class="bar-track">
                <div class="bar-fill" :style="{ width: barWidth(d.count, bankDensity) }"></div>
              </div>
              <span class="bar-val" :title="`${d.district}：${d.count} 家，占全市 ${percent(d.count, bankDensity)}%`">
                {{ d.count }}<em>{{ percent(d.count, bankDensity) }}%</em>
              </span>
            </div>
          </template>
          <p v-else class="empty">暂时没有银行密度数据，触发抓取后即可查看</p>
        </div>
      </div>

      <div class="stat-card" role="region" aria-label="小区价格分布">
        <h4>小区价格分布</h4>
        <div class="chart-sum" v-if="!loading && priceDist.length">
          <span>合计 <b>{{ total(priceDist) }}</b> 个小区</span>
          <span class="chip">最多价位 {{ top(priceDist).label }} · {{ top(priceDist).count }}</span>
        </div>
        <div class="bar-chart" role="list" aria-label="小区价格分布">
          <template v-if="loading">
            <div v-for="n in 3" :key="n" class="bar-row skeleton-row" aria-hidden="true">
              <span class="sk-bar label"></span>
              <div class="bar-track"><div class="sk-bar fill"></div></div>
              <span class="sk-bar val"></span>
            </div>
          </template>
          <template v-else-if="priceDist.length">
            <div class="axis" aria-hidden="true">
              <span>0</span><span>25%</span><span>50%</span><span>75%</span><span>100%</span>
            </div>
            <div v-for="d in priceDist" :key="d.range" class="bar-row" role="listitem">
              <span class="bar-label">{{ d.range }}</span>
              <div class="bar-track">
                <div class="bar-fill price" :style="{ width: barWidth(d.count, priceDist) }"></div>
              </div>
              <span class="bar-val" :title="`${d.range}：${d.count} 个小区，占 ${percent(d.count, priceDist)}%`">
                {{ d.count }}<em>{{ percent(d.count, priceDist) }}%</em>
              </span>
            </div>
            <p class="hint">均价为按区县基准价与小区特征测算的参考值，非官方成交价，可由用户纠错更正</p>
          </template>
          <p v-else class="empty">暂时没有价格分布数据，用户纠错补充后会更完整</p>
        </div>
      </div>

      <div class="stat-card" role="region" aria-label="查询热点区域">
        <h4>查询热点区域</h4>
        <div class="chart-sum" v-if="!loading && hotRegions.length">
          <span>合计 <b>{{ total(hotRegions) }}</b> 次查询</span>
          <span class="chip">最热 {{ top(hotRegions).label }} · {{ top(hotRegions).count }}</span>
        </div>
        <div class="bar-chart" role="list" aria-label="查询热点区域">
          <template v-if="loading">
            <div v-for="n in 3" :key="n" class="bar-row skeleton-row" aria-hidden="true">
              <span class="sk-bar label"></span>
              <div class="bar-track"><div class="sk-bar fill"></div></div>
              <span class="sk-bar val"></span>
            </div>
          </template>
          <template v-else-if="hotRegions.length">
            <div class="axis" aria-hidden="true">
              <span>0</span><span>25%</span><span>50%</span><span>75%</span><span>100%</span>
            </div>
            <div v-for="d in hotRegions" :key="d.district" class="bar-row" role="listitem">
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
import { ref, onMounted } from 'vue'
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
/* 卡片标题用左侧信号条收束，避免三个白卡并排的模板感 */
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
  width: 2px;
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
/* 刻度尺与条形的三段式对齐：label 70 + gap 10 ｜ track ｜ gap 10 + val 86 */
.axis {
  display: flex;
  justify-content: space-between;
  margin-left: 80px;
  margin-right: 96px;
  font-size: 10.5px;
  color: var(--t3);
}
.bar-row { display: flex; align-items: center; gap: 10px; min-width: 0; }
.bar-label { width: 70px; font-size: 12.5px; color: var(--t2); text-align: right; flex-shrink: 0; word-break: break-word; }
.bar-track {
  flex: 1;
  min-width: 0;
  height: 14px;
  background-color: var(--surface-muted);
  /* 25% 一条淡参考线，读数时有基准而不靠裸条长度猜 */
  background-image: repeating-linear-gradient(
    to right,
    transparent 0 25%,
    rgba(32, 29, 22, 0.07) 25% calc(25% + 1px)
  );
  border-radius: 7px;
  overflow: hidden;
}
.bar-fill { height: 100%; background: var(--brand); border-radius: 7px; transition: width 0.4s ease; }
.bar-fill.price { background: var(--accent); }
.bar-fill.hot { background: var(--series-hot); }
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
/* 行内小图标：替代系统 emoji，统一为线性 SVG */
.ico { width: 13px; height: 13px; margin-right: 4px; vertical-align: -2px; stroke: var(--t3); fill: none; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }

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
  .stat-card { padding: 14px; }
}
</style>
