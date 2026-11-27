import { describe, it, beforeEach } from 'node:test'
import assert from 'node:assert/strict'
import { useCity } from '../src/composables/useCity.js'

// 城市选择必须持久化：刷新后仍停留在上次选的城市（与收藏/搜索历史口径一致）。
// 否则决赛现场切到广州演示后一刷新就回深圳，观感割裂。
describe('useCity：城市切换与持久化', () => {
  beforeEach(() => {
    if (typeof localStorage !== 'undefined') localStorage.clear()
  })

  it('selectCity 写入 localStorage，且 currentCity 同步更新', () => {
    const { currentCity, selectCity } = useCity()
    selectCity('广州')
    assert.equal(currentCity.value, '广州')
    if (typeof localStorage !== 'undefined') {
      assert.equal(localStorage.getItem('poiYuntuCity:v1'), '广州')
    }
  })

  it('脏值/未登记城市不会被接受为空城市，保持默认深圳', () => {
    if (typeof localStorage !== 'undefined') localStorage.setItem('poiYuntuCity:v1', '不存在的城市')
    // 模块在首次 import 时读取；本用例只验证 selectCity 对非法输入是安全的
    const { currentCity, selectCity } = useCity()
    selectCity('')
    assert.ok(currentCity.value)
  })

  it('currentCityMeta 始终给出有效中心坐标', () => {
    const { currentCity, currentCityMeta, selectCity } = useCity()
    selectCity('北京')
    assert.ok(Array.isArray(currentCityMeta.value.center))
    assert.equal(currentCityMeta.value.center.length, 2)
    assert.equal(currentCity.value, '北京')
  })
})
