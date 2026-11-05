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
        <div class="bar-chart" role="list" aria-label="银行网点密度">
          <template v-if="loading">
            <div v-for="n in 3" :key="n" class="bar-row skeleton-row" aria-hidden="true">
              <span class="sk-bar label"></span>
              <div class="bar-track"><div class="sk-bar fill"></div></div>
              <span class="sk-bar val"></span>
            </div>
          </template>
          <template v-else>
            <div v-for="d in bankDensity" :key="d.district" class="bar-row" role="listitem">
              <span class="bar-label">{{ d.district }}</span>
              <div class="bar-track">
                <div class="bar-fill" :style="{ width: barWidth(d.count, bankDensity) }"></div>
              </div>
              <span class="bar-val">{{ d.count }}</span>
            </div>
            <p v-if="!bankDensity.length" class="empty">暂时没有银行密度数据，触发抓取后即可查看</p>
          </template>
        </div>
      </div>

      <div class="stat-card" role="region" aria-label="小区价格分布">
        <h4>小区价格分布</h4>
        <div class="bar-chart" role="list" aria-label="小区价格分布">
          <template v-if="loading">
            <div v-for="n in 3" :key="n" class="bar-row skeleton-row" aria-hidden="true">
              <span class="sk-bar label"></span>
              <div class="bar-track"><div class="sk-bar fill"></div></div>
              <span class="sk-bar val"></span>
            </div>
          </template>
          <template v-else>
            <div v-for="d in priceDist" :key="d.range" class="bar-row" role="listitem">
              <span class="bar-label">{{ d.range }}</span>
              <div class="bar-track">
                <div class="bar-fill price" :style="{ width: barWidth(d.count, priceDist) }"></div>
              </div>
              <span class="bar-val">{{ d.count }}</span>
            </div>
            <p v-if="!priceDist.length" class="empty">暂时没有价格分布数据，用户纠错补充后会更完整</p>
            <p v-else-if="!priceDist.every(d => d.count === 0)" class="hint">（价格数据由模拟 + 用户纠错补充）</p>
          </template>
        </div>
      </div>

      <div class="stat-card" role="region" aria-label="查询热点区域">
        <h4>查询热点区域</h4>
        <div class="bar-chart" role="list" aria-label="查询热点区域">
          <template v-if="loading">
            <div v-for="n in 3" :key="n" class="bar-row skeleton-row" aria-hidden="true">
              <span class="sk-bar label"></span>
              <div class="bar-track"><div class="sk-bar fill"></div></div>
              <span class="sk-bar val"></span>
            </div>
          </template>
          <template v-else>
            <div v-for="d in hotRegions" :key="d.district" class="bar-row" role="listitem">
              <span class="bar-label">{{ d.district }}</span>
              <div class="bar-track">
                <div class="bar-fill hot" :style="{ width: barWidth(d.count, hotRegions) }"></div>
              </div>
              <span class="bar-val">{{ d.count }}</span>
            </div>
            <p v-if="!hotRegions.length" class="empty">还没有查询记录，热点区域会随着使用逐步产生</p>
          </template>
        </div>
        <p class="hint">💡 热门区域将优先更新数据（查询驱动的运营闭环）</p>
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
.stat-card h4 { font-size: 15px; margin-bottom: 16px; }
.bar-chart { display: flex; flex-direction: column; gap: 10px; }
.bar-row { display: flex; align-items: center; gap: 10px; min-width: 0; }
.bar-label { width: 70px; font-size: 12.5px; color: var(--t2); text-align: right; flex-shrink: 0; word-break: break-word; }
.bar-track { flex: 1; min-width: 0; height: 14px; background: var(--bg); border-radius: 7px; overflow: hidden; }
.bar-fill { height: 100%; background: var(--brand); border-radius: 7px; transition: width 0.4s ease; }
.bar-fill.price { background: #f53f3f; }
.bar-fill.hot { background: #ff8800; }
.bar-val { width: 36px; font-size: 12px; color: var(--t2); flex-shrink: 0; }
.empty { text-align: center; color: var(--t3); padding: 20px; font-size: 13px; }
.hint { font-size: 12px; color: var(--t3); margin-top: 12px; }

/* 加载骨架 */
.skeleton-row .sk-bar {
  display: block;
  border-radius: 6px;
  background: linear-gradient(90deg, var(--bg) 25%, #eef1f6 50%, var(--bg) 75%);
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
  .stat-card { padding: 14px; }
}
</style>
