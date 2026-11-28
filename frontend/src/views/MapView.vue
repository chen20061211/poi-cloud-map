<template>
  <div class="map-view">
    <!-- 地图容器 -->
    <div ref="mapEl" class="map-canvas"></div>

    <!-- 地址 / 名称搜索：只检索本地已采集的 POI，不调用高德接口，零配额消耗 -->
    <!-- 「一句话查」与普通搜索共用同一个输入框：左边小开关决定这句话是
         「关键词」还是「自然语言需求」。两者的结果都落在同一个下拉里，
         点一条的行为完全一致（飞到点位 + 弹窗），用户不必学两套交互。 -->
    <div ref="searchEl" class="map-search">
      <div class="search-box" :class="{ 'ask-on': ask.enabled }">
        <button
          class="ask-toggle"
          :class="{ on: ask.enabled }"
          :aria-pressed="ask.enabled"
          title="一句话查：用中文描述需求（如「南山区均价5万以下、2000年后的小区」），系统解析成筛选条件后直接查"
          @click="toggleAsk"
        >
          <svg class="ask-ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l1.9 5.3L19 10.2l-5.1 1.9L12 17.4l-1.9-5.3L5 10.2l5.1-1.9L12 3zm6.5 11.5l.9 2.4 2.4.9-2.4.9-.9 2.4-.9-2.4-2.4-.9 2.4-.9.9-2.4z" fill="currentColor" /></svg>{{ ask.enabled ? '一句话·开' : '一句话查' }}
        </button>
        <input
          ref="searchInpEl"
          v-model="search.keyword"
          class="search-inp"
          :placeholder="ask.enabled
            ? '说一句话，如：南山区均价5万以下、2000年后的小区'
            : '搜索地址或名称，如：招商银行 / zs（按 / 快捷聚焦）'"
          :aria-label="ask.enabled ? '用一句话描述要找的银行或小区' : '按地址或名称搜索点位'"
          :title="ask.enabled
            ? '按 Enter 解析这句话；解析失败会自动降级，并在结果上方显示系统理解成了什么'
            : '检索本地已采集的银行与小区：支持名称、地址、银行简称与拼音（zs / zhaos），不调用高德接口'"
          @keyup.enter="runSearch"
          @focus="onSearchFocus"
        />
        <button
          v-if="search.keyword"
          type="button"
          class="search-clear"
          aria-label="清空搜索词"
          title="清空搜索词"
          @click="clearSearchInput"
        >
          ×
        </button>
        <button class="search-btn" :disabled="search.loading" :title="ask.enabled ? '解析并查询' : '搜索'" @click="runSearch">
          {{ search.loading ? (ask.enabled ? '解析中…' : '搜索中…') : (ask.enabled ? '解析' : '搜索') }}
        </button>
      </div>
      <button
        class="layer-btn locate"
        :class="{ active: locating }"
        :disabled="locating"
        title="定位到我的当前位置"
        @click="locate"
      >
        <svg v-if="!locating" class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-6.5-5.1-6.5-10.3a6.5 6.5 0 1 1 13 0C18.5 15.9 12 21 12 21z"/><circle cx="12" cy="10.5" r="2.3"/></svg>{{ locating ? '定位中…' : '我的位置' }}
      </button>

      <!-- 快捷示例胶囊 + 本地搜索历史：输入框聚焦且尚无结果时出现，降低「一句话查」上手门槛 -->
      <div
        v-if="quickOpen && !search.keyword.trim() && !search.results.length && !search.error"
        class="search-quick"
        role="region"
        aria-label="快捷示例与搜索历史"
      >
        <div class="sq-section">
          <span class="sq-label">试试一句话查：</span>
          <div class="sq-chips">
            <button
              v-for="q in quickAskExamples"
              :key="q"
              type="button"
              class="sq-chip"
              @mousedown.prevent="runQuickAsk(q)"
            >
              {{ q }}
            </button>
          </div>
        </div>
        <div v-if="searchHistory.length" class="sq-section">
          <div class="sq-row-head">
            <span class="sq-label">最近搜索：</span>
            <button type="button" class="sq-clear" @mousedown.prevent="clearHistory">清空</button>
          </div>
          <div class="sq-chips">
            <button
              v-for="h in searchHistory"
              :key="h"
              type="button"
              class="sq-chip hist"
              @mousedown.prevent="runHistoryQuery(h)"
            >
              {{ h }}
            </button>
          </div>
        </div>
      </div>

      <!-- 搜索结果候选：点一条即飞到该点位并打开弹窗 -->
      <ul v-if="search.open && (search.results.length || search.error)" class="search-drop" role="listbox" aria-label="搜索结果">
        <!-- 一句话查的「理解结果」：先告诉用户系统听懂了什么，再列结果。
             这是可解释性最直接的落点——理解错了当场看得见，而不是查出一堆莫名其妙的数据。 -->
        <li v-if="ask.data" class="ask-interp" role="presentation">
          <div class="ask-line">
            <span class="ask-badge" :class="ask.data.source">{{ askStatusText(ask.data) }}</span>
            <span class="ask-meta">{{ askHint }}<template v-if="askLatency"> · {{ askLatency }}</template></span>
          </div>
          <div v-if="askChipList.length" class="ask-chips">
            <span v-for="c in askChipList" :key="c" class="ask-chip">{{ c }}</span>
          </div>
          <div v-if="askNoteText" class="ask-notes">{{ askNoteText }}</div>
        </li>
        <li v-if="search.error" class="search-empty">{{ search.error }}</li>
        <li
          v-for="r in dropView.items"
          :key="r.type + ':' + r.id"
          class="search-item"
          role="option"
          tabindex="0"
          @click="pickResult(r)"
          @keyup.enter="pickResult(r)"
        >
          <span class="s-dot" :class="r.type" aria-hidden="true"></span>
          <span class="s-name">{{ r.name }}</span>
          <span class="s-addr">{{ r.address || r.district }}</span>
          <span v-if="r.distance != null" class="s-dist">{{ (r.distance / 1000).toFixed(2) }}km</span>
        </li>
        <li v-if="dropView.hiddenCount" class="search-more" role="presentation">
          {{ searchDropHint(dropView.hiddenCount) }}
        </li>
      </ul>
    </div>

    <!-- 图层切换 -->
    <div class="layer-switch" role="group" aria-label="图层切换">
      <button
        class="layer-btn"
        :class="{ on: layers.bank }"
        :aria-pressed="layers.bank"
        title="显示 / 隐藏银行网点"
        @click="toggleLayer('bank')"
      >
        <span class="dot bank"></span> 银行
      </button>
      <button
        class="layer-btn"
        :class="{ on: layers.community }"
        :aria-pressed="layers.community"
        title="显示 / 隐藏小区"
        @click="toggleLayer('community')"
      >
        <span class="dot community"></span> 小区
      </button>
      <button class="layer-btn ghost" title="重置地图视角" aria-label="重置视图" @click="resetView">重置视图</button>
      <button
        class="layer-btn"
        :class="{ on: showHeatmap }"
        :aria-pressed="showHeatmap"
        title="显示 / 隐藏热力图"
        @click="toggleHeatmap"
      >
        <svg class="ico" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 2C8.13 2 5 5.13 5 9c0 5.25 7 13 7 13s7-7.75 7-13c0-3.87-3.13-7-7-7zm0 9.5c-1.38 0-2.5-1.12-2.5-2.5s1.12-2.5 2.5-2.5 2.5 1.12 2.5 2.5-1.12 2.5-2.5 2.5z"/>
        </svg>
        热力图
      </button>
      <button
        class="layer-btn box"
        :class="{ active: boxing }"
        :aria-pressed="boxing"
        title="框选查询：在地图上拖动矩形选择范围内点位"
        @click="toggleBoxSelect"
      >
        框选查询
      </button>
    </div>

    <!-- 热力图图例 -->
    <div v-if="showHeatmap" class="heatmap-legend">
      <div class="legend-title">小区均价热力图</div>
      <div class="legend-bar">
        <div class="legend-gradient"></div>
      </div>
      <div class="legend-labels">
        <span>低</span>
        <span>中</span>
        <span>高</span>
      </div>
      <div class="legend-unit">单位：万元/㎡</div>
    </div>

    <!-- 空状态提示：两个图层全关或区域内暂无数据 -->
    <div v-if="mapHint && !pageError && !loading" class="map-hint" role="status">
      {{ mapHint }}
    </div>

    <!-- 全局错误态：用 Vue 状态渲染，不再使用 innerHTML -->
    <div v-if="pageError" class="map-error" role="alert">
      <span class="err-text">{{ pageError }}</span>
      <button class="mini-btn" title="重新加载" @click="retry">重试</button>
      <button class="close" aria-label="关闭提示" @click="pageError = ''">×</button>
    </div>

    <!-- 信息弹窗（自定义；从图钉点开时跟随 marker，从周边列表点开时贴在面板旁） -->
    <div
      v-if="popup.visible"
      class="info-popup"
      :class="{ 'from-panel': popup.anchor === 'panel' }"
      :style="popup.style"
      @click.stop
    >
      <button class="close" aria-label="关闭弹窗" @click="closePopup">×</button>
      <!-- 聚合簇：先给信息，不再一点就放大地图 -->
      <template v-if="popup.type === 'cluster'">
        <h4>{{ popup.data.title }}</h4>
        <p class="tag">{{ popup.data.subtitle }}</p>
        <ul class="cluster-list">
          <li v-for="(item, i) in popup.data.items" :key="i">
            <button class="cluster-item" type="button" @click="openPopup(item.type, item.raw)">{{ item.raw.name }}</button>
          </li>
        </ul>
        <p v-if="popup.data.more" class="cluster-more">另有 {{ popup.data.more }} 个点位，可翻页继续查看</p>
        <div class="cluster-actions">
          <button class="mini-btn" type="button" :disabled="!popup.data.hasPrev" @click="openClusterPopupPage(popup.data, -1)">上一页</button>
          <button class="mini-btn" type="button" :disabled="!popup.data.hasNext" @click="openClusterPopupPage(popup.data, 1)">下一页</button>
          <button class="mini-btn" type="button" @click="zoomIntoCluster(popup.data)">放大查看该区域</button>
        </div>
      </template>
      <template v-else-if="popup.type === 'bank'">
        <h4>{{ popup.data.name }}</h4>
        <p v-if="popup.anchor === 'panel' && popup.data._nearbyFrom" class="nearby-from">
          <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12h16M4 12l4-4M4 12l4 4M20 12l-4-4M20 12l-4 4"/></svg>距 {{ popup.data._nearbyFrom }}
          <span v-if="popup.data._nearbyDistance != null" class="mono">{{ (popup.data._nearbyDistance / 1000).toFixed(2) }} km</span>
        </p>
        <p class="tag" v-if="popup.data.bank_type">{{ popup.data.bank_type }}</p>
        <p v-if="popup.data.address"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-6.5-5.1-6.5-10.3a6.5 6.5 0 1 1 13 0C18.5 15.9 12 21 12 21z"/><circle cx="12" cy="10.5" r="2.3"/></svg>{{ popup.data.address }}</p>
        <p v-if="popup.data.phone">
          <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 15.9v2.6a2 2 0 0 1-2.2 2A18.8 18.8 0 0 1 3.5 5.7a2 2 0 0 1 2-2.2h2.6a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.6a2 2 0 0 1-.5 2.1L9.2 11a15 15 0 0 0 3.8 3.8l1.1-1.1a2 2 0 0 1 2.1-.5c.8.3 1.7.6 2.6.7a2 2 0 0 1 1.7 2z"/></svg>
          <a v-if="telHref(popup.data.phone)" class="pop-tel" :href="telHref(popup.data.phone)">{{ popup.data.phone }}</a>
          <span v-else>{{ popup.data.phone }}</span>
        </p>
        <p v-if="popup.data.service_type"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9.5 12 4l8 5.5M5 10v8M9.5 10v8M14.5 10v8M19 10v8M3.5 20.5h17"/></svg>{{ popup.data.service_type }}</p>
        <p v-if="popup.data.business_hours"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/></svg>{{ popup.data.business_hours }}</p>
        <p v-if="popup.data.district"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4.5 3.5 6.3v13.2L9 17.7l6 1.8 5.5-1.8V4.5L15 6.3l-6-1.8zM9 4.5v13.2M15 6.3v13.2"/></svg>{{ popup.data.district }}</p>
        <div class="popup-ops">
          <button class="mini-btn" title="查看该银行周边小区" @click="showNearby('bank', popup.data)">查看周边小区</button>
          <a
            v-if="amapNavUrl(popup.data)"
            class="mini-btn nav-link"
            :href="amapNavUrl(popup.data)"
            target="_blank"
            rel="noopener noreferrer"
            title="打开高德地图导航到该网点"
          >
            导航
          </a>
          <button
            class="mini-btn"
            :title="isFavorite('bank', popup.data.id) ? '取消收藏' : '加入本地收藏夹'"
            @click="onMapFav('bank', popup.data)"
          >
            {{ isFavorite('bank', popup.data.id) ? '★ 已收藏' : '☆ 收藏' }}
          </button>
          <button class="mini-btn" title="复制名称、地址、电话与导航链接" @click="onCopyPopup('bank', popup.data)">复制卡片</button>
          <button v-if="hasAdminToken" class="mini-btn" title="直接编辑该网点字段（管理端，逐字段留痕）" @click="openMapEdit('bank', popup.data)">编辑</button>
        </div>
      </template>
      <template v-else-if="popup.type === 'community'">
        <h4>{{ popup.data.name }}</h4>
        <p v-if="popup.anchor === 'panel' && popup.data._nearbyFrom" class="nearby-from">
          <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12h16M4 12l4-4M4 12l4 4M20 12l-4-4M20 12l-4 4"/></svg>距 {{ popup.data._nearbyFrom }}
          <span v-if="popup.data._nearbyDistance != null" class="mono">{{ (popup.data._nearbyDistance / 1000).toFixed(2) }} km</span>
        </p>
        <!-- 价格 hero：大数字均价 + 经验波动带区间条 + 启发式可信度 -->
        <div v-if="popup.data.avg_price" class="price-hero">
          <div class="price-main">
            <span class="price-num mono">{{ (popup.data.avg_price / 10000).toFixed(1) }}</span>
            <span class="price-unit">万/㎡</span>
            <!-- 三层来源署名：估算看公开锚点登记，实采 / 人工核实看原始凭证与来源页。
                 判断用 price_origin；source 仅兜底历史数据（估价已不改写 source）。 -->
            <PriceSourceBadge v-if="popup.data.price_origin === 'estimated' || popup.data.source === 'estimated'" compact />
            <PriceOriginBadge v-else-if="popup.data.price_origin === 'crawled' || popup.data.price_origin === 'user_verified'"
                              :community-id="popup.data.id" :origin="popup.data.price_origin"
                              :as-of="popup.data.price_as_of" compact />
          </div>
          <div v-if="popup.data.price_low && popup.data.price_high" class="price-band" :title="bandTitle">
            <div class="band-track"><div class="band-seg" :style="bandStyle"></div></div>
            <div class="band-label mono">{{ (popup.data.price_low / 10000).toFixed(1) }} ~ {{ (popup.data.price_high / 10000).toFixed(1) }} 万</div>
          </div>
          <div v-if="popup.data.confidence != null" class="conf-row"
               :title="popup.data.price_origin === 'crawled' || popup.data.price_origin === 'user_verified'
                 ? '真实采集 / 人工核实价：非估算模型生成，故不套用启发式可信度评分；来源与凭证见价格旁徽章'
                 : '启发式可信度评分，非统计置信度：基于板块基准匹配、配套完整度与真实标注插值'">
            <span class="conf-dots" aria-hidden="true"><i v-for="n in 5" :key="n" :class="{ on: n <= confDots }"></i></span>
            <span class="conf-text">{{ popup.data.price_origin === 'crawled' || popup.data.price_origin === 'user_verified'
              ? '真实价 · 来源可查' : '参考可信度 ' + Math.round(popup.data.confidence * 100) + '%' }}</span>
          </div>
        </div>
        <!-- 非深圳城市无小区级均价时：诚实展示城市级参考均价并注明口径与出处，不写冷冰冰的空白 -->
        <div v-else-if="cityPriceRef" class="price-hero city-ref-hero">
          <div class="price-main">
            <span class="cityref-prefix">参考城市均价 ≈</span>
            <span class="price-num mono">{{ (cityPriceRef.avg_price / 10000).toFixed(2) }}</span>
            <span class="price-unit">万/㎡</span>
          </div>
          <p class="cityref-caption">
            城市级口径 · 非本小区成交价（{{ cityPriceRef.source_short }} · {{ cityPriceRef.as_of }}）
            <a
              v-if="cityPriceRef.source_url"
              :href="cityPriceRef.source_url"
              target="_blank"
              rel="noopener noreferrer"
            >来源 ↗</a>
          </p>
        </div>
        <!-- 价格构成：把均价拆成基准带 / 特征加成 / 波动带 / 可信度，点开才请求 -->
        <PriceExplain v-if="popup.data.avg_price" :community-id="popup.data.id" />
        <div class="field-group">
          <p v-if="popup.data.built_year"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 20.5V5a1.5 1.5 0 0 1 1.5-1.5h7A1.5 1.5 0 0 1 15 5v15.5M5 20.5h14M15 9h3.5v11.5M8.5 7h3M8.5 10.5h3M8.5 14h3"/></svg>{{ popup.data.built_year }} 年建成</p>
          <p v-if="popup.data.property_fee"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M6.5 3.5h11V21l-1.8-1.4L14 21l-2-1.4L10 21l-1.7-1.4L6.5 21zM9.5 8h5M9.5 12h5"/></svg>物业费 {{ popup.data.property_fee }} 元/㎡·月</p>
        </div>
        <div class="field-group">
          <p v-if="popup.data.facility_types?.length" class="fac-row">
            <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M4.5 9.5 5.8 4h12.4l1.3 5.5M4.5 9.5h15V20h-15zM9.5 20v-6h5v6"/></svg>
            <span class="fac-chips">
              <span v-for="t in popup.data.facility_types.slice(0, 4)" :key="t" class="fac-chip">{{ t }}</span>
              <span v-if="popup.data.facility_types.length > 4" class="fac-chip more">+{{ popup.data.facility_types.length - 4 }}</span>
            </span>
          </p>
          <p v-if="popup.data.district"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4.5 3.5 6.3v13.2L9 17.7l6 1.8 5.5-1.8V4.5L15 6.3l-6-1.8zM9 4.5v13.2M15 6.3v13.2"/></svg>{{ popup.data.district }}</p>
          <p v-if="popup.data.address" class="addr-line"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-6.5-5.1-6.5-10.3a6.5 6.5 0 1 1 13 0C18.5 15.9 12 21 12 21z"/><circle cx="12" cy="10.5" r="2.3"/></svg>{{ popup.data.address }}</p>
        </div>
        <FinanceScoreBadge v-if="popup.data?.id" :key="'fs-' + popup.data.id" :community-id="popup.data.id" />
        <div class="popup-ops">
          <button class="mini-btn" title="查看该小区周边银行" @click="showNearby('community', popup.data)">查看周边银行</button>
          <a
            v-if="amapNavUrl(popup.data)"
            class="mini-btn nav-link"
            :href="amapNavUrl(popup.data)"
            target="_blank"
            rel="noopener noreferrer"
            title="打开高德地图导航到该小区"
          >
            导航
          </a>
          <button
            class="mini-btn"
            :title="isComparing(popup.data.id) ? '移出对比栏' : '加入小区并排 PK 对比'"
            @click="onMapCompare(popup.data)"
          >
            {{ isComparing(popup.data.id) ? '✓ 已对比' : '＋ 对比' }}
          </button>
          <button
            class="mini-btn"
            :title="isFavorite('community', popup.data.id) ? '取消收藏' : '加入本地收藏'"
            @click="onMapFav('community', popup.data)"
          >
            {{ isFavorite('community', popup.data.id) ? '★ 已收藏' : '☆ 收藏' }}
          </button>
          <button class="mini-btn" title="复制名称、均价、地址与导航链接" @click="onCopyPopup('community', popup.data)">复制卡片</button>
          <button v-if="hasAdminToken" class="mini-btn" title="直接编辑该小区字段（管理端，逐字段留痕）" @click="openMapEdit('community', popup.data)">编辑</button>
        </div>
      </template>
    </div>

    <!-- 关联查询结果面板：每条名称都是一个按钮，点开对应点位的信息卡（同时只保留一张） -->
    <div v-if="nearby.visible" ref="nearbyEl" class="nearby-panel" role="region" :aria-label="nearby.title">
      <div class="nearby-head">
        <strong>{{ nearby.title }}</strong>
        <div class="nearby-head-actions">
          <!-- 折叠只收起列表、保留标题：窄屏上给地图让出空间；点击图钉命中时会自动展开 -->
          <button
            class="nearby-toggle"
            type="button"
            :aria-expanded="!nearby.collapsed"
            aria-controls="nearby-list"
            :title="nearby.collapsed ? '展开周边列表' : '收起周边列表，给地图让出空间'"
            @click="toggleNearbyCollapse"
          >{{ nearby.collapsed ? '展开' : '收起' }}</button>
          <button class="close" aria-label="关闭面板" @click="closeNearby">×</button>
        </div>
      </div>
      <div id="nearby-list" ref="nearbyListEl" v-show="!nearby.collapsed" class="nearby-list" role="list" aria-label="周边结果列表">
        <!-- 加载态 -->
        <p v-if="nearby.loading" class="empty">正在查询周边数据…</p>
        <!-- 错误态 -->
        <div v-else-if="nearby.error" class="nearby-error" role="alert">
          <p>{{ nearby.error }}</p>
          <button class="mini-btn" title="重新查询" @click="retryNearby">重试</button>
        </div>
        <!-- 空态 -->
        <p v-else-if="!nearby.items.length" class="empty">附近暂时没有找到相关点位，换个点试试吧</p>
        <!-- 数据列表：点名称看详情；当前展示卡片的那一项高亮；
             悬停 / 键盘聚焦时强调地图上对应的图钉（图钉被聚合时退化为仅列表高亮） -->
        <template v-else>
          <div v-for="item in nearby.items" :key="item.id" class="nearby-row" role="listitem">
            <button
              type="button"
              class="nearby-item is-link"
              :class="{ active: nearby.activeKey === nearbyItemKey(nearbyItemType(), item) }"
              :data-link-key="nearbyItemKey(nearbyItemType(), item)"
              :aria-label="`查看 ${item.name} 的信息`"
              :title="`查看 ${item.name} 的信息`"
              @mouseenter="emphasizeNearbyItem(item)"
              @mouseleave="clearNearbyEmphasis"
              @focus="emphasizeNearbyItem(item)"
              @blur="clearNearbyEmphasis"
              @click.stop="selectNearbyItem(item)"
            >
              <span class="n-name"><span class="s-dot" :class="nearbyItemType()" aria-hidden="true"></span>{{ item.name }}</span>
              <span class="n-dist">{{ (item.distance / 1000).toFixed(2) }}km</span>
            </button>
          </div>
        </template>
      </div>
    </div>

    <!-- 框选结果面板 -->
    <div v-if="box.visible" class="nearby-panel box-panel" role="region" aria-label="框选查询结果">
      <div class="nearby-head">
        <strong>框选结果（{{ box.count }} 个点位）</strong>
        <button class="close" aria-label="关闭面板" @click="closeBox">×</button>
      </div>
      <div class="nearby-list" role="list" aria-label="框选结果列表">
        <p v-if="box.loading" class="empty">正在查询框选范围内的点位…</p>
        <template v-else>
          <div v-if="box.error" class="nearby-error" role="alert">
            <p>{{ box.error }}</p>
            <button class="mini-btn" title="重新框选" @click="toggleBoxSelect">重新框选</button>
          </div>
          <!-- 截断提示独立成 warning，不占用 box.error，已返回的部分结果仍可见 -->
          <p v-if="box.warning" class="box-warning" role="status">{{ box.warning }}</p>
          <p v-if="!box.error && !box.count" class="empty">框选范围内没有点位，换个区域试试</p>
          <template v-if="!box.error && box.count">
            <div v-for="b in box.banks" :key="'b' + b.id" class="nearby-item" role="listitem">
              <span class="n-name"><span class="s-dot bank" aria-hidden="true"></span>{{ b.name }}</span>
              <button class="link-btn" title="查看详情" @click="openPopup('bank', b)">详情</button>
            </div>
            <div v-for="c in box.communities" :key="'c' + c.id" class="nearby-item" role="listitem">
              <span class="n-name"><span class="s-dot community" aria-hidden="true"></span>{{ c.name }}</span>
              <button class="link-btn" title="查看详情" @click="openPopup('community', c)">详情</button>
            </div>
          </template>
        </template>
      </div>
    </div>

    <!-- 加载态：只在地图 JS 初始化时全屏遮罩；点位更新走右上角非阻塞 chip，
         地图与已有点位保持可交互（拖动缩放本就走本地索引渲染，无遮罩无网络请求） -->
    <div v-if="loading" class="loading-mask" role="status" aria-live="polite">加载中…</div>

    <!-- 非阻塞更新提示：补拉图层 / 切回页面协商校验时出现 -->
    <div v-if="updating" class="update-chip" role="status" aria-live="polite">
      <span class="chip-spinner" aria-hidden="true"></span>正在更新点位…
    </div>

    <!-- 视野读数：中心坐标 + 缩放级别 + 已载入点位数 -->
    <div class="map-readout mono" aria-hidden="true">
      <span>{{ view.lng.toFixed(4) }}°E</span>
      <span>{{ view.lat.toFixed(4) }}°N</span>
      <span class="z">Z{{ view.zoom }}</span>
      <span class="cnt"><i class="d bank"></i>{{ counts.bank }} <i class="d comm"></i>{{ counts.community }}</span>
    </div>

    <!-- 右侧可拖动缩放滑块：拖动滑块实时缩放，滚轮/双击缩放时滑块反向跟随 -->
    <div class="zoom-slider" role="group" aria-label="缩放控制">
      <button class="zs-btn" title="放大" aria-label="放大" @click="zoomBy(1)">+</button>
      <div
        ref="sliderEl"
        class="zs-track"
        role="slider"
        aria-label="缩放级别"
        aria-valuemin="3"
        aria-valuemax="20"
        :aria-valuenow="view.zoom"
        :aria-valuetext="`${view.zoom} 级`"
        @pointerdown="onSliderDown"
      >
        <div class="zs-fill" :style="{ height: zoomPct + '%' }"></div>
        <div class="zs-thumb" :style="{ bottom: zoomPct + '%' }"></div>
      </div>
      <button class="zs-btn" title="缩小" aria-label="缩小" @click="zoomBy(-1)">−</button>
    </div>

    <!-- 地图信息卡也能直接编辑：与列表页共用同一个元数据驱动的编辑抽屉 -->
    <PoiEditDrawer
      :open="edit.open"
      mode="edit"
      :target-type="edit.targetType"
      :item="edit.item"
      @close="edit.open = false"
      @saved="onMapPoiSaved"
    />
  </div>
</template>
<script setup>
// 视图只负责「装配」：模板 + 样式 + 把逻辑模块导出的绑定解构出来。
// 具体实现（地图生命周期 / 图层渲染 / 搜索 / 定位 / 信息卡 / 框选 / 热力图）见 ./map/useMapView.js
import { computed, ref, onMounted, onBeforeUnmount } from 'vue'
import PriceExplain from '../components/PriceExplain.vue'
import FinanceScoreBadge from '../components/FinanceScoreBadge.vue'
import PriceSourceBadge from '../components/PriceSourceBadge.vue'
import PriceOriginBadge from '../components/PriceOriginBadge.vue'
import PoiEditDrawer from '../components/PoiEditDrawer.vue'
import { getAdminToken } from '../api/poi.js'
import { useCity } from '../composables/useCity.js'
import { useFavorites } from '../composables/useFavorites.js'
import { useSearchHistory } from '../composables/useSearchHistory.js'
import { useToast } from '../composables/useToast.js'
import { amapNavUrl, telHref, formatShareText, copyText } from '../utils/mapActions.js'
import { useMapView } from './map/useMapView.js'

const bag = useMapView()

const {
  ask,
  askChipList,
  askHint,
  askLatency,
  askNoteText,
  askStatusText,
  bandStyle,
  bandTitle,
  box,
  boxing,
  clearNearbyEmphasis,
  closeBox,
  closeNearby,
  closePopup,
  confDots,
  counts,
  doAsk,
  doSearch,
  dropView,
  emphasizeNearbyItem,
  layerTotals,
  layers,
  loadPoints,
  reloadForCity,
  loading,
  locate,
  locating,
  mapEl,
  mapHint,
  nearby,
  nearbyEl,
  nearbyItemKey,
  nearbyItemType,
  nearbyListEl,
  onSliderDown,
  openClusterPopupPage,
  openPopup,
  pageError,
  pickResult,
  popup,
  resetView,
  flyToCity,
  retry,
  retryNearby,
  search,
  searchDropHint,
  searchEl,
  selectNearbyItem,
  showHeatmap,
  showNearby,
  sliderEl,
  toggleAsk,
  toggleBoxSelect,
  toggleHeatmap,
  toggleLayer,
  toggleNearbyCollapse,
  updating,
  view,
  zoomBy,
  zoomIntoCluster,
  zoomPct,
} = bag

// 地图信息卡的编辑入口 + 收藏/对比 + 快捷示例胶囊与搜索历史
const edit = ref({ open: false, targetType: 'bank', item: {} })
const hasAdminToken = ref(!!getAdminToken())
const quickOpen = ref(false)
const searchInpEl = ref(null)
const { currentDistricts, currentCityMeta } = useCity()
const cityPriceRef = computed(() => currentCityMeta.value?.price_ref || null)
function syncAdminToken() {
  hasAdminToken.value = !!getAdminToken()
}
const { isFavorite, toggleFavorite, isComparing, toggleCompare } = useFavorites()
const { history: searchHistory, addHistory, clearHistory } = useSearchHistory()
const { success: toastSuccess, info: toastInfo, warning: toastWarning, error: toastError } = useToast()

const quickAskExamples = computed(() => {
  const d0 = currentDistricts.value[0] || '南山区'
  const d1 = currentDistricts.value[1] || '福田区'
  return [
    `${d0}均价5万以下小区`,
    '2015年后建成的小区',
    `${d1}招商银行`,
    '物业费3元以下小区',
  ]
})

function onSearchFocus() {
  search.open = search.results.length > 0 || !!search.error
  quickOpen.value = true
}

function runSearch() {
  quickOpen.value = false
  if (search.keyword.trim()) addHistory(search.keyword.trim())
  doSearch()
}

function runQuickAsk(query) {
  quickOpen.value = false
  ask.enabled = true
  search.keyword = query
  addHistory(query)
  doSearch()
}

function runHistoryQuery(query) {
  quickOpen.value = false
  search.keyword = query
  doSearch()
}

function onMapFav(targetType, item) {
  const added = toggleFavorite(targetType, item)
  toastInfo(added ? `已收藏「${item.name}」` : `已取消收藏「${item.name}」`)
}

function onMapCompare(item) {
  const res = toggleCompare(item)
  if (res.action === 'full') toastWarning(`最多同时对比 ${res.max} 个小区`)
  else if (res.action === 'added') toastSuccess(`已加入对比（${res.count}/3）`)
  else if (res.action === 'removed') toastInfo(`已移出对比「${item.name}」`)
}

function clearSearchInput() {
  search.keyword = ''
  search.results = []
  search.error = ''
  search.open = false
  ask.data = null
  quickOpen.value = true
  searchInpEl.value?.focus()
}

async function onCopyPopup(targetType, item) {
  const ok = await copyText(formatShareText(targetType, item))
  if (ok) toastSuccess('已复制位置卡片，可直接粘贴发给家人/同事')
  else toastError('复制失败，请手动选中')
}

function onGlobalSlashKey(e) {
  if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey) return
  const tag = (e.target && e.target.tagName) || ''
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || e.target?.isContentEditable) return
  e.preventDefault()
  searchInpEl.value?.focus()
}

function onDocClickCloseQuick(e) {
  if (quickOpen.value && searchEl.value && !searchEl.value.contains(e.target)) {
    quickOpen.value = false
  }
}

function openMapEdit(targetType, item) {
  edit.value = { open: true, targetType, item }
}

function onMapPoiSaved() {
  edit.value.open = false
  loadPoints()
}

// 列表页点击「在地图上查看」：直接复用搜索命中定位（飞到点位并打开信息卡）
function onFocusPoi(e) {
  const item = e && e.detail
  if (item && item.lng && item.lat) pickResult(item)
}

// 切换全局城市：清旧城点位/缓存、飞到新城中心并重新拉点。
// 原实现只 flyToCity，地图仍显示上一座城市的点位——切城市=空数据观感的根因之一。
function onCityChanged(e) {
  reloadForCity(e && e.detail)
}

onMounted(() => {
  window.addEventListener('poi:focus-poi', onFocusPoi)
  window.addEventListener('poi:city-changed', onCityChanged)
  window.addEventListener('poi:token-changed', syncAdminToken)
  window.addEventListener('storage', syncAdminToken)
  document.addEventListener('click', onDocClickCloseQuick)
  document.addEventListener('keydown', onGlobalSlashKey)
})

onBeforeUnmount(() => {
  window.removeEventListener('poi:focus-poi', onFocusPoi)
  window.removeEventListener('poi:city-changed', onCityChanged)
  window.removeEventListener('poi:token-changed', syncAdminToken)
  window.removeEventListener('storage', syncAdminToken)
  document.removeEventListener('click', onDocClickCloseQuick)
  document.removeEventListener('keydown', onGlobalSlashKey)
})

</script>

<style scoped src="../styles/mapview.css"></style>

<style scoped>
/* 周边面板头部的「收起 / 关闭」按钮组。
   mapview.css 里的 .close 是绝对定位（贴面板右上角），放进 flex 容器后要改回静态流，
   否则会压住新加的「收起」按钮。 */
.nearby-head-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}
.nearby-head-actions .close {
  position: static;
  top: auto;
  right: auto;
}
.nearby-toggle {
  min-height: 28px;
  padding: 0 10px;
  border-radius: var(--radius-xs);
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--t2);
  font-size: 12px;
  white-space: nowrap;
}
.nearby-toggle:hover {
  color: var(--brand);
  border-color: var(--brand);
  background: var(--brand-50);
}
.popup-ops {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.nav-link {
  text-decoration: none;
  display: inline-flex;
  align-items: center;
}
.pop-tel {
  color: var(--brand);
  text-decoration: none;
}
.pop-tel:hover { text-decoration: underline; }
.search-clear {
  flex-shrink: 0;
  width: 26px;
  height: 100%;
  background: transparent;
  color: var(--t3);
  font-size: 16px;
  line-height: 1;
  cursor: pointer;
}
.search-clear:hover { color: var(--t1); }
.search-quick {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  right: 0;
  z-index: 36;
  padding: 10px 12px;
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.98);
  border: 1px solid var(--border);
  box-shadow: 0 10px 26px rgba(15, 23, 42, 0.12);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.sq-section { display: flex; flex-direction: column; gap: 5px; }
.sq-row-head { display: flex; justify-content: space-between; align-items: center; }
.sq-label { font-size: 11.5px; font-weight: 600; color: var(--t3); }
.sq-clear { background: transparent; color: var(--t3); font-size: 11px; padding: 0; }
.sq-clear:hover { color: var(--danger); }
.sq-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.sq-chip {
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 12px;
  color: var(--brand);
  background: rgba(37, 99, 235, 0.07);
  border: 1px solid rgba(37, 99, 235, 0.18);
  cursor: pointer;
  transition: all 0.14s ease;
}
.sq-chip:hover { background: rgba(37, 99, 235, 0.14); }
.sq-chip.hist {
  color: var(--t2);
  background: var(--surface-muted);
  border-color: var(--border);
}
.sq-chip.hist:hover { color: var(--t1); border-color: var(--border-strong); }

/* ============ 移动端（≤720px）============
   只覆盖断点内的取值，桌面端的浮层位置 / 尺寸一律不动。
   顶部顺序：顶栏两行（约 96px）→ 搜索栏 → 图层按钮条 → 周边面板。 */
@media (max-width: 720px) {
  .map-search {
    top: 112px;
    left: 8px;
    right: 8px;
    max-width: none;
    gap: 6px;
  }
  /* 触控输入框至少 44px 高，手指点得准 */
  .search-box {
    height: 44px;
  }
  .search-inp {
    font-size: 14px;
    padding: 0 10px;
  }
  .search-btn {
    padding: 0 14px;
    min-width: 64px;
  }
  .layer-btn.locate {
    height: 44px;
    padding: 0 10px;
  }
  .search-drop {
    max-height: 50vh;
  }
  .search-item {
    min-height: 44px;
    align-items: center;
  }
  /* 图层按钮一行放不下：改为横向滚动，不换行堆高去挤占地图可视区 */
  .layer-switch {
    top: 164px;
    left: 8px;
    right: 8px;
    max-width: none;
    flex-wrap: nowrap;
    overflow-x: auto;
    padding-bottom: 4px;
    scrollbar-width: none;
  }
  .layer-switch::-webkit-scrollbar {
    display: none;
  }
  .layer-btn {
    height: 40px;
    flex: 0 0 auto;
  }
  /* 周边 / 框选结果：左右贴边，高度受限，面板内部滚动。
     top 接在图层按钮条（164 + 44）下方，避免两者叠在一起 */
  .nearby-panel,
  .box-panel {
    top: 216px;
    left: 8px;
    right: 8px;
    width: auto;
    max-width: none;
    max-height: 42vh;
  }
  .nearby-item.is-link,
  .nearby-item {
    min-height: 40px;
    padding: 10px 14px;
  }
  .nearby-head {
    padding: 10px 12px;
  }
  .nearby-toggle,
  .nearby-head-actions .close {
    min-height: 40px;
    min-width: 40px;
  }
  /* 信息卡占满可用宽度，内部滚动，长字段（地址 / 配套）不被裁切 */
  .info-popup {
    padding: 14px 14px 12px;
    max-width: calc(100vw - 24px);
  }
  .info-popup .close {
    min-width: 40px;
    min-height: 40px;
    font-size: 22px;
  }
  .mini-btn {
    min-height: 40px;
    padding: 8px 14px;
  }
  .cluster-item {
    min-height: 40px;
    padding: 10px 2px;
  }
  .map-hint,
  .map-error {
    top: 226px;
  }
  /* 图例挪到左下：右下已被缩放滑块占用，两个浮层叠在一起会互相挡 */
  .heatmap-legend {
    left: 8px;
    right: auto;
    bottom: 88px;
  }
}
</style>
