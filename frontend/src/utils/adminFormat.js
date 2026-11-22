// 运营页共享的错误描述与时间 / 状态 / 类别格式化工具。
import { describeError } from './apiError.js'

export function adminErrText(e, prefix) {
  const st = e?.response?.status
  if (st === 401) return `${prefix}：管理令牌无效，请在下方「管理令牌」输入正确的值`
  if (st === 503) return `${prefix}：服务端未配置审核令牌（ADMIN_TOKEN），管理接口已按 fail-closed 禁用`
  return `${prefix}：${describeError(e)}`
}

export function fmtTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return String(iso).slice(5, 16)
  const p = (n) => String(n).padStart(2, '0')
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

export function fmtStamp(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? String(iso) : d.toLocaleString()
}

export function statusText(s) {
  return {
    pending: '待审核',
    running: '抓取中',
    done: '已完成',
    failed: '失败',
    approved: '已通过',
    rejected: '已拒绝',
    cancelled: '已取消',
  }[s] || s
}

export function targetText(t) {
  return { bank: '纠错', community: '纠错', new_bank: '新增银行', new_community: '新增小区' }[t] || t
}

export function isNewPoi(t) {
  return t === 'new_bank' || t === 'new_community'
}

export function fieldText(f) {
  return {
    name: '名称',
    address: '地址',
    phone: '电话',
    business_hours: '营业时间',
    avg_price: '均价',
    built_year: '建成年代',
    property_fee: '物业费',
  }[f] || f || '字段'
}

export function sourceText(s) {
  return {
    amap: '高德抓取',
    user_correction: '用户纠错',
    estimated: '公开数据校准',
    manual: '手工录入',
  }[s] || s
}

export function categoryText(c) {
  return { bank: '银行', community: '小区', new_bank: '新增银行', new_community: '新增小区' }[c] || c || '—'
}
