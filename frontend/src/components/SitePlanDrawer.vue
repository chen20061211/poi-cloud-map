<template>
  <Teleport to="body">
    <!-- 左下角方案草稿箱悬浮胶囊 -->
    <Transition name="pill-pop">
      <div
        v-if="sitePlans.length && !planDrawerOpen"
        class="sp-pill"
        :class="{ stacked: compareList.length && !compareOpen }"
        data-overlay
        role="region"
        aria-label="选址方案草稿箱"
      >
        <span class="sp-count">方案草稿箱 {{ sitePlans.length }}/{{ MAX_SITE_PLANS }}</span>
        <button type="button" class="btn btn-primary sp-go" @click="openPlans">对比方案</button>
        <button type="button" class="sp-clear" title="清空已保存方案" @click="clearPlans">清空</button>
      </div>
    </Transition>

    <!-- 选址方案对比弹窗 -->
    <Transition name="modal-fade">
      <div
        v-if="planDrawerOpen"
        class="sp-mask"
        data-overlay
        role="dialog"
        aria-modal="true"
        aria-label="选址方案草稿箱对比"
        @click.self="planDrawerOpen = false"
      >
        <div class="sp-card">
          <header class="sp-head">
            <h3>选址方案草稿箱（{{ sitePlans.length }}/{{ MAX_SITE_PLANS }}）</h3>
            <div class="sp-head-actions">
              <button type="button" class="btn btn-ghost" @click="clearPlans">清空</button>
              <button type="button" class="sp-close" aria-label="关闭方案对比" @click="planDrawerOpen = false">×</button>
            </div>
          </header>

          <div v-if="!sitePlans.length" class="sp-empty">暂无保存方案</div>

        <div v-else class="sp-grid">
          <div
            v-for="p in sitePlans"
            :key="p.id"
            class="sp-item"
            :class="{ best: bestPlanId === p.id }"
          >
            <div class="sp-item-top">
              <span class="sp-kind">{{ p.kind === 'point' ? `选点 ${p.radius >= 1000 ? `${p.radius / 1000}km` : `${p.radius}m`}` : '框选片区' }}</span>
              <span v-if="bestPlanId === p.id" class="sp-best-tag">潜力最高</span>
              <button type="button" class="sp-del" title="移除该方案" @click="removePlan(p.id)">×</button>
            </div>
            <strong class="sp-title">{{ p.label }}</strong>
            <div class="sp-diag-row">
              <span class="sp-diag" :class="p.tone">{{ p.diagnosisLabel }}</span>
              <span v-if="p.potentialScore != null" class="sp-score mono">{{ p.potentialScore }}<small>/100</small></span>
            </div>
            <div v-if="p.factors" class="sp-bars">
              <div class="sp-bar-row">
                <span>供给</span>
                <div class="sp-track"><i :style="{ width: `${p.factors.supply ?? 0}%` }"></i></div>
                <b class="mono">{{ p.factors.supply ?? '—' }}</b>
              </div>
              <div class="sp-bar-row">
                <span>消费力</span>
                <div class="sp-track"><i class="price" :style="{ width: `${p.factors.price ?? 0}%` }"></i></div>
                <b class="mono">{{ p.factors.price ?? '重分配' }}</b>
              </div>
              <div class="sp-bar-row">
                <span>竞对</span>
                <div class="sp-track"><i class="comp" :style="{ width: `${p.factors.competition ?? 0}%` }"></i></div>
                <b class="mono">{{ p.factors.competition ?? '—' }}</b>
              </div>
            </div>
            <div class="sp-metrics">
              <span>银行 <b>{{ p.bankCount }}</b> 家（{{ p.brandCount }} 品牌）</span>
              <span>小区 <b>{{ p.communityCount }}</b> 个</span>
              <span>均价 <b>{{ p.avgPrice ? `${(p.avgPrice / 10000).toFixed(1)}万` : '暂无' }}</b></span>
            </div>
            <div class="sp-ops">
              <button type="button" class="btn btn-primary sp-replay" @click="replay(p)">地图重现 →</button>
            </div>
          </div>
        </div>

          <AiSiteReportCard
            v-if="sitePlans.length"
            :plans="sitePlans"
            :city="currentCity"
            :mode="sitePlans.length > 1 ? 'compare' : 'single'"
          />
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup>
import { computed, onBeforeUnmount, watch } from 'vue'
import { useCity } from '../composables/useCity.js'
import { useFavorites } from '../composables/useFavorites.js'
import { useSitePlans } from '../composables/useSitePlans.js'
import { lockScroll, unlockScroll } from '../utils/scrollLock.js'
import AiSiteReportCard from './AiSiteReportCard.vue'

const { currentCity } = useCity()
const { compareList, compareOpen } = useFavorites()
const { sitePlans, planDrawerOpen, MAX_SITE_PLANS, removePlan, clearPlans } = useSitePlans()

function openPlans() {
  compareOpen.value = false
  planDrawerOpen.value = true
}

const bestPlanId = computed(() => {
  const scored = sitePlans.value.filter((p) => Number.isFinite(p.potentialScore))
  if (scored.length < 2) return null
  const top = Math.max(...scored.map((p) => p.potentialScore))
  return scored.find((p) => p.potentialScore === top)?.id || null
})

function replay(plan) {
  planDrawerOpen.value = false
  window.dispatchEvent(new CustomEvent('poi:replay-site-plan', { detail: plan }))
}

function onKeyDown(e) {
  if (e.key === 'Escape' && planDrawerOpen.value) {
    e.stopPropagation()
    planDrawerOpen.value = false
  }
}

watch(planDrawerOpen, (open) => {
  if (open) {
    lockScroll()
    window.addEventListener('keydown', onKeyDown, true)
  } else {
    unlockScroll()
    window.removeEventListener('keydown', onKeyDown, true)
  }
})

onBeforeUnmount(() => {
  if (planDrawerOpen.value) unlockScroll()
  window.removeEventListener('keydown', onKeyDown, true)
})
</script>

<style scoped>
.sp-pill {
  position: fixed;
  left: 14px;
  bottom: 18px;
  z-index: 38;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 12px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.96);
  border: 1px solid rgba(37, 99, 235, 0.25);
  box-shadow: 0 10px 26px rgba(15, 23, 42, 0.14);
  transition: bottom 0.18s ease;
}
.sp-pill.stacked {
  bottom: 72px;
}
.sp-count { font-size: 12.5px; font-weight: 700; color: var(--brand); }
.sp-go { padding: 4px 12px; font-size: 12px; border-radius: 999px; }
.sp-clear { background: transparent; color: var(--t3); font-size: 12px; cursor: pointer; }
.sp-clear:hover { color: var(--danger); }

.sp-mask {
  position: fixed;
  inset: 0;
  z-index: 95;
  background: rgba(15, 23, 42, 0.48);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
}
.sp-card {
  width: min(920px, 100%);
  max-height: 86vh;
  overflow-y: auto;
  background: #fff;
  border-radius: 14px;
  padding: 18px 20px;
  box-shadow: 0 24px 60px rgba(15, 23, 42, 0.24);
}
.sp-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border);
}
.sp-head h3 { margin: 0 0 4px; font-size: 16px; }
.sp-head p { margin: 0; font-size: 12.5px; color: var(--t3); }
.sp-head-actions { display: flex; align-items: center; gap: 8px; }
.sp-close {
  width: 32px;
  height: 32px;
  border-radius: 9px;
  background: transparent;
  color: var(--t3);
  font-size: 18px;
  cursor: pointer;
  display: grid;
  place-items: center;
  transition: background 0.16s var(--ease-out), color 0.16s var(--ease-out);
}
.sp-close:hover { background: var(--surface-muted); color: var(--t1); }
.sp-empty { padding: 28px 12px; text-align: center; color: var(--t3); font-size: 13px; }
.sp-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 12px;
  margin-top: 14px;
}
.sp-item {
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 13px;
  background: var(--surface);
  display: flex;
  flex-direction: column;
  gap: 8px;
  box-shadow: var(--shadow-1);
  transition: border-color 0.16s var(--ease-out), box-shadow 0.16s var(--ease-out), transform 0.16s var(--ease-out);
}
.sp-item:hover {
  border-color: var(--border-strong);
  box-shadow: var(--shadow-2);
  transform: translateY(-1px);
}
.sp-item.best {
  border-color: rgba(22, 163, 74, 0.45);
  background: linear-gradient(180deg, rgba(22, 163, 74, 0.05), #fff);
}
.sp-item-top { display: flex; align-items: center; gap: 6px; }
.sp-kind {
  font-size: 11px; padding: 1px 7px; border-radius: 999px;
  background: rgba(37, 99, 235, 0.1); color: var(--brand); font-weight: 600;
}
.sp-best-tag {
  font-size: 11px; padding: 1px 7px; border-radius: 999px;
  background: rgba(22, 163, 74, 0.15); color: #15803d; font-weight: 700;
}
.sp-del {
  margin-left: auto; background: transparent; color: var(--t3); font-size: 16px; cursor: pointer;
}
.sp-del:hover { color: var(--danger); }
.sp-title { font-size: 13.5px; color: var(--t1); }
.sp-diag-row { display: flex; align-items: center; justify-content: space-between; }
.sp-diag {
  font-size: 11.5px; font-weight: 600; padding: 2px 8px; border-radius: 999px;
  background: var(--surface-muted); color: var(--t2);
}
.sp-diag.opportunity { background: rgba(22, 163, 74, 0.14); color: #15803d; }
.sp-diag.warn { background: rgba(217, 119, 6, 0.14); color: #b45309; }
.sp-diag.ok { background: rgba(37, 99, 235, 0.12); color: var(--brand); }
.sp-score {
  font-size: 18px;
  font-weight: 800;
  color: var(--brand);
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.02em;
}
.sp-score small { font-size: 11px; color: var(--t3); font-weight: 500; }
.sp-bars { display: flex; flex-direction: column; gap: 4px; font-size: 11px; color: var(--t2); font-variant-numeric: tabular-nums; }
.sp-bar-row { display: grid; grid-template-columns: 38px 1fr 34px; align-items: center; gap: 6px; }
.sp-track { height: 6px; border-radius: 999px; background: #e2e8f0; overflow: hidden; }
.sp-track i { display: block; height: 100%; border-radius: 999px; background: var(--brand); }
.sp-track i.price { background: #0d9488; }
.sp-track i.comp { background: #d97706; }
.sp-metrics { display: flex; flex-wrap: wrap; gap: 8px; font-size: 11.5px; color: var(--t2); }
.sp-metrics b { color: var(--t1); }
.sp-ops { margin-top: auto; padding-top: 4px; }
.sp-replay { width: 100%; padding: 6px 10px; font-size: 12px; }
</style>
