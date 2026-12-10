// G7/G8 回归：收藏过滤与数字筛选校验（utils/listFilters.js）。
import test from 'node:test'
import assert from 'node:assert/strict'
import { validateNumberFilters, filterFavoriteItems } from '../src/utils/listFilters.js'

const favs = [
  { id: 1, type: 'community', name: '鹏益花园', address: '八卦一路', district: '福田区', avg_price: 61000, built_year: 2005 },
  { id: 2, type: 'community', name: '城市主场', address: '深南大道', district: '南山区', avg_price: null, built_year: 2018 },
  { id: 3, type: 'community', name: '招商花园', address: '南海大道', district: '南山区', avg_price: 82000, built_year: 1998 },
  { id: 4, type: 'bank', name: '招商银行八卦岭支行', address: '八卦路', district: '福田区', bank_type: '招商银行' },
]

test('G8：非法文本与 min > max 被拦住，不发后端', () => {
  assert.match(validateNumberFilters({ priceMin: 'abc' }), /最低价不是有效数字/)
  assert.match(validateNumberFilters({ priceMax: '5万' }), /最高价不是有效数字/)
  assert.match(validateNumberFilters({ priceMin: '90000', priceMax: '50000' }), /最低价不能大于最高价/)
  assert.match(validateNumberFilters({ yearMin: '2020', yearMax: '2010' }), /最早建成年不能晚于最晚建成年/)
  assert.match(validateNumberFilters({ yearMin: '2010.5' }), /最早建成年不是有效年份/)
  assert.equal(validateNumberFilters({ priceMin: '', priceMax: '', yearMin: '', yearMax: '' }), '')
  assert.equal(validateNumberFilters({ priceMin: '50000', priceMax: '90000', yearMin: '2000', yearMax: '2020' }), '')
})

test('G7：收藏模式按关键词 / 区县过滤', () => {
  const byKw = filterFavoriteItems(favs.slice(0, 3), { type: 'community', keyword: '招商' })
  assert.deepEqual(byKw.map((x) => x.id), [3])
  const byDistrict = filterFavoriteItems(favs.slice(0, 3), { type: 'community', district: '南山区' })
  assert.deepEqual(byDistrict.map((x) => x.id), [2, 3])
})

test('G7：收藏模式按价格 / 年份过滤，无价小区不被价格区间命中', () => {
  const byPrice = filterFavoriteItems(favs.slice(0, 3), { type: 'community', priceMin: '60000', priceMax: '70000' })
  assert.deepEqual(byPrice.map((x) => x.id), [1])
  const byYear = filterFavoriteItems(favs.slice(0, 3), { type: 'community', yearMin: '2010' })
  assert.deepEqual(byYear.map((x) => x.id), [2])
})

test('G7：银行收藏按银行类型过滤，无条件原样返回', () => {
  const banks = filterFavoriteItems([favs[3]], { type: 'bank', bankType: '招商银行' })
  assert.equal(banks.length, 1)
  assert.equal(filterFavoriteItems(favs, { type: 'bank' }).length, 4)
})
