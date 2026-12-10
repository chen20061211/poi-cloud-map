import test from 'node:test'
import assert from 'node:assert/strict'
import {
  CSV_BOM, escapeCsvField, toCsv, downloadCsv,
} from '../src/utils/csvExport.js'

const cols = [
  { key: 'name', label: '名称' },
  { key: 'address', label: '地址' },
]

test('默认带 UTF-8 BOM，否则 Excel 打开中文乱码', () => {
  const csv = toCsv([{ name: '甲', address: '乙' }], cols)
  assert.equal(csv[0], CSV_BOM)
  assert.equal(csv.charCodeAt(0), 0xfeff)
  // 显式关掉时不写 BOM，方便机器对拍
  assert.equal(toCsv([{ name: '甲' }], cols, { bom: false })[0], '名')
})

test('逗号与双引号按 RFC 4180 转义', () => {
  assert.equal(escapeCsvField('南山区,科技园'), '"南山区,科技园"')
  assert.equal(escapeCsvField('他说"你好"'), '"他说""你好"""')
  const csv = toCsv([{ name: 'a,b', address: 'c"d' }], cols, { bom: false })
  assert.equal(csv, '名称,地址\r\n"a,b","c""d"')
})

test('换行字段被整体引号包裹，不会把一行拆成两行', () => {
  const csv = toCsv([{ name: '第一行\n第二行', address: 'x' }], cols, { bom: false })
  const lines = csv.split('\r\n')
  assert.equal(lines.length, 2, '换行在引号内，不应多出一行')
  assert.ok(lines[1].startsWith('"第一行\n第二行"'))
  assert.equal(escapeCsvField('a\rb'), '"a\rb"')
})

test('公式注入：以 = + - @ 或制表符/回车开头的字段前置单引号', () => {
  assert.equal(escapeCsvField('=1+1'), "'=1+1")
  assert.equal(escapeCsvField('+86'), "'+86")
  assert.equal(escapeCsvField('-1'), "'-1")
  assert.equal(escapeCsvField('@SUM(A1)'), "'@SUM(A1)")
  assert.equal(escapeCsvField('\t起点'), "'\t起点")
  assert.equal(escapeCsvField('\r起点'), `"'\r起点"`)
  // 危险字符出现在中间不处理（不是公式），普通文本照原样输出
  assert.equal(escapeCsvField('a=1'), 'a=1')
  // 前缀在引号内侧，Excel 才会当作纯文本而不是把引号一起显示
  assert.equal(escapeCsvField('=HYPERLINK("http://x")'), `"'=HYPERLINK(""http://x"")"`)
})

test('空值、空行与空对象不产生 NaN / undefined 字面量', () => {
  assert.equal(escapeCsvField(null), '')
  assert.equal(escapeCsvField(undefined), '')
  assert.equal(escapeCsvField(''), '')
  const csv = toCsv([null, {}, { name: '甲' }], cols, { bom: false })
  assert.equal(csv, '名称,地址\r\n,\r\n甲,')
  assert.doesNotMatch(csv, /undefined|null|NaN/)
  // 非数组输入退化成只有表头，不抛异常
  assert.equal(toCsv(null, cols, { bom: false }), '名称,地址')
})

test('汉字原样保留，数值不加引号（Excel 才能求和）', () => {
  const csv = toCsv([{ name: '深圳湾一号', address: '后海' }], cols, { bom: false })
  assert.match(csv, /深圳湾一号,后海$/)
  assert.equal(escapeCsvField(12345), '12345')
})

test('列支持字符串简写与 format 派生列', () => {
  const out = toCsv(
    [{ name: '甲', price_origin: 'crawled' }],
    ['name', { key: 'price_origin', label: '来源', format: (r) => (r.price_origin === 'crawled' ? '实采' : r.price_origin) }],
    { bom: false },
  )
  assert.equal(out, 'name,来源\r\n甲,实采')
})

test('downloadCsv 在无 DOM 环境返回 false，不抛异常', () => {
  assert.equal(downloadCsv('x.csv', 'a,b'), false)
})

test('公式注入：前导空白不能绕过防护（Excel 会忽略前导空格）', () => {
  assert.equal(escapeCsvField(' =1+1'), "' =1+1")
  // 含双引号的字段还会整体加引号（RFC 4180），单引号前缀保留在引号内
  assert.equal(escapeCsvField('   =HYPERLINK("http://x")'), '"\'   =HYPERLINK(""http://x"")"')
  assert.equal(escapeCsvField('\t=1+1'), "'\t=1+1")
  assert.equal(escapeCsvField('  +86'), "'  +86")
  // 前导空白 + 普通文本不是公式，不加引号
  assert.equal(escapeCsvField('  正常名称'), '  正常名称')
  assert.equal(escapeCsvField(' 123'), ' 123')
})
