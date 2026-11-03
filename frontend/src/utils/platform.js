// 平台元信息：名称 / 品牌色 / 品牌图标（SVG path），全局唯一来源
export const PLATFORM_META = {
  feishu: { name: '飞书', color: 'var(--feishu)', userLabel: '飞书用户' },
  wechat: { name: '微信', color: 'var(--wechat)', userLabel: '微信用户' },
  dingtalk: { name: '钉钉', color: 'var(--dingtalk)', userLabel: '钉钉用户' },
}

// 简化品牌图形：飞书=纸飞机 / 微信=双气泡 / 钉钉=闪电气泡
export const PLATFORM_ICONS = {
  feishu:
    'M20.6 3.4c.5-.5 1.3.2.9.8l-5.1 7.3 3.6.9c.6.2.7 1 .1 1.3l-9.9 5.9c-.5.3-1.1-.3-.8-.8l3.2-5.6-3.4-.9c-.6-.2-.8-1-.3-1.3L20.6 3.4zM4 14.5l4.2 1.2-1.6 2.8c-.2.4-.7.5-1 .2L3.7 17c-.4-.3-.4-.9 0-1.2l.3-1.3z',
  wechat:
    'M9.5 4C5.9 4 3 6.4 3 9.4c0 1.7 1 3.2 2.4 4.2l-.6 2 2.2-1.1c.5.1 1 .2 1.6.2h.4a5 5 0 0 1-.2-1.4c0-2.9 2.8-5.2 6.2-5.2h.4C14.8 5.7 12.4 4 9.5 4zM7.3 7.2a.9.9 0 1 1 0 1.8.9.9 0 0 1 0-1.8zm4.4 0a.9.9 0 1 1 0 1.8.9.9 0 0 1 0-1.8zM15 9.3c-3.1 0-5.6 2-5.6 4.5s2.5 4.5 5.6 4.5c.5 0 1-.1 1.4-.2l1.9 1-.5-1.8c1.2-.8 2-2 2-3.5 0-2.5-2.6-4.5-5.4-4.5h.6zm-2 2.1a.8.8 0 1 1 0 1.6.8.8 0 0 1 0-1.6zm3.6 0a.8.8 0 1 1 0 1.6.8.8 0 0 1 0-1.6z',
  dingtalk:
    'M12 2C6.5 2 2 5.9 2 10.7c0 2.8 1.6 5.3 4 6.9V21l3.4-1.9c.8.2 1.7.3 2.6.3 5.5 0 10-3.9 10-8.7S17.5 2 12 2zm4.6 7.4l-1.9 4c-.2.4-.6.5-1 .3l-2.1-1.5-1.4 1.3c-.2.2-.5.3-.8.2l-.5-2-2.6-.8c-.4-.1-.4-.6 0-.8l9.6-3.5c.4-.2.8.3.7.8z',
}

export function platformName(p) {
  return PLATFORM_META[p]?.name || p || '未知'
}

export function platformColor(p) {
  return PLATFORM_META[p]?.color || '#86909c'
}

export function platformIcon(p) {
  return PLATFORM_ICONS[p] || PLATFORM_ICONS.wechat
}

// 发送者展示名：sender_name 为空时降级为「平台用户 + ID 尾号」，避免裸露 openid
export function displayName(m) {
  if (m?.sender_name) return m.sender_name
  const label = PLATFORM_META[m?.platform]?.userLabel || '用户'
  const tail = m?.sender_id ? m.sender_id.slice(-4) : ''
  return tail ? `${label} ${tail}` : label
}
