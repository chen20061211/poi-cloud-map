import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { useFavorites, favoriteKey } from '../src/composables/useFavorites.js'
import { useSearchHistory } from '../src/composables/useSearchHistory.js'
import { amapNavUrl, telHref, formatShareText } from '../src/utils/mapActions.js'

describe('useFavorites：免登录收藏夹与小区 PK 对比', () => {
  it('收藏与取消收藏行为正确，区分 bank 与 community', () => {
    const { isFavorite, toggleFavorite } = useFavorites()
    const b1 = { id: 101, name: '招商银行(科技园支行)', district: '南山区' }
    const c1 = { id: 101, name: '科苑花园', district: '南山区', avg_price: 68000 }

    assert.equal(favoriteKey('bank', 101), 'bank:101')
    assert.equal(isFavorite('bank', 101), false)
    assert.equal(toggleFavorite('bank', b1), true)
    assert.equal(isFavorite('bank', 101), true)
    assert.equal(isFavorite('community', 101), false)

    assert.equal(toggleFavorite('community', c1), true)
    assert.equal(isFavorite('community', 101), true)

    assert.equal(toggleFavorite('bank', b1), false)
    assert.equal(isFavorite('bank', 101), false)
    toggleFavorite('community', c1)
  })

  it('小区对比最多 3 个，超限返回 full，支持移除与清空', () => {
    const { compareList, isComparing, toggleCompare, removeCompare, clearCompare, MAX_COMPARE } = useFavorites()
    clearCompare()
    assert.equal(MAX_COMPARE, 3)

    assert.equal(toggleCompare({ id: 1, name: '小区A' }).action, 'added')
    assert.equal(toggleCompare({ id: 2, name: '小区B' }).action, 'added')
    assert.equal(toggleCompare({ id: 3, name: '小区C' }).action, 'added')
    assert.equal(toggleCompare({ id: 4, name: '小区D' }).action, 'full')
    assert.equal(compareList.value.length, 3)
    assert.equal(isComparing(2), true)

    removeCompare(2)
    assert.equal(isComparing(2), false)
    assert.equal(compareList.value.length, 2)

    clearCompare()
    assert.equal(compareList.value.length, 0)
  })
})

describe('useSearchHistory：本地搜索历史去重与上限', () => {
  it('保留最近 5 条，重复词置顶，支持清空', () => {
    const { history, addHistory, clearHistory } = useSearchHistory()
    clearHistory()
    for (const q of ['招行', '科苑花园', '南山5万以下', '工行', '福田小区', '建行']) {
      addHistory(q)
    }
    assert.equal(history.value.length, 5)
    assert.equal(history.value[0], '建行')
    assert.ok(!history.value.includes('招行'))

    addHistory('工行')
    assert.equal(history.value[0], '工行')
    assert.equal(history.value.length, 5)

    clearHistory()
    assert.deepEqual(history.value, [])
  })
})

describe('mapActions：一键导航、电话直拨与位置卡片分享', () => {
  it('amapNavUrl 正确生成高德标记链接，无效坐标返回空串', () => {
    const url = amapNavUrl({ name: '招商银行', lng: 113.94, lat: 22.54 })
    assert.match(url, /^https:\/\/uri\.amap\.com\/marker\?position=113\.940000,22\.540000&name=/)
    assert.equal(amapNavUrl({ name: '空坐标', lng: 0, lat: 0 }), '')
    assert.equal(amapNavUrl(null), '')
  })

  it('telHref 提取首个可拨打号码，formatShareText 输出可读摘要', () => {
    assert.equal(telHref('0755-88886666;0755-99990000'), 'tel:0755-88886666')
    assert.equal(telHref('暂无'), '')
    const text = formatShareText('community', {
      name: '科苑花园', district: '南山区', address: '科苑路1号',
      avg_price: 68000, built_year: 2005, lng: 113.95, lat: 22.52,
    })
    assert.match(text, /科苑花园/)
    assert.match(text, /6\.8 万\/㎡/)
    assert.match(text, /https:\/\/uri\.amap\.com\/marker/)
  })
})
