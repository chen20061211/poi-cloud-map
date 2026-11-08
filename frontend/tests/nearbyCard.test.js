import test from 'node:test'
import assert from 'node:assert/strict'
import {
  nearbyItemKey, buildNearbyCardData, panelPopupPosition,
} from '../src/utils/nearbyCard.js'

test('列表项 key 带类型前缀，银行与小区同 id 不串卡', () => {
  assert.equal(nearbyItemKey('community', { id: 7 }), 'community:7')
  assert.notEqual(nearbyItemKey('bank', { id: 7 }), nearbyItemKey('community', { id: 7 }))
})

test('有图层缓存时优先用完整点位，距离与来源仍来自列表条目', () => {
  const item = { id: 7, name: '鹏益花园', distance: 130, avg_price: 61000 }
  const full = {
    id: 7, name: '鹏益花园', lng: 114.09, lat: 22.56,
    avg_price: 62000, price_low: 52000, price_high: 70000,
    confidence: 0.72, property_fee: 2.5, facility_types: ['地铁'],
    district: '福田区', address: '八卦一路',
  }
  const data = buildNearbyCardData(item, full, '工商银行(八卦岭支行)')
  assert.equal(data.avg_price, 62000, '应采用图层缓存里的完整点位')
  assert.equal(data.price_low, 52000)
  assert.equal(data.facility_types[0], '地铁')
  assert.equal(data._nearbyDistance, 130)
  assert.equal(data._nearbyFrom, '工商银行(八卦岭支行)')
  assert.equal(item.distance, 130, '不得污染源数据')
})

test('图层未载入时用周边接口自身数据，并从 facilities 补配套类别', () => {
  const item = {
    id: 9, name: '城市主场', distance: 270, avg_price: 58000,
    facilities: [{ type: '商场' }, { type: '医院' }, { type: '商场' }, {}],
  }
  const data = buildNearbyCardData(item, null)
  assert.deepEqual(data.facility_types, ['商场', '医院'])
  assert.equal(data._nearbyDistance, 270)
  assert.equal(data._nearbyFrom, '')
})

test('宽屏把卡片摆在面板右侧，与面板顶端对齐', () => {
  const container = { left: 0, top: 0, width: 1000, height: 700 }
  const panel = { left: 16, top: 180, right: 276, bottom: 500 }
  assert.deepEqual(panelPopupPosition(container, panel), { left: 288, top: 180 })
})

test('窄屏右侧放不下时改走面板下方，并 clamp 回容器可见区', () => {
  const container = { left: 0, top: 0, width: 390, height: 520 }
  const panel = { left: 8, top: 300, right: 268, bottom: 620 }
  const pos = panelPopupPosition(container, panel)
  assert.equal(pos.left, 8, '左侧对齐面板')
  assert.equal(pos.top, Math.max(container.height - 260 - 8, 8), '短屏幕不得越出容器底部')
})

test('容器极小也返回合法坐标，不产生 NaN / 负值', () => {
  const container = { left: 20, top: 40, width: 120, height: 90 }
  const panel = { left: 28, top: 100, right: 110, bottom: 140 }
  const pos = panelPopupPosition(container, panel)
  assert.ok(Number.isFinite(pos.left) && Number.isFinite(pos.top))
  assert.ok(pos.left >= 8 && pos.top >= 8)
})
