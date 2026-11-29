// 假高德 JS API：给 Playwright 用，让「真实地图交互」在没有 Key、没有网络的机器上也能测。
//
// 为什么需要：地图渲染、聚合簇弹窗、框选查询、热力图这几条路径原本一行自动化测试都没有——
// 单元测试跑不到（它们是浏览器 DOM + AMap 对象的耦合逻辑），e2e 也没覆盖（原来的 e2e 只
// 断言「地图挂了搜索还能用」的降级行为）。于是「地图给人一种能跑的感觉，但逻辑没人守」。
//
// 这个替身只模拟项目真正用到的那部分 API，语义尽量贴近高德 2.0：
//   Map / Marker / Icon / Size / LngLat / Bounds / Circle / Scale /
//   Geolocation / CitySearch / MouseTool / HeatMap
// 并且把状态挂在 window.__fakeAMap 上，测试可以直接读「现在有几个 marker」，
// 也可以调用 __fakeAMap.trigger('moveend') 模拟拖动、__fakeAMap.drawRect(...) 模拟框选。
export const FAKE_AMAP_INIT = `
(() => {
  const state = {
    maps: [],
    markers: [],
    controls: [],
    heatmap: null,
    heatmapData: null,
    events: {},
    listeners: {},
  }

  class LngLat {
    constructor(lng, lat) { this.lng = Number(lng); this.lat = Number(lat) }
    getLng() { return this.lng }
    getLat() { return this.lat }
    get lnglat() { return [this.lng, this.lat] }
  }

  class Pixel {
    constructor(x, y) { this.x = x; this.y = y }
    getX() { return this.x }
    getY() { return this.y }
  }

  class Size {
    constructor(w, h) { this.width = w; this.height = h }
  }

  class Bounds {
    constructor(sw, ne) { this.sw = sw; this.ne = ne }
    getSouthWest() { return this.sw }
    getNorthEast() { return this.ne }
    contains(p) {
      if (!p) return false
      return p.lng >= this.sw.lng && p.lng <= this.ne.lng && p.lat >= this.sw.lat && p.lat <= this.ne.lat
    }
  }

  class Icon {
    constructor(opts) { Object.assign(this, opts || {}) }
  }

  function makeEmitter(target) {
    target._handlers = {}
    target.on = function (name, fn) {
      ;(this._handlers[name] = this._handlers[name] || []).push(fn)
      return this
    }
    target.off = function (name, fn) {
      const list = this._handlers[name] || []
      this._handlers[name] = fn ? list.filter((f) => f !== fn) : []
      return this
    }
    target.emit = function (name, payload) {
      ;(this._handlers[name] || []).slice().forEach((fn) => fn(payload))
      return this
    }
    return target
  }

  class Map {
    constructor(el, opts) {
      opts = opts || {}
      this.el = el
      this.zoom = opts.zoom || 12
      this.center = new LngLat(opts.center?.[0] ?? 114.057868, opts.center?.[1] ?? 22.543099)
      // 视野按「中心 + 固定半宽」模拟：经度 0.12°、纬度 0.09°，足够让 bbox 有效
      this.halfLng = 0.12
      this.halfLat = 0.09
      this.overlays = []
      makeEmitter(this)
      state.maps.push(this)
    }
    setDefaultCursor(c) { this.cursor = c; return this }
    getZoom() { return this.zoom }
    setZoom(z) { this.zoom = Math.min(20, Math.max(3, z)); this.emit('zoomend'); return this }
    getCenter() { return this.center }
    setZoomAndCenter(z, center) {
      this.zoom = z
      if (center) this.center = new LngLat(center[0], center[1])
      this.emit('zoomend')
      this.emit('moveend')
      return this
    }
    setCenter(c) { this.center = new LngLat(c[0], c[1]); this.emit('moveend'); return this }
    setFitView() { return this }
    getBounds() {
      return new Bounds(
        new LngLat(this.center.lng - this.halfLng, this.center.lat - this.halfLat),
        new LngLat(this.center.lng + this.halfLng, this.center.lat + this.halfLat),
      )
    }
    lngLatToContainer(p) {
      // 容器像素换算：把经纬度线性映射到 0~容器宽高的相对位置
      const b = this.getBounds()
      const x = ((p.getLng() - b.sw.lng) / (b.ne.lng - b.sw.lng)) * 1280
      const y = ((b.ne.lat - p.getLat()) / (b.ne.lat - b.sw.lat)) * 800
      return new Pixel(x, y)
    }
    addControl(c) { state.controls.push(c); return this }
    plugin(_names, cb) { if (cb) setTimeout(cb, 0); return this }
    add(overlay) { this.overlays.push(overlay); return this }
    remove(overlay) { this.overlays = this.overlays.filter((o) => o !== overlay); return this }
  }

  class Marker {
    constructor(opts) {
      opts = opts || {}
      this.opts = opts
      this.position = opts.position ? new LngLat(opts.position[0], opts.position[1]) : new LngLat(0, 0)
      this.extData = opts.extData
      this.map = null
      this.el = document.createElement('div')
      this.el.className = 'fake-marker'
      this.el.style.cssText = 'position:absolute;left:-9999px;top:-9999px;width:1px;height:1px'
      document.body.appendChild(this.el)
      makeEmitter(this)
      state.markers.push(this)
    }
    setMap(m) {
      this.map = m
      if (m) m.add(this)
      return this
    }
    getMap() { return this.map }
    setPosition(p) { this.position = new LngLat(p[0], p[1]); return this }
    getPosition() { return this.position }
    setOptions(o) { Object.assign(this.opts, o || {}); if (o && o.extData) this.extData = o.extData; return this }
    setExtData(d) { this.extData = d; return this }
    getExtData() { return this.extData }
    show() { return this }
    hide() { return this }
  }

  class Circle {
    constructor(opts) { this.opts = opts || {} }
    setMap() { return this }
  }

  class Scale { constructor(opts) { this.opts = opts || {} } }

  class Geolocation {
    constructor(opts) { this.opts = opts || {} }
    getCurrentPosition(cb) {
      cb('complete', { position: new LngLat(114.06, 22.54), accuracy: 50, location_type: 'html5' })
    }
  }

  class CitySearch {
    getLocalCity(cb) { cb('complete', { city: '深圳市', province: '广东省' }) }
  }

  class MouseTool {
    constructor(map) { this.map = map; state.mouseTool = this; makeEmitter(this) }
    rectangle() { state.rectangleArmed = true; return this }
    close() { state.rectangleArmed = false; return this }
    // 测试用：模拟用户拖出一个矩形，回调收到一个带 getBounds() 的覆盖物
    _complete(rectBounds) {
      // 真实高德 MouseTool 画出的 Rectangle 是覆盖物，带 setMap；测试桩也要带，
      // 否则切到「选点测算」时 closeBox() 调 setMap(null) 会抛错中断状态切换。
      const overlay = { getBounds: () => rectBounds, setMap(m) { this.map = m; return this } }
      this.emit('draw', { obj: overlay })
    }
  }

  class HeatMap {
    constructor(map) { this.map = map; state.heatmap = this }
    setDataSet(d) { state.heatmapData = d; return this }
    show() { return this }
    hide() { return this }
    setMap(m) { this.map = m; return this }
  }

  window.AMap = {
    Map, Marker, Icon, Size, LngLat, Bounds, Circle, Scale, Geolocation, CitySearch, MouseTool, HeatMap,
    Pixel,
  }

  // 测试钩子
  state.trigger = (name, payload) => {
    const m = state.maps[state.maps.length - 1]
    if (m) m.emit(name, payload)
  }
  state.markerCount = () => state.markers.filter((m) => m.map).length
  state.markerByExtData = (predicate) => state.markers.find((m) => m.map && predicate(m.extData))
  // 模拟框选：以中心为基准画一个矩形
  state.drawRect = (halfLng = 0.05, halfLat = 0.04) => {
    const map = state.maps[state.maps.length - 1]
    const tool = state.mouseTool
    const c = map.getCenter()
    const b = new Bounds(
      new LngLat(c.getLng() - halfLng, c.getLat() - halfLat),
      new LngLat(c.getLng() + halfLng, c.getLat() + halfLat),
    )
    if (tool) tool._complete(b)
    return b
  }
  state.setMouseTool = (t) => { state.mouseTool = t }
  window.__fakeAMap = state
})()
`
