<template>
  <div class="connectors">
    <!-- 顶部说明 -->
    <div class="intro">
      <div class="intro-icon">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="M9 7V3M15 7V3M7 7h10a2 2 0 0 1 2 2v3a4 4 0 0 1-4 4H9a4 4 0 0 1-4-4V9a2 2 0 0 1 2-2zM12 16v3a2 2 0 1 0 4 0" />
        </svg>
      </div>
      <div>
        <h3>连接器架构</h3>
        <p>每个平台对应一个连接器 Connector，负责将平台消息体解析并转换为内部统一标准格式 UnifiedMessage，实现「一套系统，多端汇聚」。</p>
      </div>
    </div>

    <!-- 连接器卡片 -->
    <div class="grid">
      <div v-for="c in connectors" :key="c.key" class="card" :class="{ inactive: !c.active }"
        :style="{ '--pc': c.color }">
        <div class="card-head">
          <div class="logo">
            <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <path :d="PLATFORM_ICONS[c.key]" />
            </svg>
          </div>
          <div class="title">
            <h4>{{ c.name }}</h4>
            <span class="mode">{{ c.mode }}</span>
          </div>
          <span class="state" :class="c.active ? 'on' : 'off'">
            <i></i>{{ c.active ? '已连接' : '规划中' }}
          </span>
        </div>

        <ul class="feats">
          <li v-for="f in c.feats" :key="f">{{ f }}</li>
        </ul>

        <div class="foot">
          <span class="endpoint" :title="c.endpoint">{{ c.endpoint }}</span>
        </div>
      </div>
    </div>

    <!-- 统一格式说明 -->
    <div class="unified">
      <h3>统一消息标准格式 UnifiedMessage</h3>
      <p class="unified-desc">所有平台消息接入后，统一映射为以下标准结构，再进入存储、展示与回复闭环。</p>
      <div class="fields">
        <span v-for="f in fields" :key="f.name" class="field">
          <code>{{ f.name }}</code>
          <em>{{ f.desc }}</em>
        </span>
      </div>
    </div>
  </div>
</template>

<script setup>
import { PLATFORM_ICONS } from '../utils/platform.js'

const connectors = [
  {
    key: 'feishu',
    name: '飞书',
    color: '#3370ff',
    mode: '企业自建应用 · 长连接',
    active: true,
    feats: [
      'WebSocket 长连接接收事件，无需公网回调',
      '事件订阅：接收消息 im.message.receive_v1',
      '回复通道：im:message:send 发送消息',
    ],
    endpoint: 'POST /api/webhook/feishu',
  },
  {
    key: 'wechat',
    name: '微信',
    color: '#07c160',
    mode: '公众号测试号 · HTTP 回调',
    active: true,
    feats: [
      '服务器配置校验 + XML 消息回调解析',
      '被动回复：5 秒内确认收到',
      '客服消息：统一入口回复发回用户',
    ],
    endpoint: 'POST /api/webhook/wechat',
  },
  {
    key: 'dingtalk',
    name: '钉钉',
    color: '#1677ff',
    mode: '企业机器人 · Stream 模式',
    active: false,
    feats: [
      '决赛阶段接入（+3 分附加分）',
      '复用连接器基类，只需实现解析与发送',
      '统一格式无需改动，前端自动识别',
    ],
    endpoint: 'POST /api/webhook/dingtalk',
  },
]

const fields = [
  { name: 'platform', desc: '平台标识' },
  { name: 'platform_message_id', desc: '平台消息 ID' },
  { name: 'platform_conversation_id', desc: '会话标识' },
  { name: 'sender_id / sender_name', desc: '发送者' },
  { name: 'type', desc: 'text / image / file / todo' },
  { name: 'content', desc: '统一转换后的内容' },
  { name: 'direction', desc: 'inbound / outbound' },
  { name: 'raw', desc: '原始 payload 可追溯' },
]
</script>

<style scoped>
.connectors {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* 架构说明条 */
.intro {
  display: flex;
  gap: 14px;
  align-items: flex-start;
  background: linear-gradient(120deg, var(--brand-50), #f5f8ff 70%);
  border: 1px solid var(--brand-100);
  border-radius: var(--radius);
  padding: 16px 20px;
}

.intro-icon {
  width: 40px;
  height: 40px;
  border-radius: 10px;
  background: var(--brand);
  color: #fff;
  display: grid;
  place-items: center;
  flex-shrink: 0;
  box-shadow: 0 3px 8px rgba(51, 112, 255, 0.3);
}

.intro-icon svg {
  width: 21px;
  height: 21px;
}

.intro h3 {
  font-size: 14.5px;
  margin-bottom: 4px;
}

.intro p {
  font-size: 12.8px;
  color: var(--t2);
  line-height: 1.6;
}

/* 卡片网格 */
.grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 14px;
}

.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-top: 3px solid var(--pc);
  border-radius: var(--radius);
  padding: 18px;
  box-shadow: var(--shadow-1);
  transition: transform 0.2s ease, box-shadow 0.2s ease;
}

.card:hover {
  transform: translateY(-3px);
  box-shadow: var(--shadow-2);
}

.card.inactive {
  opacity: 0.72;
}

.card-head {
  display: flex;
  align-items: center;
  gap: 12px;
}

.logo {
  width: 42px;
  height: 42px;
  border-radius: 10px;
  display: grid;
  place-items: center;
  color: #fff;
  background: var(--pc);
  flex-shrink: 0;
}

.logo svg {
  width: 22px;
  height: 22px;
}

.title h4 {
  font-size: 15px;
}

.mode {
  font-size: 11.5px;
  color: var(--t3);
}

.state {
  margin-left: auto;
  font-size: 11.5px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 9px;
  border-radius: 999px;
  font-weight: 500;
}

.state i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.state.on {
  background: #e8ffea;
  color: var(--success);
}

.state.on i {
  background: var(--success);
}

.state.off {
  background: #f2f3f5;
  color: var(--t3);
}

.state.off i {
  background: var(--t4);
}

.feats {
  list-style: none;
  margin: 14px 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.feats li {
  font-size: 12.8px;
  color: var(--t2);
  padding-left: 16px;
  position: relative;
  line-height: 1.5;
}

.feats li::before {
  content: '';
  position: absolute;
  left: 2px;
  top: 7px;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--pc);
  opacity: 0.55;
}

.foot {
  border-top: 1px dashed var(--border);
  padding-top: 10px;
}

.endpoint {
  font-family: 'JetBrains Mono', Consolas, monospace;
  font-size: 11.5px;
  color: var(--t3);
  background: var(--bg);
  border-radius: 6px;
  padding: 4px 8px;
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 统一格式 */
.unified {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 18px 20px;
  box-shadow: var(--shadow-1);
}

.unified h3 {
  font-size: 14.5px;
  margin-bottom: 4px;
}

.unified-desc {
  font-size: 12.5px;
  color: var(--t3);
  margin-bottom: 14px;
}

.fields {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.field {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 6px 11px;
}

.field code {
  font-family: 'JetBrains Mono', Consolas, monospace;
  font-size: 12px;
  color: var(--brand);
  font-weight: 600;
}

.field em {
  font-style: normal;
  font-size: 11.5px;
  color: var(--t3);
}

@media (max-width: 900px) {
  .grid {
    grid-template-columns: 1fr;
  }
}
</style>
