<template>
  <section class="px">
    <button
      type="button"
      class="px-toggle"
      :aria-expanded="open"
      :title="open ? '收起价格构成' : '查看该均价的来历：实采来源与凭证，或估算的基准与构成'"
      @click.stop="toggle"
    >
      <svg class="px-ico" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M5 19V9M12 19V5M19 19v-6" />
      </svg>
      <span>价格构成</span>
      <span class="px-sub">可逐项核对</span>
      <svg class="px-caret" :class="{ up: open }" viewBox="0 0 24 24" aria-hidden="true">
        <path d="m7 10 5 5 5-5" />
      </svg>
    </button>

    <!-- 展开后异步加载：点开才请求，失败不影响卡片其它信息 -->
    <div v-if="open" class="px-body">
      <p v-if="loading" class="px-skel" aria-live="polite">
        <i></i><i></i><i></i>
      </p>
      <p v-else-if="error" class="px-err" role="alert">
        {{ error }}
        <button type="button" class="link-btn" @click.stop="load(true)">重试</button>
      </p>
      <!-- 真实采集 / 人工核实价：不是模型算出来的，只讲来源与凭证，
           绝不套用「公开基准 + 特征加成」编造一个不存在的来历 -->
      <template v-else-if="info && info.mode === 'observed'">
        <p class="px-sum">
          该均价为 <b>{{ info.origin_label }}</b>，非模型估算；
          数据期 <b class="mono">{{ info.price_as_of || '未登记' }}</b>
          <span class="px-sum-2">（样本 {{ info.price_sample_count || '—' }} 套）</span>
        </p>
        <!-- 演示预热样本：价与凭证均为构造值，不能冒充公开汇总页实采 -->
        <div class="px-row" v-if="info.is_demo_seed">
          <div class="px-row-head">
            <span>演示样本说明</span>
          </div>
          <p class="px-note">该均价与凭证由本地演示预热脚本构造，仅用于闭环流程演示，不是真实公开采集价，不能作为数据质量或交易依据。</p>
        </div>
        <!-- 合规实采价：区间与来源页都来自公开汇总页 -->
        <div class="px-row" v-else-if="!info.is_demo_seed && info.price_origin === 'crawled'">
          <div class="px-row-head">
            <span>页面给出的价格区间</span>
            <span class="mono" v-if="info.price_low && info.price_high">
              {{ wan(info.price_low) }}–{{ wan(info.price_high) }} 万/㎡
            </span>
            <span class="mono" v-else>页面未给出区间</span>
          </div>
          <p class="px-note">入库点估计 {{ wan(info.avg_price) }} 万/㎡；区间取自公开汇总页，不是估算模型的经验波动带。</p>
        </div>
        <!-- 人工核实 / 人工录入价：没有网页区间，改讲核实与留痕，不能套用页面的说法 -->
        <div class="px-row" v-else>
          <div class="px-row-head">
            <span>人工核实价</span>
            <span class="mono">{{ wan(info.avg_price) }} 万/㎡</span>
          </div>
          <p class="px-note">由用户纠错审核通过，或管理端人工录入 / 直接编辑产生，不套用公开汇总页的价格区间；逐字段改前改后见变更审计。</p>
        </div>
        <div class="px-row" v-if="!info.is_demo_seed">
          <div class="px-row-head"><span>{{ info.price_origin === 'crawled' ? '公开来源页（已脱敏）' : '网页来源页' }}</span></div>
          <p class="px-note mono">{{ info.price_ref_url || '无网页来源页：该价格由人工录入 / 核实，凭据保存在变更审计与纠错队列中' }}</p>
        </div>
        <ul class="px-caveats">
          <li v-for="(c, i) in info.caveats" :key="i">{{ c }}</li>
        </ul>
        <p class="px-foot mono">
          可复核 GET /api/poi/community/{{ communityId }}/price-trace ·
          全量凭证 GET /api/poi/prices/quotes
        </p>
      </template>

      <template v-else-if="info">
        <!-- 0. 一句话结论：先给「比板块中位高/低多少」，再给四段明细 -->
        <p class="px-sum" v-if="summary">
          基准带中位 <b class="mono">{{ summary.mid }}</b> 万/㎡，本小区点估计
          <b class="mono" :class="summary.delta >= 0 ? 'up' : 'down'">
            {{ summary.delta >= 0 ? '高' : '低' }} {{ summary.abs }}%
          </b>
          <span class="px-sum-2">（特征合计 {{ bonus >= 0 ? '+' : '' }}{{ bonus }}%）</span>
        </p>

        <!-- 1. 基准带 + 点估计落点 -->
        <div class="px-row">
          <div class="px-row-head">
            <span>公开基准带</span>
            <span class="mono">{{ wan(baseLow) }}–{{ wan(baseHigh) }} 万/㎡</span>
          </div>
          <div class="px-track" :title="baseTitle">
            <div class="px-fill"></div>
            <div class="px-dot" :style="{ left: dotPct + '%' }"></div>
          </div>
          <p class="px-note">{{ baseLabel }}</p>
        </div>

        <!-- 2. 特征加成：逐条列出，正负用颜色区分 -->
        <div class="px-row">
          <div class="px-row-head">
            <span>特征调整</span>
            <span class="mono" :class="bonus >= 0 ? 'up' : 'down'">
              {{ bonus >= 0 ? '+' : '' }}{{ bonus }}%
            </span>
          </div>
          <div v-if="factors.length" class="px-chips">
            <span
              v-for="f in factors"
              :key="f.key"
              class="px-chip"
              :class="{ neg: f.delta_pct < 0 }"
              :title="f.basis"
            >
              {{ f.label }}
              <b class="mono">{{ f.delta_pct > 0 ? '+' : '' }}{{ f.delta_pct }}%</b>
            </span>
          </div>
          <p v-else class="px-note">未命中名称 / 配套特征，按基准带中点处理</p>
        </div>

        <!-- 3. 经验波动带 -->
        <div class="px-row">
          <div class="px-row-head">
            <span>经验波动带</span>
            <span class="mono">{{ wan(bandLow) }}–{{ wan(bandHigh) }} 万/㎡</span>
          </div>
          <div class="px-band">
            <div class="px-band-seg" :style="bandStyle"></div>
          </div>
        </div>

        <!-- 4. 可信度：分段堆叠，各段宽度即分数占比 -->
        <div class="px-row">
          <div class="px-row-head">
            <span>参考可信度</span>
            <span class="mono">{{ confPct }}%</span>
          </div>
          <div class="px-stack" :aria-label="`可信度构成，共 ${confParts.length} 项`">
            <span
              v-for="(p, i) in confParts"
              :key="i"
              class="px-seg"
              :class="`s${i % 4}`"
              :style="{ flexGrow: Math.max(p.weight, 0.01) }"
              :title="`${p.label} ${p.weight > 0 ? '+' : ''}${Math.round(p.weight * 100)}% · ${p.basis}`"
            ></span>
          </div>
          <ul class="px-parts">
            <li v-for="(p, i) in confParts" :key="i">
              <i class="px-dotmark" :class="`s${i % 4}`"></i>{{ p.label }}
              <span class="mono">{{ p.weight > 0 ? '+' : '' }}{{ Math.round(p.weight * 100) }}%</span>
            </li>
          </ul>
        </div>

        <!-- 5. 口径边界：默认只露两条，点「全部」展开，避免信息卡过长 -->
        <ul class="px-caveats">
          <li v-for="(c, i) in shownCaveats" :key="i">{{ c }}</li>
        </ul>
        <button
          v-if="info.caveats.length > 2"
          type="button"
          class="px-more"
          @click.stop="showAll = !showAll"
        >
          {{ showAll ? '收起口径说明' : `还有 ${info.caveats.length - 2} 条口径说明` }}
        </button>

        <p class="px-foot mono">
          {{ info.baseline.id }} · 数据期 {{ info.baseline.as_of }} · 可复核
          GET /api/poi/community/{{ communityId }}/price-explain
        </p>
      </template>
    </div>
  </section>
</template>

<script setup>
import { computed, ref } from 'vue'
import { fetchPriceExplain } from '../api/poi.js'
import {
  wan, bandGeometry, dotPercent, priceSummary, confidencePercent, stepOf,
} from '../utils/priceExplain.js'

const props = defineProps({
  communityId: { type: [Number, String], required: true },
})

const open = ref(false)
const loading = ref(false)
const error = ref('')
const info = ref(null)
const showAll = ref(false)

const baseLow = computed(() => step('baseline')?.value?.[0] ?? 0)
const baseHigh = computed(() => step('baseline')?.value?.[1] ?? 0)
const bandLow = computed(() => step('spread')?.value?.[0] ?? 0)
const bandHigh = computed(() => step('spread')?.value?.[1] ?? 0)
const bonus = computed(() => info.value?.bonus_pct ?? 0)
const factors = computed(() => info.value?.factors ?? [])
const confParts = computed(() => info.value?.confidence_parts ?? [])

// 可信度：优先接口的 confidence，缺失时用分项之和兜底（0% 是错误结论，不是兜底值）
const confPct = computed(() => confidencePercent(info.value?.confidence, confParts.value))

function step(key) {
  return stepOf(info.value?.steps, key)
}

const baseLabel = computed(() => step('baseline')?.detail || '')
const baseTitle = computed(() => `${baseLabel.value}；圆点为入库点估计`)

const dotPct = computed(() => dotPercent([baseLow.value, baseHigh.value], info.value?.avg_price))

const bandStyle = computed(() => {
  const g = bandGeometry([baseLow.value, baseHigh.value], [bandLow.value, bandHigh.value])
  return { left: `${g.left}%`, width: `${g.width}%` }
})

const shownCaveats = computed(() => {
  const all = info.value?.caveats || []
  return showAll.value ? all : all.slice(0, 2)
})

// 结论先行：点估计相对「基准带中位」偏了多少，全部由解释接口的数据现算
const summary = computed(() => priceSummary(
  [baseLow.value, baseHigh.value], info.value?.avg_price,
))

function toggle() {
  open.value = !open.value
  if (open.value && !info.value && !loading.value) load()
}

async function load(force = false) {
  if (loading.value) return
  if (info.value && !force) return
  loading.value = true
  error.value = ''
  try {
    info.value = await fetchPriceExplain(props.communityId)
  } catch (e) {
    // 409 = 该小区还没估价，属于正常状态，不报「请求失败」
    const status = e?.response?.status
    if (status === 409) error.value = '该小区尚未生成均价，暂时没有可拆解的构成。'
    else if (status === 404) error.value = '这个小区已不在库里（可能被重新采集过）。'
    else error.value = '构成数据加载失败，不影响上方均价与区间。'
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.px { margin: 2px 0 8px; border-top: 1px dashed var(--border); padding-top: 8px; }

.px-toggle {
  display: flex; align-items: center; gap: 6px; width: 100%;
  padding: 4px 0; background: none; text-align: left;
  font-size: 11.5px; font-weight: 600; color: var(--t2);
}
.px-toggle:hover { color: var(--accent); }
.px-ico {
  width: 12px; height: 12px; flex: none;
  fill: none; stroke: currentColor; stroke-width: 1.9;
  stroke-linecap: round; stroke-linejoin: round;
}
.px-sub { font-size: 10.5px; font-weight: 400; color: var(--t4); }
.px-caret {
  width: 12px; height: 12px; margin-left: auto;
  fill: none; stroke: currentColor; stroke-width: 1.9;
  stroke-linecap: round; stroke-linejoin: round;
  transition: transform 0.18s ease;
}
.px-caret.up { transform: rotate(180deg); }

.px-body { padding: 2px 0 4px; }
.px-skel i {
  display: block; height: 9px; border-radius: 4px; margin: 6px 0;
  background: linear-gradient(90deg, var(--surface-muted), var(--border), var(--surface-muted));
  background-size: 200% 100%;
  animation: px-shimmer 1.2s linear infinite;
}
.px-skel i:nth-child(2) { width: 82%; }
.px-skel i:nth-child(3) { width: 64%; }
@keyframes px-shimmer {
  from { background-position: 200% 0; }
  to { background-position: -200% 0; }
}
.px-err { margin: 4px 0; font-size: 11px; color: var(--warning); }

.px-sum {
  margin: 2px 0 9px; padding: 6px 9px; border-radius: var(--radius-xs);
  background: var(--surface-muted);
  font-size: 11px; line-height: 1.6; color: var(--t2);
}
.px-sum .mono { font-weight: 600; color: var(--t1); }
.px-sum .up { color: var(--danger); }
.px-sum .down { color: var(--success); }
.px-sum-2 { color: var(--t3); }

.px-row { margin-bottom: 9px; }
.px-row-head {
  display: flex; align-items: baseline; justify-content: space-between; gap: 8px;
  font-size: 11px; color: var(--t3); margin-bottom: 4px;
}
.px-row-head .up { color: var(--danger); }
.px-row-head .down { color: var(--success); }

.px-track {
  position: relative; height: 8px; border-radius: 999px;
  background: var(--surface-muted); overflow: hidden;
}
.px-fill {
  position: absolute; inset: 0;
  background: linear-gradient(90deg, var(--brand-100), var(--accent-50));
}
.px-dot {
  position: absolute; top: 50%; width: 8px; height: 8px; border-radius: 50%;
  transform: translate(-50%, -50%);
  background: var(--brand); box-shadow: 0 0 0 2px var(--surface);
}
.px-note { margin: 4px 0 0; font-size: 10.5px; color: var(--t3); line-height: 1.5; }

.px-chips { display: flex; flex-wrap: wrap; gap: 4px; }
.px-chip {
  display: inline-flex; align-items: baseline; gap: 3px;
  padding: 1px 6px; border-radius: 999px;
  font-size: 10.5px; color: var(--t2);
  background: var(--surface-muted); border: 1px solid var(--border);
}
.px-chip b { color: var(--danger); font-weight: 600; }
.px-chip.neg { color: var(--t3); }
.px-chip.neg b { color: var(--success); }

.px-band { position: relative; height: 8px; border-radius: 999px; background: var(--surface-muted); }
.px-band-seg {
  position: absolute; top: 0; bottom: 0; border-radius: 999px;
  background: linear-gradient(90deg, var(--accent), var(--accent-400));
  opacity: 0.75;
}

.px-stack { display: flex; height: 8px; border-radius: 999px; overflow: hidden; background: var(--surface-muted); }
.px-seg { flex-basis: 0; }
.px-seg.s0 { background: var(--brand); }
.px-seg.s1 { background: var(--accent); }
.px-seg.s2 { background: var(--series-hot); }
.px-seg.s3 { background: var(--t4); }

.px-parts {
  display: flex; flex-wrap: wrap; gap: 4px 10px;
  margin: 6px 0 0; padding: 0; list-style: none;
  font-size: 10.5px; color: var(--t3);
}
.px-parts li { display: inline-flex; align-items: center; gap: 3px; }
.px-parts .mono { color: var(--t2); }
.px-dotmark { width: 6px; height: 6px; border-radius: 2px; display: inline-block; }
.px-dotmark.s0 { background: var(--brand); }
.px-dotmark.s1 { background: var(--accent); }
.px-dotmark.s2 { background: var(--series-hot); }
.px-dotmark.s3 { background: var(--t4); }

.px-caveats { margin: 6px 0 0; padding: 0; list-style: none; }
.px-caveats li {
  position: relative; padding-left: 11px; margin-bottom: 3px;
  font-size: 10.5px; line-height: 1.5; color: var(--t3);
}
.px-caveats li::before { content: '·'; position: absolute; left: 2px; color: var(--warning); }
.px-more {
  background: none; padding: 0; font-size: 10.5px; color: var(--brand);
}
.px-more:hover { text-decoration: underline; }

.px-foot {
  margin: 6px 0 0; padding-top: 6px; border-top: 1px solid var(--border);
  font-size: 10px; color: var(--t4); line-height: 1.5; word-break: break-all;
}
</style>
