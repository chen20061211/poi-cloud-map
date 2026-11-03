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

export function getHealth() {
  return http.get('/health', { timeout: 5000 }).then((r) => r.data)
}
