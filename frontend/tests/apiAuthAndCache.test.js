import test from 'node:test'
import assert from 'node:assert/strict'
import { needsAdminToken } from '../src/api/poi.js'
import { zoomToPct, pctToZoom, ZOOM_MIN, ZOOM_MAX } from '../src/views/map/useMapZoomSlider.js'
import { bankRank, markerKey } from '../src/views/map/mapPins.js'
import { locateErrorText } from '../src/views/map/useMapLocator.js'
import { adminErrText, fmtTime, statusText, fieldText, sourceText } from '../src/utils/adminFormat.js'

test('needsAdminToken：公开 POST（一句话查 / 提交纠错）不附带管理令牌也不误弹引导', () => {
  assert.equal(needsAdminToken({ method: 'post', url: '/poi/ask' }), false)
  assert.equal(needsAdminToken({ method: 'POST', url: '/poi/ask?debug=1' }), false)
  assert.equal(needsAdminToken({ method: 'post', url: '/poi/corrections' }), false)
  assert.equal(needsAdminToken({ method: 'post', url: '/poi/corrections/' }), false)
})

test('needsAdminToken：管理写操作与管理端只读 GET 均识别为需要令牌', () => {
  assert.equal(needsAdminToken({ method: 'post', url: '/poi/corrections/12/review' }), true)
  assert.equal(needsAdminToken({ method: 'post', url: '/poi/crawl' }), true)
  assert.equal(needsAdminToken({ method: 'put', url: '/poi/crawl/config' }), true)
  assert.equal(needsAdminToken({ method: 'delete', url: '/poi/banks/1' }), true)

  assert.equal(needsAdminToken({ method: 'get', url: '/poi/crawl/tasks' }), true)
  assert.equal(needsAdminToken({ method: 'get', url: '/poi/crawl/tasks/9/items' }), true)
  assert.equal(needsAdminToken({ method: 'get', url: '/poi/corrections?status=pending' }), true)
  assert.equal(needsAdminToken({ method: 'get', url: '/poi/edits' }), true)
  assert.equal(needsAdminToken({ method: 'get', url: '/poi/export/data-edits.csv' }), true)
})

test('needsAdminToken：公开只读 GET 返回 false', () => {
  assert.equal(needsAdminToken({ method: 'get', url: '/poi/banks' }), false)
  assert.equal(needsAdminToken({ method: 'get', url: '/poi/map' }), false)
  assert.equal(needsAdminToken({ method: 'get', url: '/health' }), false)
  assert.equal(needsAdminToken({ method: 'get', url: '/poi/stats/freshness' }), false)
  assert.equal(needsAdminToken({ method: 'get', url: '/poi/stats/service-coverage' }), false)
  assert.equal(needsAdminToken({ method: 'get', url: '/poi/corrections/recent-approved' }), false)
  assert.equal(needsAdminToken({ method: 'get', url: '/poi/corrections/recent-approved?limit=8' }), false)
})

test('缩放滑块换算：边界夹紧与往返一致', () => {
  assert.equal(zoomToPct(ZOOM_MIN), 0)
  assert.equal(zoomToPct(ZOOM_MAX), 100)
  assert.equal(zoomToPct(0), 0)
  assert.equal(zoomToPct(99), 100)
  assert.equal(pctToZoom(0), ZOOM_MIN)
  assert.equal(pctToZoom(100), ZOOM_MAX)
  assert.equal(pctToZoom(zoomToPct(12)), 12)
})

test('图钉工具：银行层级权重与 markerKey 区分簇与单点', () => {
  assert.equal(bankRank('招商银行总行'), 4)
  assert.equal(bankRank('中国银行深圳分行'), 3)
  assert.equal(bankRank('工商银行科技园支行'), 2)
  assert.equal(bankRank('ATM 机'), 1)

  const clusterKey = markerKey({ _type: 'bank', isCluster: true, clusterId: 7, lng: 114.05, lat: 22.54 })
  const pointKey = markerKey({ _type: 'bank', isCluster: false, _raw: { id: 7 }, lng: 114.05, lat: 22.54 })
  assert.notEqual(clusterKey, pointKey)
  assert.match(clusterKey, /^bank:c:7:/)
  assert.match(pointKey, /^bank:p:7:/)
})

test('定位错误翻译：组合权限状态与非安全上下文提示', () => {
  const msg = locateErrorText({ message: '定位超时' }, 'denied', true)
  assert.match(msg, /定位超时/)
  assert.match(msg, /权限已被拒绝/)
  assert.match(msg, /HTTPS/)
})

test('adminFormat：错误翻译与标签映射完整', () => {
  assert.match(adminErrText({ response: { status: 401 } }, '保存失败'), /管理令牌无效/)
  assert.match(adminErrText({ response: { status: 503 } }, '保存失败'), /ADMIN_TOKEN/)
  assert.equal(statusText('cancelled'), '已取消')
  assert.equal(fieldText('avg_price'), '均价')
  assert.equal(sourceText('manual'), '手工录入')
  assert.equal(fmtTime(''), '')
})
