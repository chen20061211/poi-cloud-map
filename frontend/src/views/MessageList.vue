<template>
  <div class="message-list">
    <div class="toolbar">
      <label>
        平台
        <select v-model="platform" @change="load">
          <option value="">全部</option>
          <option value="feishu">飞书</option>
          <option value="wechat">微信</option>
          <option value="dingtalk">钉钉</option>
        </select>
      </label>
      <label>
        状态
        <select v-model="status" @change="load">
          <option value="">全部</option>
          <option value="received">待处理</option>
          <option value="replied">已回复</option>
        </select>
      </label>
      <button class="refresh" @click="load">刷新</button>
    </div>

    <div v-if="loading" class="empty">加载中...</div>
    <div v-else-if="!items.length" class="empty">暂无消息，等待平台消息接入</div>

    <div v-for="m in items" :key="m.id" class="card">
      <div class="card-head">
        <span class="platform" :class="m.platform">{{ platformName(m.platform) }}</span>
        <span class="sender">{{ m.sender_id }}</span>
        <span class="time">{{ formatTime(m.created_at) }}</span>
        <span class="status" :class="m.status">{{ m.status === 'replied' ? '已回复' : '待处理' }}</span>
      </div>
      <div class="content">{{ m.content }}</div>
      <div class="reply-box" v-if="m.status !== 'replied'">
        <input v-model="replies[m.id]" placeholder="输入回复内容..." @keyup.enter="doReply(m.id)" />
        <button @click="doReply(m.id)">回复</button>
      </div>
      <div class="replied-hint" v-else>已处理</div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { fetchMessages, replyMessage } from '../api/index.js'

const items = ref([])
const loading = ref(false)
const platform = ref('')
const status = ref('')
const replies = ref({})

async function load() {
  loading.value = true
  try {
    const data = await fetchMessages({ platform: platform.value, status: status.value })
    items.value = data.items
  } finally {
    loading.value = false
  }
}

async function doReply(id) {
  const content = (replies.value[id] || '').trim()
  if (!content) return
  await replyMessage(id, content)
  replies.value[id] = ''
  await load()
}

function platformName(p) {
  return { feishu: '飞书', wechat: '微信', dingtalk: '钉钉' }[p] || p
}

function formatTime(t) {
  return t ? new Date(t).toLocaleString('zh-CN') : ''
}

onMounted(load)
</script>

<style scoped>
.message-list { display: flex; flex-direction: column; gap: 12px; }
.toolbar { display: flex; gap: 16px; align-items: center; margin-bottom: 8px; }
.toolbar label { font-size: 13px; color: #4e5969; display: flex; align-items: center; gap: 6px; }
select { padding: 4px 8px; border: 1px solid #e5e6eb; border-radius: 6px; }
.refresh { padding: 6px 16px; background: #3370ff; color: #fff; border: none; border-radius: 6px; cursor: pointer; }
.card { background: #fff; border-radius: 10px; padding: 14px 16px; border: 1px solid #e5e6eb; }
.card-head { display: flex; gap: 12px; align-items: center; margin-bottom: 8px; }
.platform { font-size: 12px; padding: 2px 8px; border-radius: 4px; }
.platform.feishu { background: #e8f3ff; color: #3370ff; }
.platform.wechat { background: #e8fff3; color: #00b42a; }
.platform.dingtalk { background: #eef0ff; color: #4e52d6; }
.sender { color: #4e5969; font-size: 13px; }
.time { color: #86909c; font-size: 12px; margin-left: auto; }
.status { font-size: 12px; padding: 2px 8px; border-radius: 4px; }
.status.received { background: #fff7e8; color: #ff7d00; }
.status.replied { background: #e8ffea; color: #00b42a; }
.content { font-size: 14px; line-height: 1.6; }
.reply-box { display: flex; gap: 8px; margin-top: 10px; }
.reply-box input { flex: 1; padding: 8px 12px; border: 1px solid #e5e6eb; border-radius: 6px; }
.reply-box button { padding: 8px 16px; background: #3370ff; color: #fff; border: none; border-radius: 6px; cursor: pointer; }
.replied-hint { color: #86909c; font-size: 12px; margin-top: 8px; }
.empty { color: #86909c; text-align: center; padding: 40px 0; }
</style>
