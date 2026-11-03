<template>
  <div class="msg-card" :class="{ pending: m.status !== 'replied' }">
    <!-- 平台头像 -->
    <div class="avatar" :style="{ '--pc': platformColor }">
      <svg viewBox="0 0 24 24" fill="currentColor">
        <path :d="platformIcon" />
      </svg>
    </div>

    <div class="msg-main">
      <!-- 第一行：发送者 + 平台 + 类型 + 状态 + 时间 -->
      <div class="msg-head">
        <span class="sender">{{ senderLabel }}</span>
        <span class="chip" :style="{ '--pc': platformColor }">{{ platformName }}</span>
        <span class="type" v-if="m.type && m.type !== 'text'">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path :d="typeIcon" />
          </svg>
          {{ typeName }}
        </span>

        <span class="status" :class="m.status">
          <template v-if="m.status === 'replied'">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M20 6L9 17l-5-5" />
            </svg>
            已回复
          </template>
          <template v-else>待处理</template>
        </span>

        <span class="time" :title="fullTime">{{ timeText }}</span>
      </div>

      <!-- 内容气泡 -->
      <div class="bubble">{{ m.content }}</div>

      <!-- AI 建议区：未配置大模型时整体隐藏 -->
      <div class="ai-zone" v-if="aiEnabled">
        <button class="ai-trigger" v-if="!aiCardVisible" @click="generate">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z" />
            <path d="M19 15l.9 2.4L22 18.3l-2.1.9L19 21.6l-.9-2.4-2.1-.9 2.1-.9L19 15z" />
          </svg>
          AI 建议
        </button>

        <div class="ai-card" v-else :class="{ loading: aiLoading }" role="status">
          <div class="ai-head">
            <svg class="ai-spark" :class="{ blink: aiLoading }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z" />
              <path d="M19 15l.9 2.4L22 18.3l-2.1.9L19 21.6l-.9-2.4-2.1-.9 2.1-.9L19 15z" />
            </svg>
            <span class="ai-tag">AI 建议</span>
            <span class="ai-note" v-if="!aiLoading">采纳后可编辑 · 发送前请确认</span>
            <button class="ai-close" v-if="!aiLoading" @click="dismiss" aria-label="关闭 AI 建议">✕</button>
          </div>
          <div class="ai-body" v-if="aiLoading"><span>AI 正在分析消息并生成回复…</span></div>
          <div class="ai-error" v-else-if="aiError" role="alert">{{ aiError }}</div>
          <template v-else>
            <p class="ai-text">{{ aiSuggestion }}</p>
            <div class="ai-actions">
              <button class="ai-btn primary" @click="adopt">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M20 6L9 17l-5-5" />
                </svg>
                采纳
              </button>
              <button class="ai-btn" @click="generate">换一个</button>
            </div>
          </template>
        </div>
      </div>

      <!-- 回复区 -->
      <div class="reply-box" v-if="m.status !== 'replied'">
        <input
          ref="replyInput"
          v-model="draft"
          :placeholder="`回复 ${senderLabel} …`"
          aria-label="回复内容"
          @keyup.enter="send"
          :disabled="sending"
        />
        <button class="btn btn-primary" :disabled="sending || !draft.trim()" @click="send">
          <svg v-if="sending" class="spin" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round">
            <path d="M12 3a9 9 0 1 0 9 9" />
          </svg>
          <template v-else>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
              <path d="M22 2L11 13M22 2l-7 20-4-9-9-4 20-7z" />
            </svg>
            发送回复
          </template>
        </button>
      </div>

      <!-- 发送失败提示：保留草稿，给出重试出路 -->
      <div class="send-error" v-if="sendError" role="alert">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
          <path d="M12 9v4M12 17h.01M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" />
        </svg>
        <span>{{ sendError }}</span>
        <button class="err-close" @click="sendError = ''" aria-label="关闭错误提示">知道了</button>
      </div>

      <div class="replied-hint" v-else-if="m.status === 'replied'">已在统一入口完成处理并回传平台</div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, ref } from 'vue'
import { replyMessage, suggestReply } from '../api/index.js'
import {
  platformName as platformNameOf,
  platformColor as platformColorOf,
  platformIcon as platformIconOf,
  displayName,
} from '../utils/platform.js'

const props = defineProps({
  m: { type: Object, required: true },
  aiEnabled: { type: Boolean, default: false },
})
const emit = defineEmits(['replied'])

const draft = ref('')
const sending = ref(false)
const sendError = ref('')
const replyInput = ref(null)

// AI 建议状态
const aiCardVisible = ref(false)
const aiLoading = ref(false)
const aiSuggestion = ref('')
const aiError = ref('')

async function generate() {
  if (aiLoading.value) return
  aiCardVisible.value = true
  aiLoading.value = true
  aiError.value = ''
  aiSuggestion.value = ''
  try {
    const res = await suggestReply(props.m.id)
    if (res.suggestion) {
      aiSuggestion.value = res.suggestion
    } else {
      aiError.value = res.error || 'AI 建议暂不可用'
    }
  } catch {
    aiError.value = '网络异常，AI 建议生成失败，请重试'
  } finally {
    aiLoading.value = false
  }
}

function dismiss() {
  aiCardVisible.value = false
  aiSuggestion.value = ''
  aiError.value = ''
}

async function adopt() {
  if (!aiSuggestion.value) return
  draft.value = aiSuggestion.value
  dismiss()
  await nextTick()
  replyInput.value?.focus()
}

const platformName = computed(() => platformNameOf(props.m.platform))
const platformColor = computed(() => platformColorOf(props.m.platform))
const platformIcon = computed(() => platformIconOf(props.m.platform))
const senderLabel = computed(() => displayName(props.m))

const typeNames = { text: '文本', image: '图片', file: '文件', todo: '待办' }
const typeIcons = {
  image:
    'M3 5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5zm2 11l4.5-4.5 3 3L16 11l3 3M9.5 8.5a1.2 1.2 0 1 1-2.4 0 1.2 1.2 0 0 1 2.4 0z',
  file: 'M6 2h8l4 4v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zm8 0v5h5',
  todo: 'M8 6h13M8 12h13M8 18h13M3.5 6l1 1 2-2M3.5 12l1 1 2-2M3.5 18l1 1 2-2',
}
const typeName = computed(() => typeNames[props.m.type] || props.m.type)
const typeIcon = computed(() => typeIcons[props.m.type] || '')

// 后端时间为 UTC；无时区标记的 ISO 字符串按 UTC 解释，再由 Date 转本地时区
function parseUtc(s) {
  if (!s) return null
  let str = s.trim()
  if (!/Z$|[+-]\d{2}:?\d{2}$/i.test(str)) str += 'Z'
  str = str.replace(/(\.\d{3})\d+$/, '$1') // 微秒截断为毫秒，兼容 Safari
  const t = new Date(str)
  return isNaN(t) ? null : t
}

const timeText = computed(() => {
  const t = parseUtc(props.m.created_at)
  if (!t) return ''
  const diff = (Date.now() - t.getTime()) / 1000
  if (diff < 60) return '刚刚'
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`
  if (diff < 86400 && t.getDate() === new Date().getDate())
    return `今天 ${String(t.getHours()).padStart(2, '0')}:${String(t.getMinutes()).padStart(2, '0')}`
  return `${t.getMonth() + 1}/${t.getDate()} ${String(t.getHours()).padStart(2, '0')}:${String(t.getMinutes()).padStart(2, '0')}`
})

const fullTime = computed(() => {
  const t = parseUtc(props.m.created_at)
  return t ? t.toLocaleString('zh-CN') : ''
})

async function send() {
  const content = draft.value.trim()
  if (!content || sending.value) return
  sending.value = true
  sendError.value = ''
  try {
    const res = await replyMessage(props.m.id, content)
    // 后端闭环失败时返回 status=failed（HTTP 200），需显式处理
    if (res && res.status === 'failed') {
      sendError.value = `回传${platformName.value}失败：${res.error || '平台接口异常'}`
      return // 保留草稿供用户重试
    }
    draft.value = ''
    emit('replied')
  } catch {
    sendError.value = '网络异常，请检查服务状态后重试'
  } finally {
    sending.value = false
  }
}
</script>

<style scoped>
.msg-card {
  display: flex;
  gap: 14px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 16px 18px;
  transition: border-color 0.2s ease, box-shadow 0.2s ease, transform 0.2s ease;
  animation: fade-up 0.3s ease both;
}

.msg-card:hover {
  border-color: color-mix(in srgb, var(--brand) 35%, var(--border));
  box-shadow: var(--shadow-1);
}

.msg-card.pending {
  border-left: 3px solid var(--warning);
}

.avatar {
  width: 42px;
  height: 42px;
  border-radius: 10px;
  display: grid;
  place-items: center;
  color: #fff;
  background: linear-gradient(135deg, var(--pc), color-mix(in srgb, var(--pc) 72%, #000));
  flex-shrink: 0;
  box-shadow: 0 2px 6px color-mix(in srgb, var(--pc) 30%, transparent);
}

.avatar svg {
  width: 22px;
  height: 22px;
}

.msg-main {
  flex: 1;
  min-width: 0;
}

.msg-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.sender {
  font-weight: 600;
  font-size: 14px;
}

.chip {
  font-size: 11.5px;
  padding: 1px 7px;
  border-radius: 5px;
  color: var(--pc);
  background: color-mix(in srgb, var(--pc) 10%, white);
  font-weight: 500;
}

.type {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: 12px;
  color: var(--t3);
}

.type svg {
  width: 13px;
  height: 13px;
}

.status {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  padding: 2px 9px;
  border-radius: 999px;
  font-weight: 500;
}

.status svg {
  width: 11px;
  height: 11px;
}

.status.received {
  background: #fff7e8;
  color: var(--warning);
}

.status.replied {
  background: #e8ffea;
  color: var(--success);
}

.time {
  font-size: 12px;
  color: var(--t3);
  font-variant-numeric: tabular-nums;
}

.bubble {
  margin-top: 9px;
  display: inline-block;
  background: var(--bg);
  border: 1px solid transparent;
  border-radius: 4px 12px 12px 12px;
  padding: 9px 13px;
  font-size: 14px;
  line-height: 1.6;
  word-break: break-word;
  white-space: pre-wrap;
  max-width: 100%;
}

/* AI 建议区 */
.ai-zone {
  margin-top: 11px;
}

.ai-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12.5px;
  font-weight: 600;
  color: #7b61ff;
  background: linear-gradient(135deg, rgba(123, 97, 255, 0.09), rgba(123, 97, 255, 0.045));
  border: 1px solid rgba(123, 97, 255, 0.28);
  padding: 5px 12px;
  border-radius: 999px;
  transition: all 0.15s ease;
}

.ai-trigger svg {
  width: 14px;
  height: 14px;
}

.ai-trigger:hover {
  background: linear-gradient(135deg, rgba(123, 97, 255, 0.16), rgba(123, 97, 255, 0.08));
  border-color: rgba(123, 97, 255, 0.5);
  box-shadow: 0 2px 8px rgba(123, 97, 255, 0.18);
}

.ai-trigger:active {
  transform: scale(0.97);
}

.ai-card {
  border: 1px solid rgba(123, 97, 255, 0.3);
  border-radius: var(--radius-sm);
  background: linear-gradient(135deg, rgba(123, 97, 255, 0.055), rgba(123, 97, 255, 0.015));
  padding: 10px 13px;
  animation: fade-up 0.25s ease both;
}

.ai-head {
  display: flex;
  align-items: center;
  gap: 7px;
}

.ai-spark {
  width: 15px;
  height: 15px;
  color: #7b61ff;
  flex-shrink: 0;
}

.ai-spark.blink {
  animation: sparkle 1.1s ease infinite;
}

@keyframes sparkle {
  0%,
  100% {
    opacity: 1;
    transform: scale(1);
  }
  50% {
    opacity: 0.45;
    transform: scale(0.82) rotate(-12deg);
  }
}

.ai-tag {
  font-size: 12px;
  font-weight: 700;
  color: #7b61ff;
  letter-spacing: 0.3px;
}

.ai-note {
  font-size: 11.5px;
  color: var(--t3);
}

.ai-close {
  margin-left: auto;
  color: var(--t3);
  font-size: 12px;
  padding: 2px 6px;
  border-radius: 5px;
  flex-shrink: 0;
}

.ai-close:hover {
  background: rgba(123, 97, 255, 0.1);
  color: #7b61ff;
}

.ai-body {
  padding-top: 7px;
  font-size: 13px;
  color: var(--t3);
}

.ai-error {
  margin-top: 8px;
  font-size: 12.5px;
  color: #c2410c;
}

.ai-text {
  margin: 9px 0 10px;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--t1);
  word-break: break-word;
  white-space: pre-wrap;
}

.ai-actions {
  display: flex;
  gap: 8px;
}

.ai-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12.5px;
  font-weight: 600;
  padding: 5px 14px;
  border-radius: 7px;
  border: 1px solid var(--border);
  color: var(--t2);
  background: #fff;
  transition: all 0.15s ease;
}

.ai-btn svg {
  width: 12px;
  height: 12px;
}

.ai-btn:hover {
  border-color: rgba(123, 97, 255, 0.5);
  color: #7b61ff;
}

.ai-btn:active {
  transform: scale(0.97);
}

.ai-btn.primary {
  background: linear-gradient(135deg, #7b61ff, #9c8bff);
  border-color: transparent;
  color: #fff;
  box-shadow: 0 2px 8px rgba(123, 97, 255, 0.28);
}

.ai-btn.primary:hover {
  color: #fff;
  box-shadow: 0 3px 12px rgba(123, 97, 255, 0.4);
}

.reply-box {
  display: flex;
  gap: 8px;
  margin-top: 11px;
}

.reply-box input {
  flex: 1;
  padding: 8px 13px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 13.5px;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
  background: #fbfcfe;
}

.reply-box input:focus {
  border-color: var(--brand);
  box-shadow: 0 0 0 3px rgba(51, 112, 255, 0.12);
  background: #fff;
}

.send-error {
  margin-top: 10px;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: #c2410c;
  background: #fff1ec;
  border: 1px solid #ffd6c2;
  border-radius: var(--radius-sm);
  padding: 8px 12px;
  animation: fade-up 0.25s ease both;
}

.send-error svg {
  width: 15px;
  height: 15px;
  flex-shrink: 0;
  color: var(--danger);
}

.send-error span {
  flex: 1;
  min-width: 0;
  word-break: break-all;
}

.err-close {
  background: none;
  color: #c2410c;
  font-size: 12px;
  font-weight: 600;
  padding: 3px 6px;
  border-radius: 5px;
  flex-shrink: 0;
}

.err-close:hover {
  background: rgba(245, 63, 63, 0.1);
}

.replied-hint {
  margin-top: 10px;
  font-size: 12px;
  color: var(--t3);
  display: flex;
  align-items: center;
  gap: 5px;
}

.replied-hint::before {
  content: '';
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--success);
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

.spin {
  width: 14px;
  height: 14px;
  animation: spin 0.8s linear infinite;
}
</style>
