// WebSocket 实时推送客户端：连接后端 /api/ws，接收「新消息」事件并触发回调。
// 自动重连 + 心跳保活，失败时静默降级（前端轮询兜底）。

const HEARTBEAT_INTERVAL = 25000
const RECONNECT_DELAY = 3000

export function createRealtimeClient({ onEvent, onStatus } = {}) {
  let ws = null
  let reconnectTimer = null
  let heartbeatTimer = null
  let closed = false

  function buildUrl() {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws'
    return `${proto}://${location.host}/api/ws`
  }

  function connect() {
    if (closed) return
    try {
      ws = new WebSocket(buildUrl())
    } catch {
      scheduleReconnect()
      return
    }

    ws.onopen = () => {
      onStatus?.(true)
      startHeartbeat()
    }

    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data)
        if (msg && msg.event) onEvent?.(msg.event, msg.data)
      } catch {
        /* 忽略无法解析的消息 */
      }
    }

    ws.onerror = () => {
      onStatus?.(false)
    }

    ws.onclose = () => {
      onStatus?.(false)
      stopHeartbeat()
      scheduleReconnect()
    }
  }

  function startHeartbeat() {
    stopHeartbeat()
    heartbeatTimer = setInterval(() => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send('ping')
      }
    }, HEARTBEAT_INTERVAL)
  }

  function stopHeartbeat() {
    if (heartbeatTimer) {
      clearInterval(heartbeatTimer)
      heartbeatTimer = null
    }
  }

  function scheduleReconnect() {
    if (closed || reconnectTimer) return
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null
      connect()
    }, RECONNECT_DELAY)
  }

  function close() {
    closed = true
    stopHeartbeat()
    if (reconnectTimer) {
      clearTimeout(reconnectTimer)
      reconnectTimer = null
    }
    if (ws) {
      ws.onopen = ws.onmessage = ws.onerror = ws.onclose = null
      try {
        ws.close()
      } catch {
        /* 忽略 */
      }
      ws = null
    }
  }

  connect()
  return { close, reconnect: connect }
}
