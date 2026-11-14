// 统一的错误文案：把 axios 错误翻成人能看懂的一句话。
//
// 为什么需要：直接拼 `e.message` 会得到 "Request failed with status code 429"
// 这类框架文案——限流、令牌失效、后端未启动三种情况在页面上长得一模一样，
// 演示时评委只会看到一句英文报错。这里把后端 `detail`、常见状态码、超时与
// 断连分别给出中文说明，未识别的才回退到通用文案。
//
// 约定：只返回字符串，绝不抛异常（错误提示本身不能成为新的错误源）。

const STATUS_HINTS = {
  400: '请求参数不合法，请检查输入',
  401: '未通过管理员校验，请在管理页填写正确令牌',
  403: '没有权限执行该操作',
  404: '接口不存在或数据已被删除',
  409: '操作冲突：可能已有抓取任务在排队，请稍后再试',
  422: '参数校验未通过，请检查输入格式',
  429: '请求过于频繁，请稍后再试',
  500: '服务端内部错误，请查看后端日志',
  502: '网关无法连接后端服务，请确认后端已启动',
  503: '服务暂不可用（如审核令牌未配置），请联系管理员',
  504: '后端响应超时，请稍后重试',
}

function detailToText(detail) {
  if (!detail) return ''
  if (typeof detail === 'string') return detail
  // FastAPI / Pydantic 的校验错误是一个数组：[{loc: [...], msg: '...'}]
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (typeof item === 'string') return item
        const where = Array.isArray(item?.loc) ? item.loc.filter((p) => p !== 'body').join('.') : ''
        const msg = item?.msg || ''
        return where ? `${where}：${msg}` : msg
      })
      .filter(Boolean)
      .join('；')
  }
  if (typeof detail === 'object') return detail.msg || detail.message || ''
  return ''
}

export function describeError(error, fallback = '网络异常，请稍后重试') {
  try {
    if (!error) return fallback

    const response = error.response
    if (response) {
      const detail = detailToText(response.data?.detail || response.data?.message)
      if (detail) return detail
      if (Array.isArray(response.data)) {
        const listText = detailToText(response.data)
        if (listText) return listText
      }
      const hint = STATUS_HINTS[response.status]
      return hint || `请求失败（HTTP ${response.status}）`
    }

    // 没有 response 说明请求没到后端：超时、断连、DNS/跨域
    const code = error.code || ''
    const message = String(error.message || '')
    if (code === 'ECONNABORTED' || /timeout/i.test(message)) {
      return '请求超时，请稍后重试'
    }
    if (code === 'ERR_NETWORK' || /Network Error|Failed to fetch/i.test(message)) {
      return '无法连接后端服务，请确认后端已启动且网络可达'
    }
    if (/cancel/i.test(message)) return '请求已取消'
    return message || fallback
  } catch (e) {
    return fallback
  }
}
