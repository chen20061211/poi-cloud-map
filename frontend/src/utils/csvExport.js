// 前端 CSV 生成：只用于「导出选中 N 条」这类**当前页已加载**的小批量数据。
//
// 为什么不复用它替换后端的全量导出：后端的 `/poi/export/*.csv` 是按区县范围
// 查库导出，能覆盖全部记录；前端只有当前页 20 条，语义完全不同，混用会让
// 用户以为「导出 CSV」只导出了 20 条。这里单独提供 toCsv / downloadCsv，
// 给「导出选中」用，文案上也明确写「选中 N 条」。
//
// 两个容易被忽略、但会直接伤到用户的点：
// 1. Excel 默认按本地编码猜 CSV。不带 UTF-8 BOM 时中文会变成乱码，
//    所以 toCsv 默认在开头写 \uFEFF，downloadCsv 再做一次去重保护。
// 2. CSV 是会被 Excel 执行的。形如 `=HYPERLINK("http://…")` 的字段在 Excel
//    里是公式，不是文本；后端导出已有同类防护，前端生成的文件同样会被双击
//    打开，不能留这个洞。规则：以 = + - @ 或制表符 / 回车开头时，前置一个
//    单引号，Excel 会把它当纯文本（引号本身不显示）。

export const CSV_BOM = '\uFEFF'

// 这些字符会让 Excel / WPS 把单元格当公式求值
const FORMULA_LEAD = /^[=+\-@\t\r\n]/
// 含分隔符、引号或换行的字段必须整体加引号
const NEEDS_QUOTE = /[",\r\n]/

/**
 * 转义单个 CSV 字段。
 * @param {unknown} value
 * @returns {string}
 */
export function escapeCsvField(value) {
  if (value === null || value === undefined) return ''
  let text = String(value)
  // 与后端 _csv_cell 同口径：先剥前导空白再判公式字符——Excel 会忽略前导
  // 空格，" =1+1" 仍会被当公式执行，只看 text[0] 会被绕过。
  const lead = text.replace(/^\s+/, '')
  // 制表符/回车打头的单元格保持旧版行为（同样前置单引号），与后端一致。
  if (/^[\t\r]/.test(text) || FORMULA_LEAD.test(lead)) text = `'${text}`
  if (NEEDS_QUOTE.test(text)) return `"${text.replace(/"/g, '""')}"`
  return text
}

// 列定义允许写成 'name' 或 { key, label, format }，调用方不必为简单场景写对象
function normalizeColumns(columns) {
  return (Array.isArray(columns) ? columns : []).map((col) => {
    if (typeof col === 'string') return { key: col, label: col }
    return {
      key: col?.key,
      label: col?.label ?? col?.key ?? '',
      format: typeof col?.format === 'function' ? col.format : null,
    }
  })
}

function readCell(row, col) {
  if (col.format) return col.format(row)
  return col.key ? row?.[col.key] : ''
}

/**
 * 行数组 → CSV 文本（RFC 4180 风格，CRLF 换行）。
 * @param {Array<object>} rows
 * @param {Array<string|{key:string,label:string,format?:(row:object)=>unknown}>} columns
 * @param {{bom?: boolean}} [options] bom 默认 true（Excel 中文不乱码）
 * @returns {string}
 */
export function toCsv(rows, columns, options = {}) {
  const { bom = true } = options
  const cols = normalizeColumns(columns)
  const head = cols.map((c) => escapeCsvField(c.label)).join(',')
  const lines = [head]

  for (const row of Array.isArray(rows) ? rows : []) {
    // 空行（null / undefined）直接跳过；字段为空的行保留，空白格也是真实信息
    if (row === null || row === undefined) continue
    lines.push(cols.map((c) => escapeCsvField(readCell(row, c))).join(','))
  }

  const body = lines.join('\r\n')
  return bom ? CSV_BOM + body : body
}

// 文件名里不能出现的字符，统一替换成下划线，避免浏览器静默截断或拒绝下载
function safeFileName(name) {
  return String(name || 'export.csv').replace(/[\\/:*?"<>|]/g, '_')
}

/**
 * 触发浏览器下载。
 * 非浏览器环境（单测 / SSR）返回 false，不做任何 DOM 操作。
 * @param {string} filename
 * @param {string} csv
 * @returns {boolean} 是否真的发起了下载
 */
export function downloadCsv(filename, csv) {
  const text = csv === null || csv === undefined ? '' : String(csv)
  const withBom = text.startsWith(CSV_BOM) ? text : CSV_BOM + text

  if (typeof document === 'undefined' || typeof URL === 'undefined'
    || typeof URL.createObjectURL !== 'function') {
    return false
  }

  const blob = new Blob([withBom], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = safeFileName(filename)
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  setTimeout(() => URL.revokeObjectURL(url), 1000)
  return true
}
