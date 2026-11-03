<template>
  <div class="live-flow">
    <!-- 头部：标题 + 实时状态 -->
    <div class="lf-head">
      <div class="lf-title">
        <span class="live-chip"><i></i>LIVE</span>
        <h3>实时信号链路</h3>
      </div>
      <span class="lf-status" :class="pending > 0 ? 'busy' : 'clear'">
        {{ pending > 0 ? `${pending} 条消息待处理` : '全链路畅通' }}
      </span>
    </div>

    <!-- 信号舞台 -->
    <div class="stage">
      <svg viewBox="0 0 960 190" preserveAspectRatio="xMidYMid meet" role="img"
        aria-label="实时信号链路图：各平台消息流入统一枢纽，回复后回流平台">
        <defs>
          <pattern id="lf-dots" width="22" height="22" patternUnits="userSpaceOnUse">
            <circle cx="1.2" cy="1.2" r="1.2" fill="rgba(140,168,255,0.10)" />
          </pattern>
          <linearGradient id="lf-hub" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stop-color="#3370ff" />
            <stop offset="1" stop-color="#6c9bff" />
          </linearGradient>
          <!-- 三条入站轨道 + 一条出站轨道 -->
          <path id="lf-tk-feishu" d="M134,37 C250,37 300,95 424,95" fill="none" />
          <path id="lf-tk-wechat" d="M134,95 L424,95" fill="none" />
          <path id="lf-tk-dingtalk" d="M134,153 C250,153 300,95 424,95" fill="none" />
          <path id="lf-tk-out" d="M496,95 L836,95" fill="none" />
        </defs>

        <!-- 背景点阵 -->
        <rect x="0" y="0" width="960" height="190" fill="url(#lf-dots)" />

        <!-- 轨道描边 -->
        <use href="#lf-tk-feishu" class="track" :class="{ dim: !counts.feishu }" :stroke="PC.feishu" />
        <use href="#lf-tk-wechat" class="track" :class="{ dim: !counts.wechat }" :stroke="PC.wechat" />
        <use href="#lf-tk-dingtalk" class="track inactive" :stroke="PC.inactive" />
        <use href="#lf-tk-out" class="track out" :class="{ dim: !counts.replied }" :stroke="PC.out" />

        <!-- 入站脉冲：沿轨道流向枢纽 -->
        <g v-for="p in activePlatforms" :key="p.key">
          <circle class="lf-pulse" r="4.5" :fill="PC[p.key]">
            <animateMotion :dur="p.dur" begin="0s" repeatCount="indefinite">
              <mpath :href="`#lf-tk-${p.key}`" />
            </animateMotion>
          </circle>
          <circle class="lf-pulse" r="3" :fill="PC[p.key]" opacity="0.7">
            <animateMotion :dur="p.dur" :begin="`${p.dur / 2}s`" repeatCount="indefinite">
              <mpath :href="`#lf-tk-${p.key}`" />
            </animateMotion>
          </circle>
        </g>

        <!-- 出站脉冲：回复回流平台 -->
        <g v-if="counts.replied > 0">
          <circle class="lf-pulse" r="4.5" :fill="PC.out">
            <animateMotion dur="2.4s" begin="0.6s" repeatCount="indefinite">
              <mpath href="#lf-tk-out" />
            </animateMotion>
          </circle>
          <circle class="lf-pulse" r="3" :fill="PC.out" opacity="0.7">
            <animateMotion dur="2.4s" begin="1.8s" repeatCount="indefinite">
              <mpath href="#lf-tk-out" />
            </animateMotion>
          </circle>
        </g>

        <!-- 平台节点 -->
        <g v-for="(p, i) in nodes" :key="p.key" class="node" :class="{ inactive: !p.active }">
          <rect x="16" :y="p.cy - 23" width="118" height="46" rx="12"
            :fill="p.active ? 'rgba(30,44,78,0.9)' : 'rgba(30,44,78,0.45)'"
            :stroke="p.active ? PC[p.key] : PC.inactive" stroke-opacity="0.5" />
          <circle :cx="36" :cy="p.cy" r="5" :fill="p.active ? PC[p.key] : PC.inactive">
            <animate v-if="p.active" attributeName="opacity" values="1;0.35;1"
              :dur="`${2 + i * 0.4}s`" repeatCount="indefinite" />
          </circle>
          <text :x="50" :y="p.cy - 3" class="n-name" :fill="p.active ? '#dbe5ff' : '#5f6f93'">{{ p.name }}</text>
          <text :x="50" :y="p.cy + 13" class="n-cap" :fill="p.active ? '#7d8db4' : '#52628466'">
            {{ p.active ? '已接入' : '待接入' }}</text>
          <text :x="122" :y="p.cy + 5" class="n-count" text-anchor="end"
            :fill="p.active ? '#ffffff' : '#5f6f93'">{{ p.active ? p.count : '—' }}</text>
        </g>

        <!-- 中心枢纽 -->
        <g class="hub">
          <circle class="ring r1" cx="460" cy="95" r="34" fill="none" stroke="#3370ff" stroke-width="1.5" />
          <circle class="ring r2" cx="460" cy="95" r="34" fill="none" stroke="#6c9bff" stroke-width="1" />
          <circle cx="460" cy="95" r="34" fill="url(#lf-hub)" />
          <circle cx="460" cy="95" r="34" fill="none" stroke="rgba(255,255,255,0.35)" stroke-width="1" />
          <path
            d="M472 88a12.2 12.2 0 0 1-13 12.1 12.5 12.5 0 0 1-5-1l-7.8 1.6 2.2-5.3A12.1 12.1 0 1 1 472 88z"
            fill="none" stroke="#fff" stroke-width="2" stroke-linejoin="round"
            transform="translate(0 7)" />
          <text x="460" y="152" text-anchor="middle" class="hub-name">MessageHub</text>
          <text x="460" y="168" text-anchor="middle" class="hub-cap">统一消息枢纽</text>
        </g>

        <!-- 出站节点 -->
        <g class="node" :class="{ dim: !counts.replied }">
          <rect x="836" y="72" width="112" height="46" rx="12" fill="rgba(16,58,38,0.9)"
            stroke="#10d876" stroke-opacity="0.5" />
          <circle cx="856" cy="95" r="5" fill="#10d876" />
          <text x="870" y="92" class="n-name" fill="#d5ffe8">已回复</text>
          <text x="870" y="108" class="n-cap" fill="#6faf8e">回传平台</text>
          <text x="936" y="100" class="n-count" text-anchor="end" fill="#ffffff">{{ counts.replied }}</text>
        </g>
      </svg>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  counts: {
    type: Object,
    required: true,
    // { feishu, wechat, dingtalk, replied, total, pending }
  },
})

// 深色舞台上的平台色（比页面亮一档，保证对比度）
const PC = {
  feishu: '#6c9bff',
  wechat: '#10d876',
  dingtalk: '#58a6ff',
  out: '#10d876',
  inactive: '#5f6f93',
}

const nodes = computed(() => [
  { key: 'feishu', name: '飞书', cy: 37, count: props.counts.feishu, active: true },
  { key: 'wechat', name: '微信', cy: 95, count: props.counts.wechat, active: true },
  { key: 'dingtalk', name: '钉钉', cy: 153, count: props.counts.dingtalk, active: false },
])

const activePlatforms = computed(() =>
  nodes.value
    .filter((n) => n.active)
    .map((n, i) => ({ ...n, dur: `${2.6 + i * 0.5}s` }))
)

const pending = computed(() => props.counts.pending)
</script>

<style scoped>
.live-flow {
  background: linear-gradient(180deg, #101a30, var(--stage-bg));
  border: 1px solid #1d2a47;
  border-radius: var(--radius);
  overflow: hidden;
  box-shadow: var(--shadow-1);
  animation: fade-up 0.4s ease both;
}

/* 头部 */
.lf-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 20px 0;
}

.lf-title {
  display: flex;
  align-items: center;
  gap: 10px;
}

.lf-title h3 {
  font-size: 13.5px;
  font-weight: 600;
  color: #d7e1f8;
  letter-spacing: 0.5px;
}

.live-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-family: var(--mono);
  font-size: 10.5px;
  font-weight: 700;
  letter-spacing: 1.5px;
  color: #ff6b6b;
  background: rgba(255, 107, 107, 0.1);
  border: 1px solid rgba(255, 107, 107, 0.25);
  padding: 2px 8px;
  border-radius: 999px;
}

.live-chip i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #ff6b6b;
  animation: lf-blink 1.4s ease infinite;
}

@keyframes lf-blink {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.3;
  }
}

.lf-status {
  font-family: var(--mono);
  font-size: 11.5px;
  padding: 4px 11px;
  border-radius: 999px;
}

.lf-status.busy {
  color: #ffb35c;
  background: rgba(255, 152, 51, 0.1);
  border: 1px solid rgba(255, 152, 51, 0.28);
}

.lf-status.clear {
  color: #2fe08d;
  background: rgba(16, 216, 118, 0.08);
  border: 1px solid rgba(16, 216, 118, 0.25);
}

/* 舞台 */
.stage {
  padding: 2px 10px 6px;
}

.stage svg {
  display: block;
  width: 100%;
  height: auto;
}

/* 轨道 */
.track {
  stroke-width: 1.5;
  stroke-opacity: 0.4;
  stroke-dasharray: none;
}

.track.out {
  stroke-opacity: 0.35;
}

.track.dim {
  stroke-opacity: 0.14;
}

.track.inactive {
  stroke-opacity: 0.25;
  stroke-dasharray: 5 6;
}

/* 脉冲 */
.lf-pulse {
  filter: drop-shadow(0 0 4px rgba(140, 175, 255, 0.55));
}

/* 节点文字 */
.n-name {
  font-size: 13.5px;
  font-weight: 600;
}

.n-cap {
  font-size: 10px;
  letter-spacing: 0.5px;
}

.n-count {
  font-family: var(--mono);
  font-size: 15px;
  font-weight: 700;
}

/* 枢纽 */
.hub-name {
  font-family: var(--mono);
  font-size: 12px;
  font-weight: 700;
  fill: #e6edff;
  letter-spacing: 0.5px;
}

.hub-cap {
  font-size: 10.5px;
  fill: #7d8db4;
  letter-spacing: 2px;
}

.ring {
  transform-box: fill-box;
  transform-origin: center;
}

.ring.r1 {
  animation: lf-ring 2.6s cubic-bezier(0.22, 1, 0.36, 1) infinite;
}

.ring.r2 {
  animation: lf-ring 2.6s cubic-bezier(0.22, 1, 0.36, 1) infinite;
  animation-delay: 1.3s;
}

@keyframes lf-ring {
  0% {
    transform: scale(1);
    opacity: 0.8;
  }
  100% {
    transform: scale(1.75);
    opacity: 0;
  }
}

/* 减弱动态效果：停掉全部动画 */
@media (prefers-reduced-motion: reduce) {
  .lf-pulse {
    display: none;
  }

  .ring,
  .live-chip i {
    animation: none;
  }
}
</style>
