<template>
  <div class="shell">
    <!-- ============ 侧边栏 ============ -->
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-logo" aria-hidden="true"><span class="seal-char">图</span></div>
        <div class="brand-text">
          <h1>POI 云图</h1>
          <p>银行·小区信息采集与查询</p>
        </div>
      </div>

      <nav class="nav">
        <button v-for="(v, i) in views" :key="v.key" class="nav-item" :class="{ active: active === v.key }"
          @click="active = v.key">
          <span class="nav-no mono">{{ String(i + 1).padStart(2, '0') }}</span>
          {{ v.name }}
        </button>
      </nav>

      <div class="side-section">
        <p class="side-title">数据源状态</p>
        <div v-for="p in dataSources" :key="p.key" class="platform-row">
          <span class="p-dot" :style="{ '--pc': p.color }"></span>
          <span class="p-name">{{ p.name }}</span>
          <span class="p-state" :class="p.tone">{{ p.state }}</span>
        </div>
      </div>

      <div class="side-footer">
        <span class="sys-dot" :class="{ off: !healthy }"></span>
        <span>{{ healthy ? '服务运行中' : '服务异常' }}</span>
        <span class="ver">v{{ version }}</span>
      </div>
    </aside>

    <!-- ============ 主区域 ============ -->
    <main class="main">
      <header class="topbar">
        <div>
          <h2>{{ current.name }}</h2>
          <p>{{ current.desc }}</p>
        </div>
        <div class="topbar-right">
          <span class="date-chip">{{ today }}</span>
        </div>
      </header>

      <section class="content" :class="{ 'full-bleed': isFullBleed }">
        <MapView v-if="active === 'map'" />
        <ListView v-else-if="active === 'list'" />
        <StatsView v-else-if="active === 'stats'" />
        <AdminView v-else-if="active === 'admin'" />
      </section>
    </main>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { fetchHealth } from './api/poi.js'
import MapView from './views/MapView.vue'
import ListView from './views/ListView.vue'
import StatsView from './views/StatsView.vue'
import AdminView from './views/AdminView.vue'
import './styles/global.css'

const active = ref('map')
const healthy = ref(true)
const version = ref('1.0.0')
const aiMode = ref('rules')

const views = [
  {
    key: 'map',
    name: '地图查询',
    desc: '地图式查询：标注银行与小区，支持图层切换与关联查询',
    icon: 'M3 6l6-3 6 3 6-3v15l-6 3-6-3-6 3zM9 3v15M15 6v15',
  },
  {
    key: 'list',
    name: '列表查询',
    desc: '列表式查询：按区域、类型、价格筛选，支持排序分页',
    icon: 'M4 6h16a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H8l-4 3v-3H4a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2zM8 10.5h8M8 14h5',
  },
  {
    key: 'stats',
    name: '统计图表',
    desc: '银行密度、小区价格分布、查询热点等数据洞察',
    icon: 'M5 20V10M12 20V4M19 20v-7',
  },
  {
    key: 'admin',
    name: '数据运营',
    desc: '抓取触发、纠错审核、查询热点驱动的数据更新',
    icon: 'M12 3l8 4.5-8 4.5-8-4.5zM4 12l8 4.5 8-4.5M4 16.5l8 4.5 8-4.5',
  },
]

// 数据源状态如实标注合规策略：房产字段不爬房产网站，由模拟数据 + 用户纠错补齐
const dataSources = computed(() => [
  { key: 'amap', name: '高德官方 API', color: '#274690', state: '已接入', tone: 'ok' },
  { key: 'correction', name: '用户纠错', color: '#2f7a55', state: '已接入', tone: 'ok' },
  { key: 'estate', name: '房产字段', color: '#a87b1f', state: '模拟+纠错', tone: 'muted' },
  {
    key: 'ai', name: 'AI 审核', color: '#c0432b',
    state: aiMode.value === 'llm' ? '大模型' : '规则引擎', tone: 'ok',
  },
])

const current = computed(() => views.find((v) => v.key === active.value))

// 地图视图需要占满内容区（无内边距）
const isFullBleed = computed(() => active.value === 'map')

const today = new Date().toLocaleDateString('zh-CN', {
  year: 'numeric',
  month: 'long',
  day: 'numeric',
  weekday: 'long',
})

onMounted(async () => {
  // 真实探活：后端 /api/health 会连库检查，数据库异常时状态灯变红
  try {
    const r = await fetchHealth()
    healthy.value = r.status === 'ok'
    version.value = r.version || version.value
    aiMode.value = r.ai || 'rules'
  } catch {
    healthy.value = false
  }
})
</script>

<style scoped>
.shell {
  display: flex;
  height: 100%;
}

/* ============ 侧边栏 ============ */
.sidebar {
  width: 232px;
  flex-shrink: 0;
  background: var(--side-bg);
  border-right: 1px solid var(--border);
  color: var(--side-text);
  display: flex;
  flex-direction: column;
  padding: 22px 16px;
}

.brand {
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 2px 8px 18px;
}

/* 品牌印章：朱砂方印，替代图标 */
.brand-logo {
  width: 38px;
  height: 38px;
  border-radius: 7px;
  background: var(--brand);
  color: var(--brand-ink);
  display: grid;
  place-items: center;
  flex-shrink: 0;
}

.seal-char {
  font-family: var(--serif);
  font-size: 21px;
  font-weight: 700;
  line-height: 1;
}

.brand-text h1 {
  font-family: var(--serif);
  font-size: 17px;
  color: var(--t1);
  letter-spacing: 0.06em;
}

.brand-text p {
  font-size: 11px;
  margin-top: 2px;
  opacity: 0.55;
}

/* 导航 */
.nav {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.nav-item {
  position: relative;
  display: flex;
  align-items: baseline;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 6px;
  background: transparent;
  color: var(--side-text);
  font-size: 13.5px;
  text-align: left;
  transition: all 0.16s ease;
}

.nav-no {
  font-size: 11px;
  color: var(--t4);
  transition: color 0.16s ease;
}

.nav-item:hover {
  background: rgba(32, 29, 22, 0.05);
  color: var(--t1);
}

/* 选中态：纸面卡片 + 朱砂编号，图志目录感 */
.nav-item.active {
  background: var(--surface);
  color: var(--t1);
  font-weight: 600;
  box-shadow: inset 0 0 0 1px var(--border);
}

.nav-item.active .nav-no {
  color: var(--brand);
  font-weight: 700;
}

/* 平台状态 */
.side-section {
  margin-top: 26px;
  padding: 0 8px;
}

.side-title {
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.8px;
  opacity: 0.45;
  margin-bottom: 10px;
}

.platform-row {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 7px 0;
  font-size: 13px;
}

.p-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--pc);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--pc) 22%, transparent);
}

.p-name {
  color: var(--t2);
}

.p-state {
  margin-left: auto;
  font-size: 11px;
  color: var(--success);
}

.p-state.muted {
  color: var(--t3);
}

/* 底部 */
.side-footer {
  margin-top: auto;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  padding: 12px 8px 0;
  border-top: 1px solid var(--border);
}

.sys-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--success);
  animation: sys-pulse 2s ease infinite;
}

.sys-dot.off {
  background: var(--danger);
  animation: none;
}

@keyframes sys-pulse {
  0%,
  100% {
    box-shadow: 0 0 0 0 rgba(47, 122, 85, 0.4);
  }
  50% {
    box-shadow: 0 0 0 4px rgba(47, 122, 85, 0);
  }
}

.ver {
  margin-left: auto;
  opacity: 0.4;
  font-size: 11px;
}

/* ============ 主区域 ============ */
.main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 18px 28px 16px;
  background: transparent;
  border-bottom: 1px solid var(--border);
}

.topbar h2 {
  font-family: var(--serif);
  font-size: 24px;
  font-weight: 700;
  letter-spacing: 0.04em;
}

.topbar p {
  font-size: 12.5px;
  color: var(--t3);
  margin-top: 3px;
}

.date-chip {
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  font-size: 12px;
  color: var(--t2);
  background: var(--surface-muted);
  border: 1px solid var(--border);
  padding: 7px 14px;
  border-radius: 999px;
}

.content {
  flex: 1;
  overflow-y: auto;
  padding: 18px 28px 28px;
}

.content.full-bleed {
  padding: 0;
  overflow: hidden;
  display: flex;
}
.content.full-bleed > * {
  flex: 1;
  min-width: 0;
}

@media (max-width: 768px) {
  .shell {
    flex-direction: column;
  }

  /* 窄屏：侧边栏折叠为顶部导航条 */
  .sidebar {
    width: 100%;
    flex-direction: row;
    align-items: center;
    gap: 12px;
    padding: 10px 14px;
    border-right: none;
    border-bottom: 1px solid var(--border);
  }

  .brand {
    padding: 0;
  }

  .brand-text p {
    display: none;
  }

  .nav {
    flex-direction: row;
    margin-left: auto;
  }

  .nav-item {
    padding: 8px 11px;
    font-size: 13px;
  }

  .side-section,
  .side-footer {
    display: none;
  }

  .topbar,
  .content {
    padding-left: 16px;
    padding-right: 16px;
  }
}
</style>
