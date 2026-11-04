<template>
  <div class="stats-view">
    <div class="stats-grid">
      <div class="stat-card">
        <h4>银行网点密度（按区县）</h4>
        <div class="bar-chart">
          <div v-for="d in bankDensity" :key="d.district" class="bar-row">
            <span class="bar-label">{{ d.district }}</span>
            <div class="bar-track">
              <div class="bar-fill" :style="{ width: barWidth(d.count, bankDensity) }"></div>
            </div>
            <span class="bar-val">{{ d.count }}</span>
          </div>
          <p v-if="!bankDensity.length" class="empty">暂无数据</p>
        </div>
      </div>

      <div class="stat-card">
        <h4>小区价格分布</h4>
        <div class="bar-chart">
          <div v-for="d in priceDist" :key="d.range" class="bar-row">
            <span class="bar-label">{{ d.range }}</span>
            <div class="bar-track">
              <div class="bar-fill price" :style="{ width: barWidth(d.count, priceDist) }"></div>
            </div>
            <span class="bar-val">{{ d.count }}</span>
          </div>
          <p v-if="!priceDist.every(d => d.count === 0)" class="hint">（价格数据由模拟 + 用户纠错补充）</p>
        </div>
      </div>

      <div class="stat-card">
        <h4>查询热点区域</h4>
        <div class="bar-chart">
          <div v-for="d in hotRegions" :key="d.district" class="bar-row">
            <span class="bar-label">{{ d.district }}</span>
            <div class="bar-track">
              <div class="bar-fill hot" :style="{ width: barWidth(d.count, hotRegions) }"></div>
            </div>
            <span class="bar-val">{{ d.count }}</span>
          </div>
          <p v-if="!hotRegions.length" class="empty">暂无查询记录</p>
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

onMounted(async () => {
  const [d1, d2, d3] = await Promise.all([
    fetchBankDensity('深圳'),
    fetchPriceDistribution('深圳'),
    fetchHotRegions(),
  ])
  bankDensity.value = d1.items || []
  priceDist.value = d2.items || []
  hotRegions.value = d3.items || []
})

function barWidth(count, arr) {
  const max = Math.max(...arr.map((d) => d.count), 1)
  return `${Math.max((count / max) * 100, 2)}%`
}
</script>

<style scoped>
.stats-view { display: flex; flex-direction: column; height: 100%; overflow-y: auto; }
.stats-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 16px; }
.stat-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 18px;
  box-shadow: var(--shadow-1);
}
.stat-card h4 { font-size: 15px; margin-bottom: 16px; }
.bar-chart { display: flex; flex-direction: column; gap: 10px; }
.bar-row { display: flex; align-items: center; gap: 10px; }
.bar-label { width: 70px; font-size: 12.5px; color: var(--t2); text-align: right; flex-shrink: 0; }
.bar-track { flex: 1; height: 14px; background: var(--bg); border-radius: 7px; overflow: hidden; }
.bar-fill { height: 100%; background: var(--brand); border-radius: 7px; transition: width 0.4s ease; }
.bar-fill.price { background: #f53f3f; }
.bar-fill.hot { background: #ff8800; }
.bar-val { width: 36px; font-size: 12px; color: var(--t2); }
.empty { text-align: center; color: var(--t3); padding: 20px; font-size: 13px; }
.hint { font-size: 12px; color: var(--t3); margin-top: 12px; }
</style>
