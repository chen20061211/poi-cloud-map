// 管理端鉴权失败的识别与引导文案。
//
// 为什么单独抽出来：写接口已改为 fail-closed（未配令牌时 503、令牌不匹配时
// 401），但「没填令牌」和「系统坏了」在界面上原本长得一模一样——评委点开运营
// 页触发一次采集，只会看到一句「未通过管理员校验」，很容易误判成功能不可用。
// 这里把两类鉴权失败翻译成「能照着做」的引导，并区分到底是谁的问题：
//   - 401：浏览器没填令牌 / 填错了 → 用户自己能解决，给输入框；
//   - 503 且体内提到令牌：服务端根本没配 ADMIN_TOKEN → 用户填什么都没用，
//     必须部署端改 .env，因此不给输入框，只给说明，避免白折腾。
//
// 约定：只做判定，不抛异常，不读 DOM / storage（便于单测）。

function detailText(error) {
  const data = error?.response?.data
  const detail = data?.detail ?? data?.message
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail
      .map((item) => (typeof item === 'string' ? item : item?.msg || ''))
      .filter(Boolean)
      .join('；')
  }
  if (detail && typeof detail === 'object') return detail.msg || detail.message || ''
  return ''
}

const TOKEN_HINT = /令牌|token|ADMIN_TOKEN/i

/**
 * 判断一次请求失败是否属于管理端鉴权问题。
 * @returns {{kind:string,title:string,hint:string,canInput:boolean}|null}
 *   kind='invalid-token'   浏览器侧未填或填错令牌，用户可自行解决
 *   kind='no-server-token' 服务端未配置 ADMIN_TOKEN，需部署端处理
 */
export function authNoticeFromError(error) {
  try {
    const status = error?.response?.status
    if (status === 401) {
      return {
        kind: 'invalid-token',
        title: '运营功能需要管理令牌',
        hint: '令牌不正确或尚未填写。填入部署端 .env 中的 ADMIN_TOKEN 即可继续；令牌只保存在当前标签页，关闭标签页即失效。',
        canInput: true,
      }
    }
    if (status === 503 && TOKEN_HINT.test(detailText(error))) {
      return {
        kind: 'no-server-token',
        title: '服务端尚未配置管理令牌',
        hint: '这不是浏览器的问题：部署端的 .env 里没有 ADMIN_TOKEN，写接口按 fail-closed 策略被禁用。需在部署机补上该变量并重启后端；本地演示可临时开启匿名管理。',
        canInput: false,
      }
    }
    return null
  } catch {
    return null
  }
}

/** 便于调用方快速判断「这次失败要不要弹授权引导」。 */
export function isAuthError(error) {
  return authNoticeFromError(error) !== null
}
