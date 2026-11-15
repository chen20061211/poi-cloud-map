import test from 'node:test'
import assert from 'node:assert/strict'
import {
  AREA_UNIT, formatThousands, formatMoney, formatPrice, formatArea, formatDistance, formatWan,
} from '../src/utils/formatUnits.js'

test('千分位：正数、零、负数与非法值', () => {
  assert.equal(formatThousands(1234567), '1,234,567')
  assert.equal(formatThousands(999), '999')
  assert.equal(formatThousands(1000), '1,000')
  assert.equal(formatThousands(0), '0')
  assert.equal(formatThousands(-1234), '-1,234')
  assert.equal(formatThousands(1234.5, 1), '1,234.5')
  assert.equal(formatThousands(null), '')
  assert.equal(formatThousands('abc'), '')
  assert.equal(formatThousands(Infinity), '')
})

test('价格统一 ¥ + 千分位 + /㎡', () => {
  assert.equal(AREA_UNIT, '㎡')
  assert.equal(formatMoney(98000), '¥98,000')
  assert.equal(formatMoney(0), '¥0')
  assert.equal(formatMoney(null), '—')
  assert.equal(formatMoney(''), '—')
  assert.equal(formatPrice(98000), '¥98,000/㎡')
  assert.equal(formatPrice(undefined), '—')
  // 不出现「万/㎡」「元/㎡」等旧写法
  assert.doesNotMatch(formatPrice(98000), /万|元/)
})

test('面积使用统一的 ㎡ 单位', () => {
  assert.equal(formatArea(12000), '12,000 ㎡')
  assert.equal(formatArea(88.5, 1), '88.5 ㎡')
  assert.equal(formatArea(null), '—')
})

test('距离按阈值自动切换 m / km', () => {
  assert.equal(formatDistance(0), '0 m')
  assert.equal(formatDistance(320), '320 m')
  assert.equal(formatDistance(999), '999 m')
  assert.equal(formatDistance(1000), '1.0 km')
  assert.equal(formatDistance(1500), '1.5 km')
  assert.equal(formatDistance(12345), '12.3 km')
  // 999.6 四舍五入后到 1000，必须切到 km，不能出现 "1000 m"
  assert.equal(formatDistance(999.6), '1.0 km')
  assert.equal(formatDistance(null), '')
  assert.equal(formatDistance(-5), '')
})

test('formatWan：元转万元一位小数，与地图/统计的「万」口径一致', () => {
  assert.equal(formatWan(98000), '9.8')
  assert.equal(formatWan(123000), '12.3')
  assert.equal(formatWan(50000, 2), '5.00')
  // 0 / 负数 / 非法值都不该显示成 "0.0万"，交给调用方 v-if 处理
  assert.equal(formatWan(0), '')
  assert.equal(formatWan(-100), '')
  assert.equal(formatWan(null), '')
  assert.equal(formatWan('abc'), '')
})
