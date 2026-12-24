<template>
  <div class="map-view">
    <!-- 地图容器 -->
    <div ref="mapEl" class="map-canvas"></div>

    <!-- 地址 / 名称搜索：只检索本地已采集的 POI，不调用高德接口，零配额消耗 -->
    <!-- 「一句话查」与普通搜索共用同一个输入框：左边小开关决定这句话是
         「关键词」还是「自然语言需求」。两者的结果都落在同一个下拉里，
         点一条的行为完全一致（飞到点位 + 弹窗），用户不必学两套交互。 -->
    <div ref="searchEl" class="map-search" :class="{ 'ask-mode': ask.enabled }">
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
          role="combobox"
          :aria-expanded="search.open"
          aria-controls="search-drop"
          :aria-activedescendant="searchActiveDescendant"
          :placeholder="ask.enabled
            ? '说一句话，如：南山区均价5万以下小区'
            : '搜索名称或地址'"
          :aria-label="ask.enabled ? '用一句话描述要找的银行或小区' : '按地址或名称搜索点位'"
          :title="ask.enabled
            ? '按 Enter 解析自然语言查询'
            : '支持名称、地址与拼音首字母检索（按 / 聚焦）'"
          @keydown="onSearchInputKeydown"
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

      <!-- 一句话查解析引擎显式切换（DeepSeek 智能 / 仅本地规则零外发） -->
      <div v-if="ask.enabled" class="ask-engine-bar" role="group" aria-label="解析引擎切换">
        <button
          type="button"
          class="ask-engine-pill"
          :class="{ on: ask.engine === 'auto' }"
          :aria-pressed="ask.engine === 'auto'"
          title="优先调用 DeepSeek 大模型理解语义，异常时自动降级为本地规则"
          @click="ask.engine !== 'auto' && toggleAskEngine()"
        >
          DeepSeek 智能
        </button>
        <button
          type="button"
          class="ask-engine-pill local"
          :class="{ on: ask.engine === 'rules' }"
          :aria-pressed="ask.engine === 'rules'"
          title="强制仅用本地规则引擎解析，绝不向外部大模型发送任何查询内容"
          @click="ask.engine !== 'rules' && toggleAskEngine()"
        >
          仅本地规则·零外发
        </button>
      </div>

      <!-- 快捷示例胶囊 + 本地搜索历史 -->
      <Transition name="drop-fade">
        <div
          v-if="quickOpen && !search.keyword.trim() && !search.results.length && !search.error"
          class="search-quick"
          role="region"
          aria-label="快捷示例与搜索历史"
        >
          <div class="sq-section">
            <span class="sq-label">示例</span>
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
              <span class="sq-label">历史</span>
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
      </Transition>

      <!-- 搜索结果候选：点一条即飞到该点位并打开弹窗 -->
      <Transition name="drop-fade">
        <ul v-if="search.open && (search.results.length || search.error || askAiAnswerText)" id="search-drop" class="search-drop" role="listbox" aria-label="搜索结果">
          <li v-if="ask.data" class="ask-interp" role="presentation">
            <div class="ask-line">
              <span class="ask-badge" :class="ask.data.source">{{ askStatusText(ask.data) }}</span>
              <span v-if="askSourceLabel" class="ask-badge ext" :class="ask.data.result_source">{{ askSourceLabel }}</span>
              <span class="ask-meta">{{ askHint }}<template v-if="askLatency"> · {{ askLatency }}</template></span>
            </div>
            <div v-if="askChipList.length" class="ask-chips">
              <span v-for="c in askChipList" :key="c" class="ask-chip">{{ c }}</span>
            </div>
            <div v-if="ask.truncated" class="ask-notes">已按前 120 字查询</div>
            <div v-if="askNoteText" class="ask-notes">{{ askNoteText }}</div>
          </li>
          <li v-if="askAiAnswerText" class="ask-ai-box" role="presentation">
            <div class="ask-ai-head">
              <span class="ask-ai-title">AI 参考</span>
            </div>
            <div class="ask-ai-body">{{ askAiAnswerText }}</div>
          </li>
          <li v-if="search.error" class="search-empty">{{ search.error }}</li>
          <li
            v-for="(r, idx) in dropView.items"
            :id="`search-opt-${idx}`"
            :key="r.type + ':' + (r.id ?? r.poi_id ?? idx)"
            class="search-item"
            :class="{ active: idx === searchActiveIdx }"
            role="option"
            :aria-selected="idx === searchActiveIdx"
            tabindex="0"
            @click="pickResult(r)"
            @keyup.enter="pickResult(r)"
          >
            <span class="s-dot" :class="r.type" aria-hidden="true"></span>
            <span class="s-name">
              {{ r.name }}
              <span v-if="r.online" class="s-online-tag">在线</span>
            </span>
            <span class="s-addr">{{ r.address || r.district }}</span>
            <span v-if="r.distance != null" class="s-dist">{{ (r.distance / 1000).toFixed(2) }}km</span>
          </li>
          <li v-if="dropView.hiddenCount" class="search-more" role="presentation">
            {{ searchDropHint(dropView.hiddenCount) }}
          </li>
        </ul>
      </Transition>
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
        title="框选评估：拖动矩形生成片区选址快评"
        @click="toggleBoxSelect"
      >
        <span v-if="boxing" class="tool-pulse" aria-hidden="true"></span>框选评估
      </button>
      <button
        class="layer-btn box"
        :class="{ active: pickingSite }"
        :aria-pressed="pickingSite"
        title="选点测算：点击地图测算 1km 商圈"
        @click="toggleSitePick"
      >
        <span v-if="pickingSite" class="tool-pulse" aria-hidden="true"></span>{{ pickingSite ? '点击地图选点…' : '选点测算' }}
      </button>
    </div>

    <!-- 选点 / 框选 / 空状态提示 -->
    <Transition name="chip-fade">
      <div v-if="pickingSite" class="map-hint" role="status">
        点击地图选择测算点
      </div>
      <div v-else-if="boxing" class="map-hint" role="status">
        拖动框选评估区域
      </div>
      <div v-else-if="mapHint && !pageError && !loading" class="map-hint" role="status">
        {{ mapHint }}
      </div>
    </Transition>

    <!-- 热力图图例（小区均价 ↔ 银行密度） -->
    <Transition name="hm-fade">
      <div v-if="showHeatmap" class="heatmap-legend">
        <div class="hm-tabs" role="group" aria-label="热力图维度切换">
          <button
            type="button"
            class="hm-tab"
            :class="{ on: heatmapMode === 'price' }"
            @click="setHeatmapMode('price')"
          >
            小区均价
          </button>
          <button
            type="button"
            class="hm-tab"
            :class="{ on: heatmapMode === 'bank' }"
            @click="setHeatmapMode('bank')"
          >
            银行密度
          </button>
        </div>
        <div class="legend-bar">
          <div class="legend-gradient"></div>
        </div>
        <div class="legend-labels">
          <span>低</span>
          <span>{{ heatmapMode === 'bank' ? '聚集度' : '万元/㎡' }}</span>
          <span>高</span>
        </div>
      </div>
    </Transition>

    <!-- 全局错误态 -->
    <Transition name="chip-fade">
      <div v-if="pageError" class="map-error" role="alert">
        <span class="err-text">{{ pageError }}</span>
        <button class="mini-btn" title="重新加载" @click="retry">重试</button>
        <button class="close" aria-label="关闭提示" @click="pageError = ''">×</button>
      </div>
    </Transition>

    <!-- 信息弹窗 -->
    <Transition name="popup-pop">
      <div
        v-if="popup.visible"
        ref="popupEl"
        class="info-popup"
        :class="{ 'from-panel': popup.anchor === 'panel' }"
        :style="popup.style"
        @click.stop
      >
        <button class="close" aria-label="关闭弹窗" @click="closePopup">×</button>
        <template v-if="popup.type === 'cluster'">
          <h4>{{ popup.data.title }}</h4>
          <ul class="cluster-list">
            <li v-for="(item, i) in popup.data.items" :key="i">
              <button class="cluster-item" type="button" @click="openPopup(item.type, item.raw)">{{ item.raw.name }}</button>
            </li>
          </ul>
          <p v-if="popup.data.more" class="cluster-more">余 {{ popup.data.more }} 项</p>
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
        <p class="tag" v-if="popup.data.online">在线实时检索（非本地入库）</p>
        <p class="tag" v-if="popup.data.bank_type">{{ popup.data.bank_type }}</p>
        <p v-if="popup.data.address"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-6.5-5.1-6.5-10.3a6.5 6.5 0 1 1 13 0C18.5 15.9 12 21 12 21z"/><circle cx="12" cy="10.5" r="2.3"/></svg>{{ popup.data.address }}</p>
        <p v-if="popup.data.phone">
          <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 15.9v2.6a2 2 0 0 1-2.2 2A18.8 18.8 0 0 1 3.5 5.7a2 2 0 0 1 2-2.2h2.6a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.6a2 2 0 0 1-.5 2.1L9.2 11a15 15 0 0 0 3.8 3.8l1.1-1.1a2 2 0 0 1 2.1-.5c.8.3 1.7.6 2.6.7a2 2 0 0 1 1.7 2z"/></svg>
          <a v-if="telHref(popup.data.phone)" class="pop-tel" :href="telHref(popup.data.phone)">{{ popup.data.phone }}</a>
          <span v-else>{{ popup.data.phone }}</span>
        </p>
        <p v-if="popup.data.service_type"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9.5 12 4l8 5.5M5 10v8M9.5 10v8M14.5 10v8M19 10v8M3.5 20.5h17"/></svg>{{ popup.data.service_type }}</p>
        <p v-if="popup.data.business_hours"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/></svg>{{ popup.data.business_hours }}</p>
        <p v-if="popup.data.district"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4.5 3.5 6.3v13.2L9 17.7l6 1.8 5.5-1.8V4.5L15 6.3l-6-1.8zM9 4.5v13.2M15 6.3v13.2"/></svg>{{ popup.data.city && popup.data.city !== popup.data.district ? `${popup.data.city} · ${popup.data.district}` : popup.data.district }}</p>
        <div class="popup-ops">
          <button v-if="!popup.data.online" class="mini-btn" title="查看该银行周边小区" @click="showNearby('bank', popup.data)">查看周边小区</button>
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
            v-if="!popup.data.online && popup.data.id != null"
            class="mini-btn"
            :title="isFavorite('bank', popup.data.id) ? '取消收藏' : '加入本地收藏夹'"
            @click="onMapFav('bank', popup.data)"
          >
            {{ isFavorite('bank', popup.data.id) ? '★ 已收藏' : '☆ 收藏' }}
          </button>
          <button class="mini-btn" title="复制名称、地址、电话与导航链接" @click="onCopyPopup('bank', popup.data)">复制卡片</button>
          <button v-if="hasAdminToken && !popup.data.online" class="mini-btn" title="直接编辑该网点字段（管理端，逐字段留痕）" @click="openMapEdit('bank', popup.data)">编辑</button>
        </div>
      </template>
      <template v-else-if="popup.type === 'community'">
        <h4>{{ popup.data.name }}</h4>
        <p class="tag" v-if="popup.data.online">在线实时检索（非本地入库）</p>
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
              ? '真实价' : '可信度 ' + Math.round(popup.data.confidence * 100) + '%' }}</span>
          </div>
        </div>
        <!-- 非深圳城市无小区级均价时：展示城市级参考均价 -->
        <div v-else-if="cityPriceRef" class="price-hero city-ref-hero">
          <div class="price-main">
            <span class="cityref-prefix">城市参考 ≈</span>
            <span class="price-num mono">{{ (cityPriceRef.avg_price / 10000).toFixed(2) }}</span>
            <span class="price-unit">万/㎡</span>
          </div>
          <p class="cityref-caption">
            {{ cityPriceRef.source_short }} · {{ cityPriceRef.as_of }}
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
        <FinanceScoreBadge v-if="popup.data?.id && !popup.data.online" :key="'fs-' + popup.data.id" :community-id="popup.data.id" />
        <div class="popup-ops">
          <button v-if="!popup.data.online" class="mini-btn" title="查看该小区周边银行" @click="showNearby('community', popup.data)">查看周边银行</button>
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
            v-if="!popup.data.online && popup.data.id != null"
            class="mini-btn"
            :title="isComparing(popup.data.id) ? '移出对比栏' : '加入小区并排 PK 对比'"
            @click="onMapCompare(popup.data)"
          >
            {{ isComparing(popup.data.id) ? '✓ 已对比' : '＋ 对比' }}
          </button>
          <button
            v-if="!popup.data.online && popup.data.id != null"
            class="mini-btn"
            :title="isFavorite('community', popup.data.id) ? '取消收藏' : '加入本地收藏'"
            @click="onMapFav('community', popup.data)"
          >
            {{ isFavorite('community', popup.data.id) ? '★ 已收藏' : '☆ 收藏' }}
          </button>
          <button class="mini-btn" title="复制名称、均价、地址与导航链接" @click="onCopyPopup('community', popup.data)">复制卡片</button>
          <button v-if="hasAdminToken && !popup.data.online" class="mini-btn" title="直接编辑该小区字段（管理端，逐字段留痕）" @click="openMapEdit('community', popup.data)">编辑</button>
        </div>
      </template>
      <template v-else>
        <h4>{{ popup.data.name }}</h4>
        <p class="tag">在线实时检索<template v-if="popup.data.category"> · {{ popup.data.category }}</template></p>
        <p v-if="popup.data.address"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-6.5-5.1-6.5-10.3a6.5 6.5 0 1 1 13 0C18.5 15.9 12 21 12 21z"/><circle cx="12" cy="10.5" r="2.3"/></svg>{{ popup.data.address }}</p>
        <p v-if="popup.data.phone">
          <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 15.9v2.6a2 2 0 0 1-2.2 2A18.8 18.8 0 0 1 3.5 5.7a2 2 0 0 1 2-2.2h2.6a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.6a2 2 0 0 1-.5 2.1L9.2 11a15 15 0 0 0 3.8 3.8l1.1-1.1a2 2 0 0 1 2.1-.5c.8.3 1.7.6 2.6.7a2 2 0 0 1 1.7 2z"/></svg>
          <a v-if="telHref(popup.data.phone)" class="pop-tel" :href="telHref(popup.data.phone)">{{ popup.data.phone }}</a>
          <span v-else>{{ popup.data.phone }}</span>
        </p>
        <p v-if="popup.data.district || popup.data.city"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4.5 3.5 6.3v13.2L9 17.7l6 1.8 5.5-1.8V4.5L15 6.3l-6-1.8zM9 4.5v13.2M15 6.3v13.2"/></svg>{{ [popup.data.city, popup.data.district].filter(Boolean).join(' · ') }}</p>
        <div class="popup-ops">
          <a
            v-if="amapNavUrl(popup.data)"
            class="mini-btn nav-link"
            :href="amapNavUrl(popup.data)"
            target="_blank"
            rel="noopener noreferrer"
            title="打开高德地图导航到该位置"
          >
            导航
          </a>
          <button class="mini-btn" title="复制名称、地址与导航链接" @click="onCopyPopup('bank', popup.data)">复制卡片</button>
        </div>
      </template>
      </div>
    </Transition>

    <!-- 关联查询结果面板 -->
    <Transition name="panel-slide">
      <div v-if="nearby.visible" ref="nearbyEl" class="nearby-panel" role="region" :aria-label="nearby.title">
        <div class="nearby-head">
          <strong>{{ nearby.title }}</strong>
          <div class="nearby-head-actions">
            <button
              class="nearby-toggle"
              type="button"
              :aria-expanded="!nearby.collapsed"
              aria-controls="nearby-list"
              :title="nearby.collapsed ? '展开列表' : '收起列表'"
              @click="toggleNearbyCollapse"
            >{{ nearby.collapsed ? '展开' : '收起' }}</button>
            <button class="close" aria-label="关闭面板" @click="closeNearby">×</button>
          </div>
        </div>
        <div id="nearby-list" ref="nearbyListEl" v-show="!nearby.collapsed" class="nearby-list" role="list" aria-label="周边结果列表">
          <p v-if="nearby.loading" class="empty loading-inline"><span class="spinner" aria-hidden="true"></span>查询中…</p>
          <div v-else-if="nearby.error" class="nearby-error" role="alert">
            <p>{{ nearby.error }}</p>
            <button class="mini-btn" title="重新查询" @click="retryNearby">重试</button>
          </div>
          <p v-else-if="!nearby.items.length" class="empty">周边暂无数据</p>
          <template v-else>
            <div v-if="nearby.type === 'bank' && nearbyCommSummary.count" class="nearby-profile" role="note">
              <div class="np-title">周边社区（{{ nearbyCommSummary.count }}）</div>
              <div class="np-metrics">
                <span>
                  均价 <b>{{ nearbyCommSummary.avgPrice ? `${formatWan(nearbyCommSummary.avgPrice)} 万/㎡` : '暂无' }}</b>
                </span>
                <span v-if="nearbyCommSummary.avgBuiltYear">
                  均建 <b>{{ nearbyCommSummary.avgBuiltYear }} 年</b>
                </span>
                <span v-if="nearbyCommSummary.nearestM != null">
                  最近 <b>{{ nearbyCommSummary.nearestM }}m</b>
                </span>
              </div>
            </div>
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
                <span v-if="item.distance != null" class="n-dist">{{ (item.distance / 1000).toFixed(2) }}km</span>
              </button>
            </div>
          </template>
        </div>
      </div>
    </Transition>

    <!-- 框选片区选址快评 / 任意选点商圈测算面板（共用单浮层容器，切换永不重叠） -->
    <Transition name="panel-slide">
      <div
        v-if="box.visible || siteAssess.visible"
        class="nearby-panel box-panel"
        role="region"
        :aria-label="box.visible ? '片区选址快评' : '意向选点商圈测算'"
      >
        <template v-if="box.visible">
          <div class="nearby-head">
          <strong>片区选址快评（{{ box.count }} 点位）</strong>
          <div class="nearby-head-actions">
            <button
              v-if="!box.loading && !box.error && box.count"
              type="button"
              class="nearby-toggle primary"
              title="保存到选址方案草稿箱"
              @click="saveBoxPlan"
            >
              ＋ 存为方案
            </button>
            <button
              v-if="!box.loading && !box.error && box.count"
              type="button"
              class="nearby-toggle"
              title="复制调研简报"
              @click="copyBoxBrief"
            >
              复制简报
            </button>
            <button
              v-if="!box.loading && !box.error && box.count"
              type="button"
              class="nearby-toggle"
              title="打印或另存为 PDF"
              @click="printBoxReport"
            >
              打印 PDF
            </button>
            <button
              v-if="!box.loading && !box.error && box.count"
              type="button"
              class="nearby-toggle"
              title="导出点位明细 CSV"
              @click="exportBoxReport"
            >
              CSV
            </button>
            <button class="close" aria-label="关闭面板" @click="closeBox">×</button>
          </div>
        </div>
        <div class="nearby-list" role="list" aria-label="片区选址快评明细">
          <p v-if="box.loading" class="empty loading-inline"><span class="spinner" aria-hidden="true"></span>测算中…</p>
          <template v-else>
            <div v-if="box.error" class="nearby-error" role="alert">
              <p>{{ box.error }}</p>
              <button class="mini-btn" title="重新框选" @click="toggleBoxSelect">重新框选</button>
            </div>
            <p v-if="box.warning" class="box-warning" role="status">{{ box.warning }}</p>
            <p v-if="!box.error && !box.count" class="empty">区域内暂无点位</p>
            <template v-if="!box.error && box.count">
              <div class="site-assess-card" role="region" aria-label="选址供需诊断">
                <div class="sa-diag-row">
                  <span class="sa-badge" :class="boxSummary.diagnosis.tone">{{ boxSummary.diagnosis.label }}</span>
                  <span class="sa-ratio mono" v-if="boxSummary.communityPerBank != null">
                    {{ boxSummary.communityPerBank }} 小区/网点
                  </span>
                </div>
                <div v-if="boxPotential" class="sa-potential" :class="`lvl-${potentialLevel(boxPotential.total)}`" role="status" :title="boxPotential.formula">
                  <div class="sa-pot-head">
                    <span class="sa-pot-label">选址潜力分</span>
                    <span class="sa-pot-num">
                      <strong class="sa-pot-value">{{ boxPotential.total }}</strong>
                      <span class="sa-pot-unit">/100</span>
                    </span>
                  </div>
                  <div class="sa-pot-bar" aria-hidden="true">
                    <i :style="{ width: `${Math.max(4, boxPotential.total)}%` }"></i>
                  </div>
                  <div class="sa-pot-factors">
                    <span class="sa-pot-factor"><em>供给</em><b>{{ boxPotential.factors.supply.score }}</b></span>
                    <span class="sa-pot-factor"><em>消费力</em><b>{{ boxPotential.factors.price.score ?? '重分配' }}</b></span>
                    <span class="sa-pot-factor"><em>竞对</em><b>{{ boxPotential.factors.competition.score }}</b></span>
                  </div>
                </div>
                <div class="sa-kpis">
                  <div class="sa-kpi">
                    <span>竞对银行</span>
                    <strong class="mono">{{ boxSummary.bankCount }}<small>家</small></strong>
                    <em>{{ boxSummary.brandCount }} 品牌</em>
                  </div>
                  <div class="sa-kpi">
                    <span>覆盖小区</span>
                    <strong class="mono">{{ boxSummary.communityCount }}<small>个</small></strong>
                    <em v-if="boxSummary.avgBuiltYear">均 {{ boxSummary.avgBuiltYear }} 年</em>
                    <em v-else>—</em>
                  </div>
                  <div class="sa-kpi" :class="{ 'is-empty': !boxSummary.avgPrice }">
                    <span>参考均价</span>
                    <strong class="mono">{{ boxSummary.avgPrice ? formatWan(boxSummary.avgPrice) : '暂无' }}<small v-if="boxSummary.avgPrice">万</small></strong>
                    <em v-if="boxSummary.pricedCount">{{ boxSummary.pricedCount }} 有价</em>
                    <em v-else>未采集</em>
                  </div>
                </div>
                <div v-if="boxSummary.topBrands.length" class="sa-brands">
                  <span class="sa-brands-list">
                    <span v-for="br in boxSummary.topBrands.slice(0, 3)" :key="br.name" class="sa-brand-chip">
                      {{ br.name }} {{ br.count }}
                    </span>
                    <span v-if="boxSummary.brandCount > 3" class="sa-brand-chip more">+{{ boxSummary.brandCount - 3 }}</span>
                  </span>
                </div>
              </div>
              <div v-if="box.banks.length" class="nearby-group">
                <span class="ng-bar bank" aria-hidden="true"></span>网点<b>{{ box.banks.length }}</b>
              </div>
              <div
                v-for="b in box.banks"
                :key="'b' + b.id"
                class="nearby-item is-link"
                role="listitem"
                tabindex="0"
                :title="`查看 ${b.name} 详情`"
                @click="openPopup('bank', b)"
                @keydown.enter="openPopup('bank', b)"
              >
                <span class="n-name"><span class="s-dot bank" aria-hidden="true"></span>{{ b.name }}</span>
                <button class="link-btn" title="查看详情" @click.stop="openPopup('bank', b)">详情</button>
              </div>
              <div v-if="box.communities.length" class="nearby-group">
                <span class="ng-bar community" aria-hidden="true"></span>小区<b>{{ box.communities.length }}</b>
              </div>
              <div
                v-for="c in box.communities"
                :key="'c' + c.id"
                class="nearby-item is-link"
                role="listitem"
                tabindex="0"
                :title="`查看 ${c.name} 详情`"
                @click="openPopup('community', c)"
                @keydown.enter="openPopup('community', c)"
              >
                <span class="n-name"><span class="s-dot community" aria-hidden="true"></span>{{ c.name }}</span>
                <button class="link-btn" title="查看详情" @click.stop="openPopup('community', c)">详情</button>
              </div>
            </template>
          </template>
        </div>
        </template>

        <!-- 任意选点商圈测算面板 -->
        <template v-else>
          <div class="nearby-head">
          <strong>选点商圈测算（{{ siteAssess.radius >= 1000 ? `${siteAssess.radius / 1000}km` : `${siteAssess.radius}m` }}）</strong>
          <div class="nearby-head-actions">
            <button
              v-if="!siteAssess.loading && !siteAssess.error && siteAssess.count"
              type="button"
              class="nearby-toggle primary"
              title="保存到选址方案草稿箱"
              @click="savePointPlan"
            >
              ＋ 存为方案
            </button>
            <button
              v-if="!siteAssess.loading && !siteAssess.error && siteAssess.count"
              type="button"
              class="nearby-toggle"
              title="复制调研简报"
              @click="copyPointBrief"
            >
              复制简报
            </button>
            <button
              v-if="!siteAssess.loading && !siteAssess.error && siteAssess.count"
              type="button"
              class="nearby-toggle"
              title="打印或另存为 PDF"
              @click="printPointReport"
            >
              打印 PDF
            </button>
            <button
              v-if="!siteAssess.loading && !siteAssess.error && siteAssess.count"
              type="button"
              class="nearby-toggle"
              title="导出点位明细 CSV"
              @click="exportPointReport"
            >
              CSV
            </button>
            <button class="close" aria-label="关闭面板" @click="closeSiteAssess">×</button>
          </div>
        </div>
        <div class="radius-bar" role="group" aria-label="测算半径切换">
          <button
            v-for="r in [500, 1000, 2000]"
            :key="r"
            type="button"
            class="rb-chip"
            :class="{ on: siteAssess.radius === r }"
            @click="setSiteRadius(r)"
          >
            {{ r >= 1000 ? `${r / 1000}km` : `${r}m` }}
          </button>
        </div>
        <div class="nearby-list" role="list" aria-label="选点商圈测算明细">
          <p v-if="siteAssess.loading" class="empty loading-inline"><span class="spinner" aria-hidden="true"></span>测算中…</p>
          <template v-else>
            <div v-if="siteAssess.error" class="nearby-error" role="alert">
              <p>{{ siteAssess.error }}</p>
              <button class="mini-btn" @click="toggleSitePick">重新选点</button>
            </div>
            <p v-if="siteAssess.warning" class="box-warning" role="status">{{ siteAssess.warning }}</p>
            <p v-if="!siteAssess.error && !siteAssess.count" class="empty">当前半径内暂无点位</p>
            <template v-if="!siteAssess.error && siteAssess.count">
              <div class="site-assess-card" role="region" aria-label="选点供需诊断">
                <div class="sa-diag-row">
                  <span class="sa-badge" :class="pointSummary.diagnosis.tone">{{ pointSummary.diagnosis.label }}</span>
                  <span class="sa-ratio mono" v-if="pointSummary.communityPerBank != null">
                    {{ pointSummary.communityPerBank }} 小区/网点
                  </span>
                </div>
                <div v-if="pointPotential" class="sa-potential" :class="`lvl-${potentialLevel(pointPotential.total)}`" role="status" :title="pointPotential.formula">
                  <div class="sa-pot-head">
                    <span class="sa-pot-label">选址潜力分</span>
                    <span class="sa-pot-num">
                      <strong class="sa-pot-value">{{ pointPotential.total }}</strong>
                      <span class="sa-pot-unit">/100</span>
                    </span>
                  </div>
                  <div class="sa-pot-bar" aria-hidden="true">
                    <i :style="{ width: `${Math.max(4, pointPotential.total)}%` }"></i>
                  </div>
                  <div class="sa-pot-factors">
                    <span class="sa-pot-factor"><em>供给</em><b>{{ pointPotential.factors.supply.score }}</b></span>
                    <span class="sa-pot-factor"><em>消费力</em><b>{{ pointPotential.factors.price.score ?? '重分配' }}</b></span>
                    <span class="sa-pot-factor"><em>竞对</em><b>{{ pointPotential.factors.competition.score }}</b></span>
                  </div>
                </div>
                <div class="sa-kpis">
                  <div class="sa-kpi">
                    <span>周边银行</span>
                    <strong class="mono">{{ pointSummary.bankCount }}<small>家</small></strong>
                    <em>{{ pointSummary.brandCount }} 品牌</em>
                  </div>
                  <div class="sa-kpi">
                    <span>周边小区</span>
                    <strong class="mono">{{ pointSummary.communityCount }}<small>个</small></strong>
                    <em v-if="pointSummary.avgBuiltYear">均 {{ pointSummary.avgBuiltYear }} 年</em>
                    <em v-else>—</em>
                  </div>
                  <div class="sa-kpi" :class="{ 'is-empty': !pointSummary.avgPrice }">
                    <span>客群均价</span>
                    <strong class="mono">{{ pointSummary.avgPrice ? formatWan(pointSummary.avgPrice) : '暂无' }}<small v-if="pointSummary.avgPrice">万</small></strong>
                    <em v-if="pointSummary.pricedCount">{{ pointSummary.pricedCount }} 有价</em>
                    <em v-else>未采集</em>
                  </div>
                </div>
                <div v-if="pointSummary.topBrands.length" class="sa-brands">
                  <span class="sa-brands-list">
                    <span v-for="br in pointSummary.topBrands.slice(0, 3)" :key="br.name" class="sa-brand-chip">
                      {{ br.name }} {{ br.count }}
                    </span>
                    <span v-if="pointSummary.brandCount > 3" class="sa-brand-chip more">+{{ pointSummary.brandCount - 3 }}</span>
                  </span>
                </div>
              </div>
              <div v-if="siteAssess.banks.length" class="nearby-group">
                <span class="ng-bar bank" aria-hidden="true"></span>网点<b>{{ siteAssess.banks.length }}</b>
              </div>
            <div
              v-for="b in siteAssess.banks"
              :key="'pb' + b.id"
              class="nearby-item is-link"
              role="listitem"
              tabindex="0"
              :title="`查看 ${b.name} 详情`"
              @click="openPopup('bank', b)"
              @keydown.enter="openPopup('bank', b)"
            >
              <span class="n-name"><span class="s-dot bank" aria-hidden="true"></span>{{ b.name }}</span>
              <span class="n-dist" v-if="b.distance != null">{{ Math.round(b.distance) }}m</span>
              <button class="link-btn" title="查看详情" @click.stop="openPopup('bank', b)">详情</button>
            </div>
            <div v-if="siteAssess.communities.length" class="nearby-group">
              <span class="ng-bar community" aria-hidden="true"></span>小区<b>{{ siteAssess.communities.length }}</b>
            </div>
            <div
              v-for="c in siteAssess.communities"
              :key="'pc' + c.id"
              class="nearby-item is-link"
              role="listitem"
              tabindex="0"
              :title="`查看 ${c.name} 详情`"
              @click="openPopup('community', c)"
              @keydown.enter="openPopup('community', c)"
            >
              <span class="n-name"><span class="s-dot community" aria-hidden="true"></span>{{ c.name }}</span>
              <span class="n-dist" v-if="c.distance != null">{{ Math.round(c.distance) }}m</span>
              <button class="link-btn" title="查看详情" @click.stop="openPopup('community', c)">详情</button>
            </div>
          </template>
        </template>
      </div>
        </template>
      </div>
    </Transition>

    <!-- 加载态：只在地图 JS 初始化时全屏遮罩 -->
    <div v-if="loading" class="loading-mask" role="status" aria-live="polite">
      <span class="spinner" aria-hidden="true"></span>地图加载中…
    </div>

    <!-- 非阻塞更新提示 -->
    <Transition name="chip-fade">
      <div v-if="updating && !box.visible && !siteAssess.visible" class="update-chip" role="status" aria-live="polite">
        <span class="chip-spinner" aria-hidden="true"></span>更新点位…
      </div>
    </Transition>

    <!-- 视野读数：缩放级别 + 已载入点位数 -->
    <div class="map-readout mono" aria-hidden="true">
      <span class="z">Z{{ view.zoom }}</span>
      <span class="cnt"><i class="d bank"></i>{{ counts.bank }} <i class="d comm"></i>{{ counts.community }}</span>
      <span v-if="lodThinned" class="lod-chip">代表点</span>
    </div>

    <!-- 右下角底图风格切换器 -->
    <div ref="basemapEl" class="basemap-dock">
      <Transition name="pop-up">
        <div
          v-if="basemapMenuOpen"
          class="basemap-pop"
          role="group"
          aria-label="底图风格切换"
        >
          <button
            v-for="opt in BASEMAP_OPTIONS"
            :key="opt.key"
            type="button"
            class="bm-opt"
            :class="{ on: basemapStyle === opt.key }"
            :aria-pressed="basemapStyle === opt.key"
            @click="pickBasemapStyle(opt.key)"
          >
            <span class="bm-swatch" :class="'sw-' + opt.key" aria-hidden="true"></span>
            <span class="bm-opt-text">
              <strong>{{ opt.label }}</strong>
            </span>
            <svg v-if="basemapStyle === opt.key" class="bm-check" viewBox="0 0 16 16" aria-hidden="true">
              <path d="M3.5 8.5l3 3 6-6.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
            </svg>
          </button>
        </div>
      </Transition>
      <button
        type="button"
        class="basemap-trigger"
        :class="{ open: basemapMenuOpen }"
        :aria-expanded="basemapMenuOpen"
        aria-haspopup="true"
        aria-label="切换底图风格"
        title="切换地图底图风格（浅色 / 标准 / 卫星）"
        @click.stop="toggleBasemapMenu"
      >
        <svg class="bm-ico" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 3 3 8l9 5 9-5-9-5ZM3 13l9 5 9-5M3 17.5l9 5 9-5" />
        </svg>
        <span class="bm-cur">{{ currentBasemapLabel }}</span>
        <svg class="bm-caret" viewBox="0 0 12 12" aria-hidden="true">
          <path d="M3 7.5 6 4.5l3 3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </button>
    </div>

    <!-- 右侧可拖动缩放滑块：拖动滑块实时缩放，滚轮/双击缩放时滑块反向跟随 -->
    <div class="zoom-slider" role="group" aria-label="缩放控制">
      <button class="zs-btn" title="放大" aria-label="放大" @click="zoomBy(1)">+</button>
      <div
        ref="sliderEl"
        class="zs-track"
        role="slider"
        tabindex="0"
        aria-label="缩放级别"
        aria-valuemin="3"
        aria-valuemax="20"
        :aria-valuenow="view.zoom"
        :aria-valuetext="`${view.zoom} 级`"
        @pointerdown="onSliderDown"
        @keydown="onSliderKeydown"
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
import { computed, ref, nextTick, watch, onMounted, onBeforeUnmount } from 'vue'
import PriceExplain from '../components/PriceExplain.vue'
import FinanceScoreBadge from '../components/FinanceScoreBadge.vue'
import PriceSourceBadge from '../components/PriceSourceBadge.vue'
import PriceOriginBadge from '../components/PriceOriginBadge.vue'
import PoiEditDrawer from '../components/PoiEditDrawer.vue'
import { getAdminToken, fetchDistrictSupplyDemand } from '../api/poi.js'
import { useCity } from '../composables/useCity.js'
import { useFavorites } from '../composables/useFavorites.js'
import { useSearchHistory } from '../composables/useSearchHistory.js'
import { useSitePlans } from '../composables/useSitePlans.js'
import { useToast } from '../composables/useToast.js'
import { amapNavUrl, telHref, formatShareText, copyText } from '../utils/mapActions.js'
import { formatWan } from '../utils/formatUnits.js'
import {
  summarizeBoxSelection,
  summarizeNearbyCommunities,
  scoreSitePotential,
  buildBoxAssessmentCsv,
  formatAssessmentBrief,
  openPrintableReport,
} from '../utils/siteAssessment.js'
import { useMapView } from './map/useMapView.js'

const bag = useMapView()

const {
  ask,
  askAiAnswerText,
  askChipList,
  askHint,
  askLatency,
  askNoteText,
  askSourceLabel,
  askStatusText,
  bandStyle,
  bandTitle,
  basemapStyle,
  setBasemapStyle,
  box,
  boxing,
  clearNearbyEmphasis,
  clearSelectedPoint,
  closeBox,
  closeNearby,
  closePopup,
  closeSiteAssess,
  assessPoint,
  pickingSite,
  setSiteRadius,
  siteAssess,
  toggleSitePick,
  confDots,
  counts,
  doAsk,
  doSearch,
  dropView,
  emphasizeNearbyItem,
  focusSelectedPoint,
  layerTotals,
  layers,
  loadPoints,
  reloadForCity,
  loading,
  lodThinned,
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
  popupEl,
  resetView,
  flyToCity,
  retry,
  retryNearby,
  search,
  searchDropHint,
  searchEl,
  selectNearbyItem,
  showHeatmap,
  heatmapMode,
  setHeatmapMode,
  showNearby,
  sliderEl,
  toggleAsk,
  toggleAskEngine,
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
const BASEMAP_OPTIONS = [
  { key: 'light', label: '浅色' },
  { key: 'normal', label: '标准' },
  { key: 'satellite', label: '卫星' },
]
const basemapMenuOpen = ref(false)
const basemapEl = ref(null)
const currentBasemapLabel = computed(
  () => BASEMAP_OPTIONS.find((o) => o.key === basemapStyle.value)?.label || '浅色',
)
function toggleBasemapMenu() {
  basemapMenuOpen.value = !basemapMenuOpen.value
  if (basemapMenuOpen.value) {
    quickOpen.value = false
    search.open = false
  }
}
function pickBasemapStyle(mode) {
  setBasemapStyle(mode)
  basemapMenuOpen.value = false
}
const { currentCity, currentDistricts, currentCityMeta } = useCity()
const cityPriceRef = computed(() => currentCityMeta.value?.price_ref || null)
// 评分基准来自统计接口的真实全市聚合值；取不到时评分区自动按可用因子重分配权重，不编数据。
const scoreBaseline = ref({ cityCommunityPerBank: null, cityAvgPrice: null })
async function refreshScoreBaseline() {
  try {
    const data = await fetchDistrictSupplyDemand(currentCity.value || undefined)
    const summary = data?.summary || {}
    scoreBaseline.value = {
      cityCommunityPerBank: summary.city_community_per_bank ?? null,
      // 城市参考均价兜底：统计接口无价时退回城市级公开参考价，仍非编造。
      cityAvgPrice: summary.city_avg_price ?? cityPriceRef.value?.avg_price ?? null,
    }
  } catch {
    scoreBaseline.value = { cityCommunityPerBank: null, cityAvgPrice: cityPriceRef.value?.avg_price ?? null }
  }
}
const boxSummary = computed(() => summarizeBoxSelection(box.banks, box.communities))
const pointSummary = computed(() => summarizeBoxSelection(siteAssess.banks, siteAssess.communities))
const boxPotential = computed(() => scoreSitePotential(boxSummary.value, scoreBaseline.value))
const pointPotential = computed(() => scoreSitePotential(pointSummary.value, scoreBaseline.value))
/**
 * 潜力分档位（只影响进度条配色，不改分数本身）：
 * ≥70 供给/客群条件扎实，45–69 需权衡，<45 建议另选。阈值与答辩口径一致。
 */
function potentialLevel(total) {
  if (!Number.isFinite(total)) return 'low'
  if (total >= 70) return 'high'
  if (total >= 45) return 'mid'
  return 'low'
}
const nearbyCommSummary = computed(() =>
  nearby.type === 'bank' ? summarizeNearbyCommunities(nearby.items) : { count: 0 },
)

function downloadCsv(csv, filename) {
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

function exportBoxReport() {
  const csv = buildBoxAssessmentCsv(boxSummary.value, box.banks, box.communities, currentCity.value, { baseline: scoreBaseline.value })
  downloadCsv(csv, `片区选址快评_${currentCity.value || '当前城市'}_${new Date().toISOString().slice(0, 10)}.csv`)
  toastSuccess('已导出片区选址快评 CSV 报告')
}

async function copyBoxBrief() {
  const text = formatAssessmentBrief(boxSummary.value, {
    title: '片区选址快评简报',
    city: currentCity.value,
    baseline: scoreBaseline.value,
  })
  const ok = await copyText(text)
  if (ok) toastSuccess('已复制片区调研简报，可直接粘贴发进工作群')
  else toastError('复制失败，请手动重试')
}

function printBoxReport() {
  const ok = openPrintableReport(boxSummary.value, box.banks, box.communities, {
    title: '片区选址评估单',
    city: currentCity.value,
    baseline: scoreBaseline.value,
  })
  if (!ok) toastWarning('浏览器拦截了打印窗口，请允许弹窗后重试')
}

function exportPointReport() {
  const csv = buildBoxAssessmentCsv(pointSummary.value, siteAssess.banks, siteAssess.communities, currentCity.value, { baseline: scoreBaseline.value })
  downloadCsv(csv, `选点商圈测算_${currentCity.value || '当前城市'}_${siteAssess.radius}m_${new Date().toISOString().slice(0, 10)}.csv`)
  toastSuccess('已导出选点商圈测算 CSV 报告')
}

async function copyPointBrief() {
  const text = formatAssessmentBrief(pointSummary.value, {
    title: '意向选点商圈调研简报',
    city: currentCity.value,
    lng: siteAssess.lng,
    lat: siteAssess.lat,
    radiusM: siteAssess.radius,
    baseline: scoreBaseline.value,
  })
  const ok = await copyText(text)
  if (ok) toastSuccess('已复制选点商圈简报，可直接粘贴发进工作群')
  else toastError('复制失败，请手动重试')
}

function printPointReport() {
  const ok = openPrintableReport(pointSummary.value, siteAssess.banks, siteAssess.communities, {
    title: '意向选点商圈评估单',
    city: currentCity.value,
    lng: siteAssess.lng,
    lat: siteAssess.lat,
    radiusM: siteAssess.radius,
    baseline: scoreBaseline.value,
  })
  if (!ok) toastWarning('浏览器拦截了打印窗口，请允许弹窗后重试')
}

function buildPlanPayload(kind, summary, potential, extra = {}) {
  const f = potential?.factors || {}
  return {
    kind,
    city: currentCity.value || '深圳',
    diagnosisLabel: summary.diagnosis?.label || '—',
    tone: summary.diagnosis?.tone || 'neutral',
    potentialScore: potential?.total ?? null,
    factors: potential
      ? {
          supply: f.supply?.score ?? null,
          price: f.price?.score ?? null,
          competition: f.competition?.score ?? null,
        }
      : null,
    bankCount: summary.bankCount,
    brandCount: summary.brandCount,
    communityCount: summary.communityCount,
    avgPrice: summary.avgPrice,
    ...extra,
  }
}

function saveBoxPlan() {
  const allPts = [...box.banks, ...box.communities].filter((p) => p.lng && p.lat)
  const centerLng = allPts.length ? allPts.reduce((s, p) => s + Number(p.lng), 0) / allPts.length : null
  const centerLat = allPts.length ? allPts.reduce((s, p) => s + Number(p.lat), 0) / allPts.length : null
  const firstDistrict = allPts.find((p) => p.district)?.district || currentCity.value || '框选片区'
  const res = savePlan(buildPlanPayload('box', boxSummary.value, boxPotential.value, {
    label: `${firstDistrict} · 框选 (${box.count}点)`,
    lng: centerLng,
    lat: centerLat,
  }))
  if (res.action === 'full') toastWarning(`最多保存 ${res.max} 个候选方案，请先清理草稿箱`)
  else if (res.action === 'saved') toastSuccess(`已存入选址方案草稿箱（${res.count}/6）`)
}

function savePointPlan() {
  const nearestName = siteAssess.communities[0]?.name || siteAssess.banks[0]?.name || '意向选点'
  const res = savePlan(buildPlanPayload('point', pointSummary.value, pointPotential.value, {
    label: `${nearestName}附近`,
    lng: siteAssess.lng,
    lat: siteAssess.lat,
    radius: siteAssess.radius,
  }))
  if (res.action === 'full') toastWarning(`最多保存 ${res.max} 个候选方案，请先清理草稿箱`)
  else if (res.action === 'saved') toastSuccess(`已存入选址方案草稿箱（${res.count}/6）`)
}

function syncAdminToken() {
  hasAdminToken.value = !!getAdminToken()
}
const { isFavorite, toggleFavorite, isComparing, toggleCompare } = useFavorites()
const { history: searchHistory, addHistory, clearHistory } = useSearchHistory()
const { savePlan } = useSitePlans()
const { success: toastSuccess, info: toastInfo, warning: toastWarning, error: toastError } = useToast()

// F7：搜索下拉方向键漫游状态。-1 = 无高亮（输入框持有焦点）。
const searchActiveIdx = ref(-1)
let searchEnterHandled = false // keydown Enter 已选中候选时，吞掉随后冒上来的 keyup Enter
const searchActiveDescendant = computed(() => (
  search.open && searchActiveIdx.value >= 0 ? `search-opt-${searchActiveIdx.value}` : undefined
))
// G11：只有查出结果的搜索才进历史——结果到达时（而非提交瞬间）记一条，
// 无结果 / 失败的关键词不再污染「最近搜索」。
watch(() => search.results, (items) => {
  searchActiveIdx.value = -1
  const kw = search.keyword.trim()
  if (kw && items?.length) addHistory(kw)
})

function onSearchInputKeydown(e) {
  const items = dropView.value.items || []
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    if (!search.open && !items.length && !search.error) return
    e.preventDefault()
    if (!search.open) search.open = true
    if (!items.length) return
    const dir = e.key === 'ArrowDown' ? 1 : -1
    const next = searchActiveIdx.value < 0
      ? (dir > 0 ? 0 : items.length - 1)
      : (searchActiveIdx.value + dir + items.length) % items.length
    searchActiveIdx.value = next
    nextTick(() => {
      document.getElementById(`search-opt-${next}`)?.scrollIntoView?.({ block: 'nearest' })
    })
  } else if (e.key === 'Enter' && searchActiveIdx.value >= 0 && items[searchActiveIdx.value]) {
    // 有高亮候选时 Enter 直接选中它，而不是重新跑一遍搜索
    e.preventDefault()
    searchEnterHandled = true
    pickResult(items[searchActiveIdx.value])
  } else if (e.key === 'Escape' && (search.open || quickOpen.value)) {
    // 输入框内的 Esc 只收下拉 / 快捷示例（stopPropagation 拦住 document 层，不碰抽屉）
    e.stopPropagation()
    search.open = false
    quickOpen.value = false
    searchActiveIdx.value = -1
  }
}

// G13：缩放滑块本体键盘可达（tabindex="0"），方向键缩放；旁边 +/- 按钮仍可用
function onSliderKeydown(e) {
  if (e.key === 'ArrowUp' || e.key === 'ArrowRight') {
    e.preventDefault()
    zoomBy(1)
  } else if (e.key === 'ArrowDown' || e.key === 'ArrowLeft') {
    e.preventDefault()
    zoomBy(-1)
  }
}

const quickAskExamples = computed(() => {
  const d0 = currentDistricts.value[0] || '南山区'
  const d1 = currentDistricts.value[1] || '福田区'
  return [
    `${d0}均价6万以上小区`,
    '2010年后建成的小区',
    `${d1}招商银行`,
    `${d0}均价5万以下小区`,
  ]
})

function onSearchFocus() {
  basemapMenuOpen.value = false
  search.open = search.results.length > 0 || !!search.error
  quickOpen.value = true
}

function runSearch() {
  quickOpen.value = false
  // F7：keydown Enter 已选中高亮候选时，不再重复提交一次搜索
  if (searchEnterHandled) {
    searchEnterHandled = false
    return
  }
  doSearch()
}

function runQuickAsk(query) {
  quickOpen.value = false
  ask.enabled = true
  search.keyword = query
  // G11：历史由搜索结果到达时统一记（见 watch search.results），提交瞬间不记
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
  if (e.key === 'Escape' && basemapMenuOpen.value) {
    e.stopImmediatePropagation()
    basemapMenuOpen.value = false
    return
  }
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
  if (basemapMenuOpen.value && basemapEl.value && !basemapEl.value.contains(e.target)) {
    basemapMenuOpen.value = false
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
  refreshScoreBaseline()
}

// 从「空白微片区推荐」等洞察卡片一键飞图：移动到网格中心并自动画圈测算。
// 先 flyToCity 再 assessPoint：圆圈画在正确的中心，地图随即停稳在该片区。
function onAssessPoint(e) {
  const d = (e && e.detail) || {}
  const lng = Number(d.lng)
  const lat = Number(d.lat)
  if (!Number.isFinite(lng) || !Number.isFinite(lat)) return
  // 飞图是锦上添花：地图未就绪 / 测试桩不完整时不能阻断测算本身。
  try { flyToCity([lng, lat], 14) } catch { /* 地图暂不可用，仍发起测算 */ }
  const radius = Number.isFinite(Number(d.radius)) && Number(d.radius) > 0 ? Number(d.radius) : 1000
  // 等抽屉收起的 DOM 更新完成后再测算：测算面板与地图同屏，避免被切 tab 的更新覆盖。
  nextTick(() => assessPoint(lng, lat, radius))
}

function onReplaySitePlan(e) {
  const p = (e && e.detail) || {}
  const lng = Number(p.lng)
  const lat = Number(p.lat)
  if (!Number.isFinite(lng) || !Number.isFinite(lat)) return
  try { flyToCity([lng, lat], 14) } catch { /* ignore */ }
  if (p.kind === 'point') {
    nextTick(() => assessPoint(lng, lat, p.radius || 1000))
  }
}

function onHoverPoi(e) {
  const item = e && e.detail
  if (!item) {
    clearSelectedPoint()
    return
  }
  if (item.lng && item.lat) {
    focusSelectedPoint(item, item.type || 'bank')
  }
}

onMounted(() => {
  refreshScoreBaseline()
  window.addEventListener('poi:assess-point', onAssessPoint)
  window.addEventListener('poi:replay-site-plan', onReplaySitePlan)
  window.addEventListener('poi:hover-poi', onHoverPoi)
  window.addEventListener('poi:focus-poi', onFocusPoi)
  window.addEventListener('poi:city-changed', onCityChanged)
  window.addEventListener('poi:token-changed', syncAdminToken)
  window.addEventListener('storage', syncAdminToken)
  document.addEventListener('click', onDocClickCloseQuick)
  document.addEventListener('keydown', onGlobalSlashKey)
})

onBeforeUnmount(() => {
  window.removeEventListener('poi:assess-point', onAssessPoint)
  window.removeEventListener('poi:replay-site-plan', onReplaySitePlan)
  window.removeEventListener('poi:hover-poi', onHoverPoi)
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
  /* 允许按钮组自己换行：框选快评有 4 个动作按钮，面板再宽也可能在窄屏
     （或系统放大字体）下放不下一行，整组 flex-shrink:0 会直接顶出面板被裁。 */
  flex-wrap: wrap;
  justify-content: flex-end;
  flex-shrink: 0;
  /* 与 nearby-head 的 flex-wrap 配套：同行时靠右，换行后仍靠右。 */
  margin-left: auto;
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
/* 四个动作里「存为方案」是主路径（保存后可做多片区雷达对比），
   其余三个是导出类次要动作，视觉上要能一眼分出主次。 */
.nearby-toggle.primary {
  color: var(--brand);
  border-color: rgba(37, 99, 235, 0.4);
  background: var(--brand-50);
  font-weight: 600;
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
.map-search.ask-mode .search-quick {
  top: calc(100% + 40px);
}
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

/* B 端片区选址快评卡 & 网点覆盖客群摘要 */
.site-assess-card {
  margin: 8px 10px 6px;
  padding: 10px 12px;
  border-radius: 10px;
  background: linear-gradient(180deg, rgba(37, 99, 235, 0.05), rgba(248, 250, 252, 0.95));
  border: 1px solid rgba(37, 99, 235, 0.18);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.sa-diag-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.sa-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 700;
}
.sa-badge.opportunity { background: rgba(22, 163, 74, 0.14); color: #15803d; }
.sa-badge.warn { background: rgba(217, 119, 6, 0.14); color: #b45309; }
.sa-badge.ok { background: rgba(37, 99, 235, 0.12); color: var(--brand); }
.sa-badge.neutral { background: var(--surface-muted); color: var(--t2); }
.sa-ratio { font-size: 11.5px; color: var(--t2); font-weight: 600; }
.sa-detail {
  margin: 0;
  font-size: 12px;
  line-height: 1.45;
  color: var(--t2);
  /* 末行只剩一个孤字（「…差异化服／务」）时，balance 会把断点前移、
     让两行长度接近；CJK 下 text-wrap: pretty 不做这件事，所以用 balance。
     不支持的浏览器退化为普通换行，不影响可读性。 */
  text-wrap: balance;
}
/* 潜力分：左侧分数 + 右侧 /100 结构上锁死同行（原来是同层 flex 兄弟，
   窄面板下 flex-wrap 会把 /100 甩到第二行，数字看起来被拦腰截断）。 */
.sa-potential {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 8px 0 2px;
  padding: 8px 10px 9px;
  background: var(--brand-soft, rgba(37, 99, 235, 0.08));
  border: 1px solid var(--border);
  border-radius: 8px;
}
.sa-pot-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}
.sa-pot-label { font-size: 11.5px; color: var(--t2); font-weight: 600; }
.sa-pot-num {
  display: inline-flex;
  align-items: baseline;
  gap: 2px;
  white-space: nowrap;
}
.sa-pot-value {
  font-size: 21px;
  line-height: 1;
  color: var(--brand, #1d4ed8);
  font-weight: 800;
  font-variant-numeric: tabular-nums;
}
.sa-pot-unit { font-size: 11px; color: var(--t2); }
/* 分数条：一眼看出 37/100 处在什么位置，比纯数字更好读 */
.sa-pot-bar {
  height: 4px;
  border-radius: 999px;
  background: rgba(37, 99, 235, 0.14);
  overflow: hidden;
}
.sa-pot-bar i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, #94a3b8, #475569);
  transition: width 0.35s var(--ease-out);
}
.sa-potential.lvl-high .sa-pot-bar i { background: linear-gradient(90deg, #4ade80, #15803d); }
.sa-potential.lvl-mid .sa-pot-bar i { background: linear-gradient(90deg, #fbbf24, #b45309); }
/* 因子拆成三个不可断行的小段：窄到放不下时整段换行，不会出现「消费力 7」「8」。
   间隔符用 ::before 补，而不是拼在文字里——这样「供给 27 · 消费力 80 · 竞对 41」
   与演示脚本、答辩手册里的写法逐字一致（复制简报里也是这个分隔）。 */
.sa-pot-factors {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 6px;
  font-size: 11px;
  color: var(--t2);
}
.sa-pot-factor {
  display: inline-flex;
  align-items: baseline;
  gap: 3px;
  white-space: nowrap;
}
.sa-pot-factor + .sa-pot-factor::before {
  content: '·';
  margin-right: 3px;
  color: var(--t3);
}
.sa-pot-factor em { font-style: normal; color: var(--t3); }
.sa-pot-factor b {
  font-weight: 700;
  color: var(--t1);
  font-variant-numeric: tabular-nums;
}
.sa-kpis {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
}
.sa-kpi {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 6px 8px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  /* 三张卡等高后，副标题统一贴底，避免「7 品牌 / 均 2005 年 / 21 个有价」高低不齐 */
  justify-content: space-between;
}
.sa-kpi span { font-size: 10.5px; color: var(--t3); white-space: nowrap; }
.sa-kpi strong {
  font-size: 14px;
  color: var(--t1);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  line-height: 1.25;
}
/* 单位（家 / 个 / 万）比数值小一号，三个数字才一样重 */
.sa-kpi strong small {
  font-size: 10.5px;
  font-weight: 600;
  color: var(--t2);
  margin-left: 1px;
}
.sa-kpi em {
  font-style: normal;
  font-size: 10.5px;
  color: var(--t3);
  white-space: nowrap;
}
/* 无数据（暂无均价）降级为次要信息，不再比真实数字还抢眼 */
.sa-kpi.is-empty strong { font-size: 12.5px; font-weight: 600; color: var(--t3); }
/* 标签独占一行：与胶囊同行时，「主要竞对：+3 个胶囊」在 360px 面板里必然折行，
   折出来的第二行只剩一个胶囊，看起来像排版错位。 */
.sa-brands {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 11px;
}
.sa-brands-label { color: var(--t3); }
.sa-brands-list {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.sa-brand-chip {
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--surface);
  border: 1px solid var(--border);
  color: var(--t2);
  /* 超长品牌名（如「其他银行」+ 大计数）不允许顶破面板右边缘 */
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* 「等 N 品牌」是结构性提示，不是真实品牌，用虚线弱化避免被当作竞对 */
.sa-brand-chip.more {
  border-style: dashed;
  color: var(--t3);
}
.nearby-profile {
  margin: 8px 10px 4px;
  padding: 8px 10px;
  border-radius: 8px;
  background: rgba(13, 148, 136, 0.06);
  border: 1px solid rgba(13, 148, 136, 0.2);
}
.np-title { font-size: 11.5px; font-weight: 600; color: #0f766e; margin-bottom: 4px; }
.np-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
  color: var(--t2);
}
.np-metrics b { color: var(--t1); font-weight: 600; }
.radius-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border-bottom: 1px solid var(--border);
  background: var(--surface-muted);
}
.rb-label { font-size: 11.5px; color: var(--t3); }
.rb-chip {
  padding: 2px 9px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--t2);
  font-size: 11.5px;
  cursor: pointer;
}
.rb-chip.on {
  background: var(--brand);
  border-color: var(--brand);
  color: #fff;
  font-weight: 600;
}
.lod-chip {
  padding: 1px 7px;
  border-radius: 999px;
  background: rgba(37, 99, 235, 0.1);
  color: var(--brand);
  font-family: var(--font-sans, sans-serif);
  font-size: 11px;
  font-weight: 600;
}
.hm-tabs {
  display: flex;
  gap: 4px;
  margin-bottom: 6px;
}
.hm-tab {
  flex: 1;
  padding: 3px 6px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--t2);
  font-size: 11px;
  cursor: pointer;
}
.hm-tab.on {
  background: var(--brand);
  border-color: var(--brand);
  color: #fff;
  font-weight: 600;
}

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
     top 接在图层按钮条（164 + 44）下方，避免两者叠在一起。
     42vh 是按旧版（无潜力分进度条）的卡高定的，新版诊断卡多了进度条与因子行，
     42vh 只剩 80px 给点位列表；放到 52vh，手机上也能直接看到前几条。 */
  .nearby-panel,
  .box-panel {
    top: 216px;
    left: 8px;
    right: 8px;
    width: auto;
    max-width: none;
    max-height: 52vh;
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
    /* 桌面端图例用 translateX(-50%) 居中，移动端改左下时必须清掉位移 */
    transform: none;
  }
}
</style>
