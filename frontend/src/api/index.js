import axios from 'axios'

const http = axios.create({
  baseURL: '/api',
  timeout: 10000,
})

export function fetchMessages(params = {}) {
  return http.get('/messages', { params }).then((r) => r.data)
}

export function replyMessage(messageId, content) {
  return http.post(`/messages/${messageId}/reply`, { content }).then((r) => r.data)
}

// AI 生成回复建议（大模型响应较慢，单独放宽超时）
export function suggestReply(messageId) {
  return http.post(`/messages/${messageId}/suggest`, {}, { timeout: 35000 }).then((r) => r.data)
}

export function getHealth() {
  return http.get('/health', { timeout: 5000 }).then((r) => r.data)
}
