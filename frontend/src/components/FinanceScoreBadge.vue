<template>
  <div class="fs-wrap">
    <button
      type="button"
      class="fs-trigger"
      :class="gradeClass"
      :aria-expanded="open"
      title="查看该小区 1km 内银行网点密度、品牌多样性与步行可达性评分"
      @click.stop="toggle"
    >
      <template v-if="data">
        金融便利度 <strong>{{ data.score }}</strong>分 · {{ data.grade }}
      </template>
      <template v-else>
        {{ loading ? '评分计算中…' : '金融便利度评分 ▾' }}
      </template>
    </button>

    <Transition name="acc-fade">
      <div v-if="open" class="fs-box" @click.stop>
        <p v-if="loading" class="fs-msg">评分计算中…</p>
        <p v-else-if="error" class="fs-msg err">{{ error }}</p>
        <template v-else-if="data">
          <div class="fs-head">
            <span class="fs-score" :class="gradeClass">{{ data.score }}<em>/100</em></span>
            <span class="fs-grade" :class="gradeClass">{{ data.grade }}</span>
            <span class="fs-summary">
              1km 内 {{ data.bank_count }} 家银行（{{ data.brand_count }} 品牌）
            </span>
          </div>
          <div class="fs-bars">
            <div class="fs-bar-row">
              <span>网点密度</span>
              <div class="fs-track"><i :style="{ width: pct(data.breakdown?.density_score, data.breakdown?.density_max) }"></i></div>
              <b class="mono">{{ data.breakdown?.density_score ?? 0 }}/{{ data.breakdown?.density_max ?? 40 }}</b>
            </div>
            <div class="fs-bar-row">
              <span>品牌多样</span>
              <div class="fs-track"><i :style="{ width: pct(data.breakdown?.diversity_score, data.breakdown?.diversity_max) }"></i></div>
              <b class="mono">{{ data.breakdown?.diversity_score ?? 0 }}/{{ data.breakdown?.diversity_max ?? 35 }}</b>
            </div>
            <div class="fs-bar-row">
              <span>步行可达</span>
              <div class="fs-track"><i :style="{ width: pct(data.breakdown?.proximity_score, data.breakdown?.proximity_max) }"></i></div>
              <b class="mono">{{ data.breakdown?.proximity_score ?? 0 }}/{{ data.breakdown?.proximity_max ?? 25 }}</b>
            </div>
          </div>
          <p v-if="data.nearest_bank" class="fs-nearest">
            最近：{{ data.nearest_bank }}（{{ Math.round(data.nearest_distance_m || 0) }}m）
          </p>
          <p v-else class="fs-nearest">1km 内暂无银行网点</p>
        </template>
      </div>
    </Transition>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { fetchFinanceScore } from '../api/poi.js'
import { describeError } from '../utils/apiError.js'

const scoreCache = new Map()

const props = defineProps({
  communityId: { type: [Number, String], required: true },
})

const open = ref(false)
const loading = ref(false)
const error = ref('')
const data = ref(scoreCache.get(String(props.communityId)) || null)

watch(
  () => props.communityId,
  (id) => {
    open.value = false
    loading.value = false
    error.value = ''
    data.value = scoreCache.get(String(id)) || null
  },
)

const gradeClass = computed(() => {
  const s = data.value?.score
  if (s == null) return ''
  if (s >= 80) return 'g-top'
  if (s >= 60) return 'g-good'
  if (s >= 35) return 'g-mid'
  return 'g-low'
})

function pct(v, max) {
  const m = Number(max) || 1
  const n = Math.max(0, Math.min(m, Number(v) || 0))
  return `${Math.round((n / m) * 100)}%`
}

async function toggle() {
  open.value = !open.value
  if (!open.value || data.value || loading.value) return
  const key = String(props.communityId)
  if (scoreCache.has(key)) {
    data.value = scoreCache.get(key)
    return
  }
  loading.value = true
  error.value = ''
  try {
    const res = await fetchFinanceScore(props.communityId, 1000)
    scoreCache.set(key, res)
    data.value = res
  } catch (e) {
    error.value = '评分加载失败：' + describeError(e)
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.fs-wrap { margin-top: 8px; }
.fs-trigger {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 500;
  color: var(--brand);
  background: rgba(37, 99, 235, 0.07);
  border: 1px solid rgba(37, 99, 235, 0.2);
  cursor: pointer;
  transition: all 0.14s ease;
}
.fs-trigger:hover { background: rgba(37, 99, 235, 0.13); }
.fs-trigger.g-top { color: #15803d; background: rgba(22, 163, 74, 0.1); border-color: rgba(22, 163, 74, 0.28); }
.fs-trigger.g-good { color: #1d4ed8; background: rgba(37, 99, 235, 0.09); border-color: rgba(37, 99, 235, 0.26); }
.fs-trigger.g-mid { color: #b45309; background: rgba(245, 158, 11, 0.1); border-color: rgba(245, 158, 11, 0.28); }
.fs-trigger.g-low { color: var(--t2); background: var(--surface-muted); border-color: var(--border); }

.fs-box {
  margin-top: 6px;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--surface-muted);
  border: 1px solid var(--border);
  font-size: 12px;
}
.fs-msg { color: var(--t3); margin: 0; }
.fs-msg.err { color: var(--danger); }
.fs-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}
.fs-score { font-size: 18px; font-weight: 700; color: var(--brand); font-family: var(--mono); }
.fs-score em { font-size: 11px; font-style: normal; color: var(--t3); margin-left: 1px; }
.fs-grade {
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  background: rgba(37, 99, 235, 0.12);
  color: var(--brand);
}
.fs-grade.g-top { background: rgba(22, 163, 74, 0.14); color: #15803d; }
.fs-summary { color: var(--t2); font-size: 11.5px; }
.fs-bars { display: flex; flex-direction: column; gap: 5px; }
.fs-bar-row {
  display: grid;
  grid-template-columns: 56px 1fr 44px;
  align-items: center;
  gap: 8px;
  font-size: 11.5px;
  color: var(--t2);
}
.fs-track {
  height: 6px;
  border-radius: 999px;
  background: rgba(148, 163, 184, 0.25);
  overflow: hidden;
}
.fs-track i {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: var(--brand-grad);
}
.fs-bar-row b { text-align: right; font-size: 11px; color: var(--t1); }
.fs-nearest { margin: 7px 0 0; font-size: 11.5px; color: var(--t3); }
.acc-fade-enter-active,
.acc-fade-leave-active {
  transition: opacity 0.18s var(--ease-out), transform 0.2s var(--ease-spring);
}
.acc-fade-enter-from,
.acc-fade-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}
</style>
