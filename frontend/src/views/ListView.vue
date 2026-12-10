<template>
  <div class="list-view">
    <!-- 筛选栏 -->
    <div class="filter-bar">
      <div class="tabs" role="tablist" aria-label="数据类型切换" @keydown="onTabsKeydown">
        <button class="tab" :class="{ on: type === 'bank' }" :aria-pressed="type === 'bank'" role="tab" aria-controls="list-panel" @click="switchType('bank')">银行网点</button>
        <button class="tab" :class="{ on: type === 'community' }" :aria-pressed="type === 'community'" role="tab" aria-controls="list-panel" @click="switchType('community')">小区</button>
        <button
          type="button"
          class="tab fav-filter-tab"
          :class="{ on: onlyFavorites }"
          :aria-pressed="onlyFavorites"
          role="tab"
          aria-controls="list-panel"
          title="只查看已收藏的候选网点或小区"
          @click="onlyFavorites = !onlyFavorites"
        >
          ★ 候选收藏<template v-if="favCountForType"> ({{ favCountForType }})</template>
        </button>
      </div>
      <div class="filters">
        <input v-model="keyword" class="inp" placeholder="搜索名称 / 地址" aria-label="按名称或地址搜索" @keyup.enter="applyFilters" />
        <select v-model="district" class="inp sel" aria-label="按区县筛选" @change="applyFilters">
          <option value="">全部区县</option>
          <option v-for="d in DISTRICTS" :key="d" :value="d">{{ d }}</option>
        </select>
        <button class="btn btn-primary" :disabled="loading" title="按条件查询" @click="applyFilters">{{ loading ? '查询中…' : '查询' }}</button>
        <button
          type="button"
          class="btn btn-ghost more-toggle"
          :class="{ on: moreFiltersOpen || activeMoreFilterCount > 0 }"
          :aria-expanded="moreFiltersOpen"
          title="展开或收起银行类型、价格、年代与排序等更多筛选"
          @click="moreFiltersOpen = !moreFiltersOpen"
        >
          {{ moreFiltersOpen ? '收起筛选 ▴' : '更多筛选 ▾' }}<template v-if="activeMoreFilterCount"> ({{ activeMoreFilterCount }})</template>
        </button>
        <a
          class="btn btn-ghost"
          :href="exportHref"
          :title="`导出${district || currentCity}全部${type === 'bank' ? '银行网点' : '小区'} CSV（按当前城市/区县全量导出，非仅当前关键词筛选结果）`"
        >
          导出{{ district ? district : currentCity }}全部 CSV
        </a>
        <!-- G16：导出范围只写在 title 里不够，页面上直接写明是全量导出 -->
        <span class="export-note">按城市/区县全量导出，非仅当前筛选结果</span>
        <button
          v-if="canManage"
          type="button"
          class="btn btn-ghost manage-toggle"
          :class="{ on: manageMode }"
          :aria-pressed="manageMode"
          title="展开或收起管理端操作（人工录入、批量导入、批量停用与直接编辑）"
          @click="manageMode = !manageMode"
        >
          {{ manageMode ? '退出管理操作' : '管理编辑' }}
        </button>
        <template v-if="manageMode">
          <button class="btn btn-ghost" :title="`人工录入一条${type === 'bank' ? '银行网点' : '小区'}（管理端）`" @click="openCreate">＋ 人工录入</button>
          <button class="btn btn-ghost" :title="`按 CSV 模板批量人工录入${type === 'bank' ? '银行网点' : '小区'}`" @click="importOpen = true">批量导入 CSV</button>
        </template>
      </div>
      <div v-if="type === 'bank' && !onlyFavorites" class="bank-quick-bar" role="group" aria-label="外勤防跑空与常用银行快捷筛选">
        <span class="bq-label">常用品牌：</span>
        <button
          v-for="br in QUICK_BANK_BRANDS"
          :key="br.value"
          type="button"
          class="bq-chip"
          :class="{ on: bankType === br.value }"
          @click="pickQuickBrand(br.value)"
        >
          {{ br.label }}
        </button>
        <span class="bq-sep" aria-hidden="true"></span>
        <button
          type="button"
          class="bq-chip guard"
          :class="{ on: onlyHasPhone }"
          :aria-pressed="onlyHasPhone"
          title="仅显示已登记联系电话的网点，方便外勤提前预约对公业务"
          @click="toggleHasPhone"
        >
          {{ onlyHasPhone ? '✓ ' : '' }}仅看有电话
        </button>
        <button
          type="button"
          class="bq-chip guard"
          :class="{ on: onlyHasHours }"
          :aria-pressed="onlyHasHours"
          title="仅显示已登记营业时间的网点，避免午休或周末跑空"
          @click="toggleHasHours"
        >
          {{ onlyHasHours ? '✓ ' : '' }}仅看有营业时间
        </button>
      </div>
      <div v-if="moreFiltersOpen" class="more-filters">
        <input v-if="type === 'bank'" v-model="bankType" class="inp" placeholder="银行类型（如招商银行）" aria-label="银行类型" @keyup.enter="applyFilters" />
        <template v-else>
          <input
            v-model="priceMin"
            class="inp num"
            :disabled="!hasCommunityPrices"
            :placeholder="hasCommunityPrices ? '最低价(元/㎡)' : '当前城无小区价'"
            :title="hasCommunityPrices ? '按小区最低均价筛选（元/㎡）' : '当前城市以城市级参考均价展示，暂无逐小区价格可筛选'"
            aria-label="最低价"
            @keyup.enter="applyFilters"
          />
          <input
            v-model="priceMax"
            class="inp num"
            :disabled="!hasCommunityPrices"
            :placeholder="hasCommunityPrices ? '最高价(元/㎡)' : '当前城无小区价'"
            :title="hasCommunityPrices ? '按小区最高均价筛选（元/㎡）' : '当前城市以城市级参考均价展示，暂无逐小区价格可筛选'"
            aria-label="最高价"
            @keyup.enter="applyFilters"
          />
          <input v-model="yearMin" class="inp num" placeholder="最早建成年" aria-label="最早建成年" @keyup.enter="applyFilters" />
          <input v-model="yearMax" class="inp num" placeholder="最晚建成年" aria-label="最晚建成年" @keyup.enter="applyFilters" />
        </template>
        <select v-model="sourceFilter" class="inp sel" aria-label="按数据来源筛选" @change="applyFilters">
          <option value="">全部来源</option>
          <option value="amap">高德 API</option>
          <option value="baidu">百度地图</option>
          <option value="tianditu">国家天地图</option>
          <option value="osm">OSM 开源</option>
          <option value="web">合规网页爬虫</option>
          <option value="manual">人工录入</option>
        </select>
        <select v-model="sortBy" class="inp sel" aria-label="排序字段" @change="applyFilters">
          <option value="">默认排序</option>
          <option v-for="o in SORT_OPTIONS[type]" :key="o.value" :value="o.value">{{ o.label }}</option>
        </select>
        <button class="btn btn-ghost sort-order" :disabled="!sortBy" :title="order === 'asc' ? '当前升序，点击切换为降序' : '当前降序，点击切换为升序'" @click="toggleOrder">
          {{ order === 'asc' ? '↑ 升序' : '↓ 降序' }}
        </button>
      </div>
      <!-- G8：数字筛选校验失败的行内提示（不发请求） -->
      <p v-if="filterError" class="filter-error" role="alert">{{ filterError }}</p>
    </div>

    <!-- 首次使用一次性引导条（介绍候选收藏与横向对比，点「知道了」后持久化关闭） -->
    <div v-if="showFeatureTip" class="feature-tip" role="note">
      <span>
        <strong>选址调研技巧：</strong>每条记录可点 <b>☆ 收藏</b> 沉淀候选池；小区条目点 <b>＋ 对比</b> 最多并排评估 3 个社区的均价基准、1km 金融饱和度与竞对品牌数。
      </span>
      <button type="button" class="btn btn-ghost tip-ok" @click="dismissFeatureTip">知道了</button>
    </div>

    <!-- 精简引导条：大众看到的是「筛选 / 地图定位 / 纠错」，开启管理编辑后可批量处理 -->
    <div class="list-guide" role="note">
      <span class="guide-tag">{{ manageMode ? '管理模式' : '快捷提示' }}</span>
      <span v-if="!manageMode">可按区县、价格、年代筛选排序；点击卡片「在地图上查看」可直达定位，发现信息有误可直接点「纠错 / 补充」。</span>
      <span v-else>已展开管理操作：支持勾选多条<strong>批量停用</strong>或<strong>导出选中</strong>，以及单条<strong>直接编辑</strong>（逐字段留痕）与 CSV 批量导入。</span>
      <!-- G7：收藏态下说明筛选条件同样生效 -->
      <span v-if="favFilterActive">收藏模式：仅显示本地收藏，已按上方筛选条件过滤。</span>
    </div>

    <!-- 批量操作条：仅管理编辑模式展开，减少普通用户的视觉噪音 -->
    <div v-if="manageMode && !loading && !error && items.length" class="bulk-bar">
      <label class="bulk-check">
        <input
          type="checkbox"
          :checked="allSelected"
          :indeterminate="someSelected"
          :disabled="batching"
          :aria-label="`全选当前页 ${items.length} 条`"
          @change="toggleSelectAll"
        />
        <span>全选当前页（{{ items.length }} 条）</span>
      </label>
      <div v-if="selectedCount" class="bulk-actions">
        <span class="bulk-count" role="status" aria-live="polite">
          {{ batching ? progressText : `已选 ${selectedCount} 条` }}
        </span>
        <button class="btn btn-ghost" :disabled="batching" title="只导出当前勾选的记录（前端生成，含 BOM）" @click="exportSelected">
          导出选中
        </button>
        <button class="btn btn-ghost bulk-stop" :disabled="batching" title="停用勾选的记录（软停用，可在运营页恢复）" @click="confirmBatchDeactivate">
          {{ batching ? '处理中…' : `批量停用 ${selectedCount} 条` }}
        </button>
        <button class="btn btn-ghost" :disabled="batching" title="清空当前勾选" @click="clearSelection">取消选择</button>
      </div>
    </div>

    <!-- 批量结果：失败明细就地保留，不像 toast 那样几秒后消失，方便逐条核对后刷新重试 -->
    <div v-if="batchReport" class="batch-report" :class="{ ok: !batchReport.failed }" role="status">
      <div class="br-head">
        <strong>{{ batchReport.headline }}</strong>
        <button class="link-btn" title="收起本次批量结果" @click="batchReport = null">知道了</button>
      </div>
      <p v-if="batchReport.reasonText" class="br-reason">{{ batchReport.reasonText }}</p>
      <ul v-if="batchReport.failures.length" class="br-list">
        <li v-for="f in batchReport.failures" :key="f.id">
          <span class="br-name">{{ f.name || `id=${f.id}` }}</span>
          <span class="br-why">{{ f.reason }}</span>
        </li>
      </ul>
    </div>

    <!-- 列表 -->
    <div id="list-panel" class="card-list" role="list" :aria-label="type === 'bank' ? '银行网点列表' : '小区列表'">
      <!-- 加载骨架 -->
      <template v-if="loading">
        <div v-for="n in 3" :key="n" class="card skeleton" aria-hidden="true">
          <div class="sk-line w40"></div>
          <div class="sk-line w70"></div>
          <div class="sk-line w50"></div>
        </div>
      </template>
      <!-- 错误态 -->
      <div v-else-if="error" class="state-block" role="alert">
        <p>{{ error }}</p>
        <button class="btn btn-ghost" title="重新加载列表" @click="load">重试</button>
      </div>
      <!-- 空态：不只说「没有」，也给两条能马上走通的路（清条件 / OSM 零额度一键采集） -->
      <div v-else-if="!displayItems.length" class="state-block empty">
        <p class="empty-title">
          {{ onlyFavorites
            ? `还没有收藏任何${type === 'bank' ? '银行网点' : '小区'}`
            : `当前城市「${currentCity}」暂无相关${type === 'bank' ? '银行网点' : '小区'}` }}
        </p>
        <p class="empty-sub">
          {{ onlyFavorites
            ? '在列表或地图弹窗点击「☆ 收藏」即可加入收藏夹（免登录，自动保存在本机）'
            : (manageMode
              ? '试试清空筛选条件，或直接用 OpenStreetMap 开源零额度一键采集该城市数据'
              : '试试清空筛选条件、切换回深圳主库，或直接反馈补充您想查的网点/小区') }}
        </p>
        <div class="empty-actions">
          <button v-if="onlyFavorites" class="btn btn-primary" @click="onlyFavorites = false">查看全部列表</button>
          <template v-else-if="manageMode">
            <button class="btn btn-ghost" title="清除关键字 / 区县 / 价格等所有筛选条件后重新查询" @click="resetFilters">清空筛选条件</button>
            <button class="btn btn-primary" title="切到管理工作台并预选 OpenStreetMap 零额度源" @click="gotoAdminOsm">用 OSM 零额度一键采集</button>
          </template>
          <template v-else>
            <button class="btn btn-ghost" title="清除关键字 / 区县 / 价格等所有筛选条件后重新查询" @click="resetFilters">清空筛选条件</button>
            <button v-if="currentCity !== '深圳'" class="btn btn-ghost" @click="selectCity('深圳')">切回深圳主库</button>
            <button class="btn btn-primary" title="无需权限，直接提交想补充的银行或小区" @click="openPublicFeedback">＋ 反馈补充网点</button>
          </template>
        </div>
      </div>
      <!-- 数据 -->
      <template v-else>
        <!-- 城市级参考均价：本城没有逐小区实采价时给一个有出处的城市口径数值，
             明确写成「城市参考」而不是小区价，避免把城市样本均价误读成某个小区的价格 -->
        <p v-if="type === 'community' && cityPriceRef" class="city-ref-note">
          <b>城市参考均价 {{ formatWan(cityPriceRef.avg_price) }} 万/㎡</b>
          <span>
            （{{ cityPriceRef.source_short }} · {{ cityPriceRef.as_of }}，城市级口径、不代表单个小区；
            点开任一小区可提交真实成交价纠错）
          </span>
        </p>
        <div
          v-for="item in displayItems"
          :key="item.id"
          class="card"
          :class="[type, { on: isSelected(item.id) }]"
          role="listitem"
          @mouseenter="onCardHover(item)"
          @mouseleave="onCardLeave"
        >
          <div class="card-head">
            <!-- 单条勾选：仅管理编辑模式显示，普通用户界面更干净 -->
            <label v-if="manageMode" class="row-check" :title="`选择「${item.name}」`">
              <input
                type="checkbox"
                :checked="isSelected(item.id)"
                :disabled="batching"
                :aria-label="`选择 ${item.name}`"
                @change="toggleRow(item.id)"
              />
            </label>
            <span class="c-name">{{ item.name }}</span>
            <span
              v-if="sourceBadgeLabel(item.source)"
              class="c-src-badge"
              :class="'src-' + (item.source || 'amap')"
              :title="'数据来源：' + sourceBadgeLabel(item.source)"
            >{{ sourceBadgeLabel(item.source) }}</span>
            <span v-if="type === 'bank' && item.bank_type" class="c-tag">{{ item.bank_type }}</span>
            <span v-else-if="type === 'community' && item.avg_price" class="c-price" :title="`均价 ${formatPrice(item.avg_price)}`">
              {{ formatWan(item.avg_price) }}<em>万/㎡</em>
              <!-- 经验波动带：来自板块级公开统计基准，非统计置信区间。
                   列表与地图弹窗 / 统计分档 / 来源解释统一用「万/㎡」，
                   元/㎡ 只出现在导出文件与悬停提示里（数据要能直接求和）。 -->
              <span v-if="item.price_low && item.price_high" class="c-band mono" :title="`区间 ${formatMoney(item.price_low)} ~ ${formatMoney(item.price_high)} 元/㎡`">{{ formatWan(item.price_low) }}~{{ formatWan(item.price_high) }}万</span>
              <!-- 三层来源徽章：估算看公开锚点登记；实采 / 人工核实看原始凭证与来源页。
                   判断用 price_origin（均价来源），source 只作历史数据兜底——
                   估价服务已不再把 source 改写成 estimated，数据行血缘要留给「数据来源」列。 -->
              <PriceSourceBadge v-if="item.price_origin === 'estimated' || item.source === 'estimated'" compact />
              <PriceOriginBadge v-else-if="item.price_origin === 'crawled' || item.price_origin === 'user_verified'"
                                :community-id="item.id" :origin="item.price_origin"
                                :as-of="item.price_as_of" compact />
            </span>
            <span
              v-else-if="type === 'community' && cityPriceRef"
              class="c-price-cityref"
              :title="`${cityPriceRef.source}（${cityPriceRef.as_of}）· ${cityPriceRef.price_kind}。城市级口径，非本小区成交价；点「纠错 / 补充」可提交本小区真实价格。`"
            >
              <span class="cityref-val">参考城市均价 ≈ {{ formatWan(cityPriceRef.avg_price) }}<em>万/㎡</em></span>
              <a
                v-if="cityPriceRef.source_url"
                class="cityref-src"
                :href="cityPriceRef.source_url"
                target="_blank"
                rel="noopener noreferrer"
                @click.stop
              >城市口径·来源 ↗</a>
              <span v-else class="cityref-src">城市口径</span>
            </span>
          </div>
          <p class="c-addr" v-if="item.address">
            <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-6.5-5.1-6.5-10.3a6.5 6.5 0 1 1 13 0C18.5 15.9 12 21 12 21z"/><circle cx="12" cy="10.5" r="2.3"/></svg>
            <span>{{ item.address }}</span>
            <button type="button" class="copy-chip" title="复制地址" @click="copyAddress(item)">复制</button>
          </p>
          <!-- 周边配套：由高德 place/around 按小区坐标 1km 内抓取 -->
          <div v-if="type === 'community' && item.facilities && item.facilities.length" class="c-fac">
            <span v-for="f in item.facilities.slice(0, 5)" :key="f.type + f.name" class="c-tag" :title="`${f.type}：${f.name}${f.distance ? ' · ' + formatDistance(f.distance) : ''}`">
              {{ f.type }} · {{ f.name }}
            </span>
          </div>
          <div class="c-meta">
            <a
              v-if="type === 'bank' && item.phone && telHref(item.phone)"
              class="tel-link"
              :href="telHref(item.phone)"
              title="点击拨打电话"
            >
              <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 15.9v2.6a2 2 0 0 1-2.2 2A18.8 18.8 0 0 1 3.5 5.7a2 2 0 0 1 2-2.2h2.6a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.6a2 2 0 0 1-.5 2.1L9.2 11a15 15 0 0 0 3.8 3.8l1.1-1.1a2 2 0 0 1 2.1-.5c.8.3 1.7.6 2.6.7a2 2 0 0 1 1.7 2z"/></svg>{{ item.phone }}
            </a>
            <span v-else-if="type === 'community' && item.built_year"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 20.5V5a1.5 1.5 0 0 1 1.5-1.5h7A1.5 1.5 0 0 1 15 5v15.5M5 20.5h14M15 9h3.5v11.5M8.5 7h3M8.5 10.5h3M8.5 14h3"/></svg>{{ item.built_year }}年</span>
            <button
              v-if="item.lng && item.lat"
              type="button"
              class="link-btn locate-btn"
              :title="`在地图上定位「${item.name}」并打开详情卡`"
              @click="focusOnMap(item)"
            >
              在地图上查看
            </button>
            <a
              v-if="amapNavUrl(item)"
              class="link-btn"
              :href="amapNavUrl(item)"
              target="_blank"
              rel="noopener noreferrer"
              :title="`打开高德地图导航到「${item.name}」`"
            >
              导航
            </a>
            <button
              type="button"
              class="link-btn"
              title="复制名称、地址与导航链接（方便发给家人或同事）"
              @click="copyCard(item)"
            >
              复制卡片
            </button>
            <button
              type="button"
              class="link-btn fav-btn"
              :class="{ on: isFavorite(type, item.id) }"
              :title="isFavorite(type, item.id) ? '取消收藏' : '加入本地收藏夹（免登录）'"
              @click="onToggleFav(item)"
            >
              {{ isFavorite(type, item.id) ? '★ 已收藏' : '☆ 收藏' }}
            </button>
            <button
              v-if="type === 'community'"
              type="button"
              class="link-btn cmp-btn"
              :class="{ on: isComparing(item.id) }"
              :title="isComparing(item.id) ? '移出小区对比栏' : '加入小区并排 PK 对比（最多 3 个）'"
              @click="onToggleCompare(item)"
            >
              {{ isComparing(item.id) ? '✓ 已选对比' : '＋ 对比' }}
            </button>
            <button v-if="manageMode" class="link-btn" :title="`直接编辑「${item.name}」的字段（管理端，逐字段留痕）`" @click="openEdit(item)">编辑</button>
            <button class="link-btn" :title="`对「${item.name}」提交纠错或补充`" @click="openFeedback(item)">纠错 / 补充</button>
          </div>
          <!-- 金融便利度评分 + 价格构成：小区卡片专属决策双组件，按需展开不阻塞列表加载 -->
          <FinanceScoreBadge v-if="type === 'community'" :community-id="item.id" />
          <PriceExplain v-if="type === 'community' && item.avg_price" :community-id="item.id" />
        </div>
      </template>
    </div>

    <!-- 分页（查看本地收藏夹时隐藏服务端分页） -->
    <div class="pager" v-if="!onlyFavorites && total > pageSize" role="navigation" aria-label="分页">
      <button class="btn btn-ghost" :disabled="page <= 1 || loading" title="上一页" @click="page--; load()">上一页</button>
      <span class="page-info">{{ page }} / {{ Math.ceil(total / pageSize) }}（共 {{ total }} 条）</span>
      <button class="btn btn-ghost" :disabled="page >= Math.ceil(total / pageSize) || loading" title="下一页" @click="page++; load()">下一页</button>
    </div>

    <!-- 人工录入 / 直接编辑抽屉：字段由后端 /poi/edit-fields 元数据驱动 -->
    <PoiEditDrawer
      :open="edit.open"
      :mode="edit.mode"
      :target-type="edit.targetType"
      :item="edit.item"
      @close="edit.open = false"
      @saved="onPoiSaved"
    />

    <!-- CSV 批量人工录入：模板、逐行校验、错误行报告在同一次操作里完成 -->
    <PoiImportDialog
      :open="importOpen"
      :target-type="type"
      @close="importOpen = false"
      @imported="onImported"
    />

    <!-- 反馈弹窗 -->
    <div v-if="feedback.visible" class="feedback-mask" data-overlay @click.self="feedback.visible = false">
      <div ref="feedbackDialogEl" class="feedback-dialog" role="dialog" aria-modal="true" :aria-label="`纠错补充：${feedback.item.name}`" tabindex="-1">
        <h4>纠错 / 补充：{{ feedback.item.name }}</h4>
        <label>字段</label>
        <select v-model="feedback.field" class="inp" aria-label="纠错字段">
          <option value="name">名称</option>
          <option value="address">地址</option>
          <option value="phone">电话</option>
          <option v-if="feedback.targetType === 'bank'" value="business_hours">营业时间</option>
          <option v-if="feedback.targetType === 'community'" value="avg_price">均价</option>
          <option v-if="feedback.targetType === 'community'" value="built_year">建成年代</option>
          <option v-if="feedback.targetType === 'community'" value="property_fee">物业费</option>
        </select>
        <label>新值</label>
        <input v-model="feedback.newValue" class="inp" placeholder="请输入正确的值" aria-label="新值" />
        <label>说明（可选）</label>
        <textarea v-model="feedback.note" class="inp area" rows="2" placeholder="补充说明" aria-label="补充说明"></textarea>
        <div class="dialog-actions">
          <button class="btn btn-ghost" title="取消" @click="feedback.visible = false">取消</button>
          <button class="btn btn-primary" :disabled="submitting" title="提交纠错进入审核" @click="submitFeedback">
            {{ submitting ? '提交中…' : '提交（进入审核）' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import {
  fetchBanks, fetchCommunities, submitCorrection, exportUrl, setPoiActive, getAdminToken,
} from '../api/poi.js'
import { describeError } from '../utils/apiError.js'
import { createRequestGate } from '../utils/requestGate.js'
import { useToast } from '../composables/useToast.js'
import { useCity } from '../composables/useCity.js'
import { useFavorites } from '../composables/useFavorites.js'
import { toCsv, downloadCsv } from '../utils/csvExport.js'
import { validateNumberFilters, filterFavoriteItems } from '../utils/listFilters.js'
import { getFocusable, nextFocusIndex } from '../utils/focusTrap.js'
import {
  chunk, summarizeBatch, batchErrorText, progressLabel, DEFAULT_BATCH_SIZE,
} from '../utils/batchOps.js'
import {
  formatMoney, formatPrice, formatDistance, formatWan,
} from '../utils/formatUnits.js'
import { amapNavUrl, telHref, formatShareText, copyText } from '../utils/mapActions.js'
import PriceExplain from '../components/PriceExplain.vue'
import FinanceScoreBadge from '../components/FinanceScoreBadge.vue'
import PriceSourceBadge from '../components/PriceSourceBadge.vue'
import PriceOriginBadge from '../components/PriceOriginBadge.vue'
import PoiEditDrawer from '../components/PoiEditDrawer.vue'
import PoiImportDialog from '../components/PoiImportDialog.vue'

const props = defineProps({
  initialFilter: { type: Object, default: null },
  authMode: { type: String, default: '' },
})
const emit = defineEmits(['filter-applied'])

// load 的请求门闩：切换筛选 / 翻页 / 切回页面时，只保留最后一次请求的响应
const listGate = createRequestGate()

const type = ref('bank')
// 已设置管理令牌或服务端处于匿名演示模式（auth=demo）时展示管理编辑入口
const hasAdminToken = ref(!!getAdminToken())
const manageMode = ref(hasAdminToken.value)
const canManage = computed(() => hasAdminToken.value || props.authMode === 'demo' || manageMode.value)
const moreFiltersOpen = ref(false)
function syncAdminToken() {
  hasAdminToken.value = !!getAdminToken()
  if (!hasAdminToken.value && props.authMode !== 'demo') manageMode.value = false
}
const items = ref([])
const total = ref(0)
// P2：同筛选翻页时总数不变，不必每页都让后端 COUNT(*) 一次。
// 记录上次「算过总数」的那组筛选；只有第 1 页或筛选变了才传 with_total=true，
// 其余翻页传 false，后端回 total=-1，前端沿用上次的总数。
let lastListFilterKey = ''
const page = ref(1)
const pageSize = 20
const keyword = ref('')
const district = ref('')
const sourceFilter = ref('')
const bankType = ref('')
const priceMin = ref('')
const priceMax = ref('')
const yearMin = ref('')
const yearMax = ref('')
const filterError = ref('') // G8：数字筛选校验失败时的行内提示（不发请求）
const sortBy = ref('')
const order = ref('asc')

const { currentCity, currentCityMeta, currentDistricts: DISTRICTS, selectCity } = useCity()

// 城市级参考均价（仅非深圳等已登记城市有）：明确标「城市口径」，不给单个小区标价。
const cityPriceRef = computed(() => currentCityMeta.value?.price_ref || null)
// G9：不要再按「当前页 20 条」抽样决定价格输入是否禁用——第一页恰好无价
// 时输入会被禁用，即使后页有价；翻页/改排序还会改变禁用状态。
// 没有廉价的「全城有价」数据源时，价格输入一律可用：无价城市填了条件
// 也只是查出空结果，不会误导；title/placeholder 已说明城市参考口径。
const hasCommunityPrices = computed(() => true)
const activeMoreFilterCount = computed(() => {
  const vals = type.value === 'bank'
    ? [bankType.value, sourceFilter.value, sortBy.value]
    : [priceMin.value, priceMax.value, yearMin.value, yearMax.value, sourceFilter.value, sortBy.value]
  return vals.filter((v) => String(v || '').trim() !== '').length
})

// 首次使用一次性引导（localStorage 记住关闭状态，不打扰老用户）
const FEATURE_TIP_KEY = 'poiYuntuFeatureTipSeen:v1'
const showFeatureTip = ref(
  typeof localStorage === 'undefined' ? false : localStorage.getItem(FEATURE_TIP_KEY) !== '1',
)
function dismissFeatureTip() {
  showFeatureTip.value = false
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(FEATURE_TIP_KEY, '1')
  } catch { /* ignore */ }
}

function openPublicFeedback() {
  window.dispatchEvent(new CustomEvent('poi:open-feedback'))
}

const SOURCE_BADGE_MAP = {
  amap: '高德',
  baidu: '百度',
  tianditu: '天地图',
  osm: 'OSM',
  web: '网页爬虫',
  manual: '人工录入',
  user_verified: '人工核实',
  seed: '离线种子',
}

function sourceBadgeLabel(src) {
  return SOURCE_BADGE_MAP[src] || ''
}
const {
  favorites, isFavorite, toggleFavorite, isComparing, toggleCompare,
} = useFavorites()
const onlyFavorites = ref(false)
const onlyHasPhone = ref(false)
const onlyHasHours = ref(false)
const QUICK_BANK_BRANDS = [
  { label: '全部', value: '' },
  { label: '招商', value: '招商银行' },
  { label: '工商', value: '工商银行' },
  { label: '建设', value: '建设银行' },
  { label: '中国', value: '中国银行' },
  { label: '农业', value: '农业银行' },
  { label: '平安', value: '平安银行' },
  { label: '交通', value: '交通银行' },
]

function pickQuickBrand(val) {
  bankType.value = val
  applyFilters()
}

function toggleHasPhone() {
  onlyHasPhone.value = !onlyHasPhone.value
  applyFilters()
}

function toggleHasHours() {
  onlyHasHours.value = !onlyHasHours.value
  applyFilters()
}
const favCountForType = computed(() => favorites.value.filter((f) => f.type === type.value).length)
// 修复跨页收藏 Bug：开启「我的收藏」时直接渲染本地持久化的全量收藏快照，
// 即使收藏的点位在第 5 页或其他城市也能立刻看到、定位、对比或导航。
// G7：收藏模式同样按筛选条件过滤（关键词 / 区县 / 价格 / 年份 / 银行类型），
// 以前筛选栏在收藏态下可输入但完全不生效，且无任何说明。
const displayItems = computed(() => (
  onlyFavorites.value
    ? filterFavoriteItems(
      favorites.value.filter((f) => f.type === type.value),
      {
        type: type.value, keyword: keyword.value, district: district.value,
        bankType: bankType.value, priceMin: priceMin.value, priceMax: priceMax.value,
        yearMin: yearMin.value, yearMax: yearMax.value,
      },
    )
    : items.value
))
// 收藏态下是否有筛选条件在生效（用于提示条）
const favFilterActive = computed(() => onlyFavorites.value && Boolean(
  keyword.value.trim() || district.value || bankType.value
  || priceMin.value.trim() || priceMax.value.trim()
  || yearMin.value.trim() || yearMax.value.trim(),
))

async function copyAddress(item) {
  const ok = await copyText(`${item.name || ''} ${item.address || ''}`.trim())
  showToast(ok ? 'success' : 'error', ok ? '已复制地址' : '复制失败，请手动选中')
}

async function copyCard(item) {
  const ok = await copyText(formatShareText(type.value, item))
  showToast(ok ? 'success' : 'error', ok ? '已复制位置卡片，可直接粘贴发给微信/同事' : '复制失败')
}

function onToggleFav(item) {
  const added = toggleFavorite(type.value, item)
  showToast('info', added ? `已收藏「${item.name}」` : `已取消收藏「${item.name}」`)
}

function onToggleCompare(item) {
  const res = toggleCompare(item)
  if (res.action === 'full') {
    showToast('warning', `最多同时对比 ${res.max} 个小区，请先移除一个`)
  } else if (res.action === 'added') {
    showToast('success', `已加入对比（${res.count}/3），点左下角「横向评估」查看并排 PK`)
  } else if (res.action === 'removed') {
    showToast('info', `已移出对比「${item.name}」`)
  }
}

function gotoAdminOsm() {
  window.dispatchEvent(new CustomEvent('poi:goto-admin', { detail: { group: 'crawl', source: 'osm' } }))
}

// 导出与当前城市/区县筛选保持一致；CSV 内含房价来源字段，便于线下核对
const exportHref = computed(() => exportUrl(
  type.value === 'bank' ? 'banks' : 'communities',
  { city: currentCity.value || undefined, district: district.value || undefined },
))

// 排序选项：取值必须在后端 sort_by 白名单内，否则会被回退为主键排序
const SORT_OPTIONS = {
  bank: [
    { value: 'name', label: '按名称' },
    { value: 'district', label: '按区县' },
    { value: 'bank_type', label: '按银行类型' },
    { value: 'updated_at', label: '按更新时间' },
  ],
  community: [
    { value: 'avg_price', label: '按均价' },
    { value: 'built_year', label: '按建成年' },
    { value: 'property_fee', label: '按物业费' },
    { value: 'name', label: '按名称' },
    { value: 'district', label: '按区县' },
  ],
}

const loading = ref(false)
const error = ref('')
const submitting = ref(false)

// 全站统一提示：列表页不再自己维护 toast 状态与 4 秒定时器，
// 样式、停留时长、同文案去重与无障碍播报交给 useToast 统一处理。
const { success: toastSuccess, error: toastError, warning: toastWarning, info: toastInfo } = useToast()

// 保留原来的 (type, text) 调用签名，页面里已有的几十处提示不用逐条改写
function showToast(type, text) {
  if (type === 'success') toastSuccess(text)
  else if (type === 'error') toastError(text)
  else if (type === 'warning') toastWarning(text)
  else toastInfo(text)
}

const feedback = ref({ visible: false, item: {}, targetType: '', field: 'name', newValue: '', note: '' })

// G6：台账内联纠错弹窗的焦点管理（复用 PoiEditDrawer 同款 focusTrap）。
// 弹窗是 role="dialog" aria-modal="true"，却没有初始焦点、没有焦点陷阱，
// Esc 还会被 App 层当成「关抽屉」。
const feedbackDialogEl = ref(null)
let feedbackLastFocusedEl = null

async function focusIntoFeedback() {
  await nextTick()
  const list = getFocusable(feedbackDialogEl.value)
  // 优先聚焦「新值」输入框（主操作字段），读屏先播报标题再进表单
  const input = feedbackDialogEl.value?.querySelector('input[aria-label="新值"]')
  const target = input || list[0] || feedbackDialogEl.value
  try { target?.focus() } catch { /* ignore */ }
}

function onFeedbackKeyDown(e) {
  if (!feedback.value.visible) return
  if (e.key === 'Escape') {
    // 捕获阶段 + stopPropagation：只关本弹窗，不让 App 的 Esc 关掉整个抽屉
    e.stopPropagation()
    feedback.value.visible = false
    return
  }
  if (e.key !== 'Tab') return
  const list = getFocusable(feedbackDialogEl.value)
  if (!list.length) {
    e.preventDefault()
    feedbackDialogEl.value?.focus()
    return
  }
  const next = nextFocusIndex(list.indexOf(document.activeElement), list.length, e.shiftKey)
  if (next < 0) return
  e.preventDefault()
  list[next].focus()
}

watch(() => feedback.value.visible, (visible) => {
  if (visible) {
    feedbackLastFocusedEl = document.activeElement
    document.addEventListener('keydown', onFeedbackKeyDown, true)
    focusIntoFeedback()
  } else {
    document.removeEventListener('keydown', onFeedbackKeyDown, true)
    try { feedbackLastFocusedEl?.focus?.() } catch { /* ignore */ }
    feedbackLastFocusedEl = null
  }
})

// 人工录入 / 直接编辑抽屉。targetType 在打开时快照，抽屉开着时切换列表
// 的「银行 / 小区」标签也不会把一次编辑写到另一张表。
const edit = ref({ open: false, mode: 'edit', targetType: 'bank', item: {} })
const importOpen = ref(false)

function openEdit(item) {
  edit.value = { open: true, mode: 'edit', targetType: type.value, item }
}

function openCreate() {
  edit.value = { open: true, mode: 'create', targetType: type.value, item: {} }
}

function onPoiSaved({ mode, result }) {
  edit.value.open = false
  const changed = (result && result.changed) || []
  if (mode === 'create') {
    // 新建记录会被当前筛选条件挡住时，回到第 1 页最容易被看到
    page.value = 1
    showToast('success', `人工录入成功，已写入 ${changed.length} 个字段并留痕`)
  } else if (mode === 'deactivate') {
    showToast('success', '已停用该记录；数据未删除，可在「数据运营 → 已停用记录」恢复')
  } else if (!changed.length) {
    showToast('success', '没有字段发生变化，未产生编辑留痕')
  } else {
    showToast('success', `已保存 ${changed.length} 个字段：${changed.join('、')}`)
  }
  load()
}

function onImported(res) {
  page.value = 1
  const failed = res?.failed || 0
  showToast(
    failed ? 'error' : 'success',
    `批次 ${res?.batch_id || ''}：成功 ${res?.created || 0} 条，失败 ${failed} 条`
      + (failed ? '（错误行号见弹窗，可改完只重传错误行）' : ''),
  )
  load()
}

// 切回页面时重新拉一次列表：管理端审核通过的纠错直接改主表，
// 不刷新的话用户回来看到的还是旧数据（业务闭环的最后一段）
function refreshOnFocus() {
  if (document.visibilityState === 'visible') load()
}

function applyInitialFilter(f) {
  if (!f) return
  if (f.type === 'bank' || f.type === 'community') type.value = f.type
  if (typeof f.district === 'string') district.value = f.district
  if (typeof f.keyword === 'string') keyword.value = f.keyword
  if (typeof f.priceMin === 'string') priceMin.value = f.priceMin
  if (typeof f.priceMax === 'string') priceMax.value = f.priceMax
  if (f.priceMin || f.priceMax) moreFiltersOpen.value = true
  onlyFavorites.value = false
  page.value = 1
  emit('filter-applied')
}

function focusOnMap(item) {
  window.dispatchEvent(new CustomEvent('poi:focus-poi', {
    detail: { ...item, type: type.value },
  }))
}

let hoverTimer = null
function onCardHover(item) {
  if (!item?.lng || !item?.lat) return
  if (typeof window !== 'undefined' && window.innerWidth <= 720) return
  clearTimeout(hoverTimer)
  hoverTimer = setTimeout(() => {
    window.dispatchEvent(new CustomEvent('poi:hover-poi', {
      detail: { ...item, type: type.value },
    }))
  }, 80)
}

function onCardLeave() {
  clearTimeout(hoverTimer)
  window.dispatchEvent(new CustomEvent('poi:hover-poi', { detail: null }))
}

watch(
  () => props.initialFilter,
  (f) => {
    if (!f) return
    applyInitialFilter(f)
    load()
  },
)

watch(currentCity, () => {
  district.value = ''
  page.value = 1
  load()
})

onMounted(() => {
  if (props.initialFilter) applyInitialFilter(props.initialFilter)
  load()
  document.addEventListener('visibilitychange', refreshOnFocus)
  window.addEventListener('poi:token-changed', syncAdminToken)
  window.addEventListener('storage', syncAdminToken)
})

onBeforeUnmount(() => {
  clearTimeout(hoverTimer)
  document.removeEventListener('keydown', onFeedbackKeyDown, true)
  window.dispatchEvent(new CustomEvent('poi:hover-poi', { detail: null }))
  document.removeEventListener('visibilitychange', refreshOnFocus)
  window.removeEventListener('poi:token-changed', syncAdminToken)
  window.removeEventListener('storage', syncAdminToken)
  // 卸载后让在途的 load 响应失效，避免回写已销毁组件的状态
  listGate.invalidate()
})

// G14：数据类型 tab 方向键漫游（只移焦点，不自动切换——收藏是开关态，
// 方向键误触会把列表切走；Enter/Space 仍由按钮原生行为激活）
function onTabsKeydown(e) {
  if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return
  const tabs = Array.from(e.currentTarget.querySelectorAll('.tab'))
  const idx = tabs.indexOf(document.activeElement)
  if (idx < 0) return
  e.preventDefault()
  const dir = e.key === 'ArrowRight' ? 1 : -1
  tabs[(idx + dir + tabs.length) % tabs.length]?.focus()
}

function switchType(t) {
  type.value = t
  page.value = 1
  keyword.value = ''
  district.value = ''
  sourceFilter.value = ''
  bankType.value = ''
  onlyHasPhone.value = false
  onlyHasHours.value = false
  priceMin.value = ''
  priceMax.value = ''
  yearMin.value = ''
  yearMax.value = ''
  sortBy.value = ''
  order.value = 'asc'
  filterError.value = ''
  // 切换数据类别后上一批的失败明细不再适用，一并收起
  batchReport.value = null
  load()
}

// 排序方向切换：字段不变，只翻转 asc/desc
function toggleOrder() {
  if (!sortBy.value) return
  order.value = order.value === 'asc' ? 'desc' : 'asc'
  applyFilters()
}

// 条件变化（文本回车 / 查询按钮 / select 变更）统一回到第 1 页再查询；
// 分页按钮不调用它，只改 page，不重置页码。
// G8：先校验数字区间（非法文本 / min > max），失败时行内提示、不发请求。
function applyFilters() {
  filterError.value = validateNumberFilters({
    priceMin: priceMin.value, priceMax: priceMax.value,
    yearMin: yearMin.value, yearMax: yearMax.value,
  })
  if (filterError.value) return
  page.value = 1
  load()
}

const typeLabel = computed(() => (type.value === 'bank' ? '银行网点' : '小区'))

// ============ 勾选与批量操作 ============
// 选择态用 id 数组：一页最多 20 条，数组比 Set 更好写模板判断，
// 且每次 load 都会整体清空，不存在「跨页残留了已看不见的行」的风险。
const selectedIds = ref([])
const selectedSet = computed(() => new Set(selectedIds.value))
const selectedCount = computed(() => selectedIds.value.length)
const selectedItems = computed(() => items.value.filter((it) => selectedSet.value.has(it.id)))
const allSelected = computed(() => items.value.length > 0 && selectedCount.value === items.value.length)
// 半选态：有勾选但不是全选，表头复选框显示「—」而不是「✓」
const someSelected = computed(() => selectedCount.value > 0 && !allSelected.value)

const batching = ref(false)
const batchDone = ref(0)
const batchTotal = ref(0)
const batchReport = ref(null)
const progressText = computed(() => progressLabel(batchDone.value, batchTotal.value))

// 写进审计的停用原因：统一口径，运营页按原因检索时能一次找全这批
const BATCH_REASON = '批量停用（列表页）'

function isSelected(id) {
  return selectedSet.value.has(id)
}

function toggleRow(id) {
  if (batching.value) return
  selectedIds.value = isSelected(id)
    ? selectedIds.value.filter((x) => x !== id)
    : [...selectedIds.value, id]
}

function toggleSelectAll() {
  if (batching.value) return
  // 半选 / 未选 → 全选当前页；已全选 → 全部取消
  selectedIds.value = allSelected.value ? [] : items.value.map((it) => it.id)
}

function clearSelection() {
  selectedIds.value = []
}

function resetFilters() {
  onlyFavorites.value = false
  keyword.value = ''
  district.value = ''
  sourceFilter.value = ''
  bankType.value = ''
  onlyHasPhone.value = false
  onlyHasHours.value = false
  priceMin.value = ''
  priceMax.value = ''
  yearMin.value = ''
  yearMax.value = ''
  sortBy.value = ''
  order.value = 'asc'
  filterError.value = ''
  page.value = 1
  load()
}

// 不引入路由：管理工作台由 App 统一切换视图，浮层与列表页只负责「请求跳转」
function gotoAdmin() {
  window.dispatchEvent(new CustomEvent('poi:goto-admin', { detail: { group: 'crawl' } }))
}

// ============ 导出选中（前端生成，不是后端全量） ============
// 值保持原始数字 / 文本，单位写在表头：数值列在 Excel 里仍可求和排序
const PRICE_ORIGIN_TEXT = { crawled: '实采', estimated: '估算', user_verified: '人工核实' }

const CSV_COLUMNS = {
  bank: [
    { key: 'name', label: '名称' },
    { key: 'district', label: '区县' },
    { key: 'address', label: '地址' },
    { key: 'bank_type', label: '银行类型' },
    { key: 'phone', label: '电话' },
    { key: 'business_hours', label: '营业时间' },
    { key: 'lng', label: '经度' },
    { key: 'lat', label: '纬度' },
    { key: 'updated_at', label: '更新时间' },
  ],
  community: [
    { key: 'name', label: '名称' },
    { key: 'district', label: '区县' },
    { key: 'address', label: '地址' },
    { key: 'avg_price', label: '均价(元/㎡)' },
    { key: 'price_low', label: '区间下限(元/㎡)' },
    { key: 'price_high', label: '区间上限(元/㎡)' },
    { key: 'built_year', label: '建成年份' },
    { key: 'property_fee', label: '物业费(元/㎡·月)' },
    {
      key: 'price_origin',
      label: '价格来源',
      format: (row) => PRICE_ORIGIN_TEXT[row.price_origin] || row.price_origin || '',
    },
    { key: 'updated_at', label: '更新时间' },
  ],
}

function dateStamp() {
  const d = new Date()
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}`
}

function exportSelected() {
  const rows = selectedItems.value
  if (!rows.length) {
    showToast('warning', '请先勾选要导出的记录')
    return
  }
  const csv = toCsv(rows, CSV_COLUMNS[type.value])
  const name = `POI_${typeLabel.value}_选中${rows.length}条_${dateStamp()}.csv`
  if (downloadCsv(name, csv)) {
    showToast('success', `已导出选中的 ${rows.length} 条（UTF-8 BOM，Excel 可直接打开）`)
  } else {
    showToast('error', '当前环境不支持前端下载，请改用「导出 CSV」走后端导出')
  }
}

// ============ 批量停用 ============
// 逐条串行调用 setPoiActive：后端每次写都会校验 revision 并写审计，
// 并发 Promise.all 只会让多条互相争锁、失败成片，失败原因也分不清是哪条。
// 每 10 条一批，批内顺序等待，批间也不并发，进度能稳定推进。
async function confirmBatchDeactivate() {
  if (batching.value) return
  const targets = selectedItems.value.slice()
  if (!targets.length) {
    showToast('warning', '请先勾选要停用的记录')
    return
  }
  const ok = window.confirm(
    `确认停用选中的 ${targets.length} 条${typeLabel.value}？\n`
    + '停用后不在列表 / 地图 / 统计中出现，但数据不删除，可在「数据运营 → 已停用记录」恢复。',
  )
  if (!ok) return

  batching.value = true
  batchDone.value = 0
  batchTotal.value = targets.length
  batchReport.value = null

  const results = []
  for (const group of chunk(targets, DEFAULT_BATCH_SIZE)) {
    for (const item of group) {
      try {
        await setPoiActive(type.value, item.id, false, BATCH_REASON, item.revision)
        results.push({ id: item.id, name: item.name, ok: true })
      } catch (e) {
        // 单条失败不中断整批：记下原因，继续处理后面的记录
        results.push({
          id: item.id,
          name: item.name,
          ok: false,
          status: e?.response?.status,
          reason: batchErrorText(e),
        })
      }
      batchDone.value += 1
    }
  }

  const report = summarizeBatch(results)
  batchReport.value = report
  batching.value = false
  batchDone.value = 0
  batchTotal.value = 0

  if (report.failed) {
    // 失败条目不静默吞掉：toast 给结论，报告面板留逐条明细
    showToast('warning', `${report.headline}：${report.reasonText}`)
  } else {
    showToast('success', `已停用 ${report.ok} 条，可在「数据运营 → 已停用记录」恢复`)
  }

  // 停用后这些行不该再留在当前页的勾选里：刷当前页并清空选择
  clearSelection()
  await load()
  // 整页都被停用时，页码会停在空页上；回退一页让用户看到还有数据的那一页
  if (!items.value.length && page.value > 1) {
    page.value -= 1
    await load()
  }
}

async function load() {
  const listRequestSeq = listGate.next()
  loading.value = true
  error.value = ''
  // 每次换页 / 换筛选 / 刷新都清空勾选：否则上一页的 id 会留下来，
  // 用户以为只停用了眼前 3 条，实际把已经翻走的那几条也算进去了。
  // 批量执行中的刷新（切回标签页会触发）例外：清空会让进度条直接消失。
  if (!batching.value) selectedIds.value = []
  try {
    const params = {
      page: page.value,
      page_size: pageSize,
      city: currentCity.value || undefined,
      keyword: keyword.value || undefined,
      district: district.value || undefined,
      source: sourceFilter.value || undefined,
      sort_by: sortBy.value || undefined,
      order: sortBy.value ? order.value : undefined,
    }
    if (type.value === 'bank') {
      params.bank_type = bankType.value || undefined
      if (onlyHasPhone.value) params.has_phone = true
      if (onlyHasHours.value) params.has_hours = true
    } else {
      params.price_min = priceMin.value || undefined
      params.price_max = priceMax.value || undefined
      params.year_min = yearMin.value || undefined
      params.year_max = yearMax.value || undefined
    }
    // P2：COUNT(*) 只在「第 1 页 / 筛选变化」时算；同筛选翻页传 with_total=false。
    // 指纹在全部筛选拼好后算，不含 page/page_size（翻页不改变总数），
    // 含排序（保守：排序变化也重算一次）。
    const filterKey = JSON.stringify({
      type: type.value,
      city: params.city,
      keyword: params.keyword,
      district: params.district,
      source: params.source,
      sort_by: params.sort_by,
      order: params.order,
      bank_type: params.bank_type,
      has_phone: params.has_phone,
      has_hours: params.has_hours,
      price_min: params.price_min,
      price_max: params.price_max,
      year_min: params.year_min,
      year_max: params.year_max,
    })
    params.with_total = page.value === 1 || filterKey !== lastListFilterKey
    let res
    if (type.value === 'bank') {
      res = await fetchBanks(params)
    } else {
      res = await fetchCommunities(params)
    }
    if (!listGate.isCurrent(listRequestSeq)) return
    items.value = res.items || []
    // P2：total=-1 表示后端本页跳过了 COUNT(*)，沿用同筛选上次的总数；
    // 只有带回了真实总数（>=0）才更新 total 与筛选指纹。
    if (res.total != null && res.total >= 0) {
      total.value = res.total
      lastListFilterKey = filterKey
    }
  } catch (e) {
    if (!listGate.isCurrent(listRequestSeq)) return
    error.value = '列表加载失败：' + describeError(e)
    items.value = []
    total.value = 0
    // 总数已清零：下次加载必须重算（否则同筛选翻页会沿用 0）。
    lastListFilterKey = ''
  } finally {
    if (listGate.isCurrent(listRequestSeq)) loading.value = false
  }
}

function openFeedback(item) {
  // 用 targetType 快照打开弹窗时的数据类型：弹窗开着时即便切换全局 type，
  // 字段选项与提交的目标类型也不会跟着变，避免把纠错写进错的表
  feedback.value = {
    visible: true, item,
    targetType: type.value,
    field: 'name', newValue: '', note: '',
  }
}

async function submitFeedback() {
  if (submitting.value) return
  if (!feedback.value.newValue.trim()) {
    showToast('error', '请填写「新值」后再提交')
    return
  }
  submitting.value = true
  try {
    await submitCorrection({
      target_type: feedback.value.targetType,
      target_id: feedback.value.item.id,
      poi_name: feedback.value.item.name,
      field: feedback.value.field,
      old_value: String(feedback.value.item[feedback.value.field] ?? ''),
      new_value: feedback.value.newValue.trim(),
      note: feedback.value.note,
    })
    feedback.value.visible = false
    showToast('success', '纠错已提交，等待审核')
  } catch (e) {
    showToast('error', '提交失败：' + describeError(e, '请稍后重试'))
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.list-view { display: flex; flex-direction: column; height: 100%; min-width: 0; }
/* 筛选栏：一块浅色卡片，把散落在背景上的控件收拢到同一层级 */
.filter-bar {
  margin-bottom: 16px;
  padding: 16px;
  background: linear-gradient(180deg, #ffffff 0%, #fbfcfe 100%);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow-1);
}
.tabs { display: flex; gap: 8px; margin-bottom: 14px; }
.tab {
  padding: 8px 20px;
  border-radius: var(--radius-pill);
  background: var(--surface-muted);
  border: 1px solid var(--border);
  color: var(--t2);
  font-size: 13px;
  transition: color 0.16s ease, background 0.16s ease, border-color 0.16s ease;
}
.tab:hover { color: var(--t1); border-color: var(--border-strong); }
.tab.on {
  background: var(--brand-grad);
  color: var(--brand-ink);
  font-weight: 600;
  border-color: transparent;
  box-shadow: 0 1px 2px rgba(37, 99, 235, 0.35);
}
.filters { display: flex; gap: 10px; flex-wrap: wrap; }
/* G8：数字筛选校验失败的行内提示（不发请求） */
.filter-error {
  margin: 10px 0 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: rgba(220, 38, 38, 0.08);
  border: 1px solid rgba(220, 38, 38, 0.3);
  color: var(--danger);
  font-size: 12.5px;
}
/* G16：导出范围的可见说明（不只藏在 title 里） */
.export-note {
  align-self: center;
  font-size: 11px;
  color: var(--t3);
  white-space: nowrap;
}
/* 列表式查询 / 编辑入口说明：直接回应「编辑入口在哪里」的追问 */
.list-guide {
  display: flex; align-items: center; flex-wrap: wrap; gap: 4px 6px;
  margin: -6px 0 14px; padding: 8px 12px;
  font-size: 11px; line-height: 1.6; color: var(--t2);
  background: var(--surface-muted); border: 1px solid var(--border);
  border-radius: var(--radius-sm);
}
.list-guide strong { color: var(--brand); font-weight: 600; }
.guide-tag {
  padding: 1px 8px; margin-right: 4px;
  border-radius: var(--radius-pill);
  background: var(--brand-50); color: var(--brand); font-size: 10px;
}
.inp {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 13px;
  background: #ffffff;
  color: var(--t1);
  min-width: 0;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03) inset;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.inp:focus {
  border-color: var(--brand);
  box-shadow: var(--ring);
}
.inp.num { width: 120px; }
.inp.sel { min-width: 112px; cursor: pointer; }
.sort-order { white-space: nowrap; }
.sort-order:disabled { opacity: .45; cursor: not-allowed; }
.inp.area { width: 100%; resize: vertical; }
.card-list { flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 10px; }
/* 城市级参考均价提示条：虚线与弱底色，与小区价格卡片在视觉上明确分层 */
.city-ref-note {
  margin: 0 0 10px;
  padding: 9px 13px;
  border: 1px dashed var(--border);
  border-radius: var(--radius);
  background: rgba(13, 148, 136, 0.055);
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--t2);
}

.city-ref-note b {
  color: var(--t1);
  margin-right: 4px;
}

.city-ref-note span {
  color: var(--t3);
}

.card {
  background: var(--surface-grad, var(--surface));
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 15px 18px;
  min-height: 112px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  box-shadow: var(--shadow-1);
  content-visibility: auto;
  contain-intrinsic-size: auto 136px;
  transition: border-color 0.18s var(--ease-out), transform 0.18s var(--ease-out), box-shadow 0.18s var(--ease-out);
}
/* 整圈克制边框 + 悬停语义高亮，摒弃圆角卡片左侧竖条 */
.card:hover {
  border-color: var(--border-strong);
  box-shadow: var(--shadow-2);
  transform: translateY(-1px);
}
.card.bank:hover { border-color: rgba(37, 99, 235, 0.36); }
.card.community:hover { border-color: rgba(13, 148, 136, 0.4); }
.card-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.c-name { font-size: 15px; font-weight: 600; word-break: break-word; min-width: 0; }
.c-tag {
  font-size: 11px;
  color: var(--brand);
  background: var(--brand-50);
  border: 1px solid rgba(37, 99, 235, 0.2);
  padding: 2px 8px;
  border-radius: 4px;
  align-self: center;
}
/* 均价大数字 + 单位小字 + 波动带区间小字 */
.c-price {
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  font-size: 21px;
  font-weight: 800;
  letter-spacing: -0.01em;
  color: #0b7c72;
  line-height: 1;
  margin-left: auto;
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
}
.c-price em { font-style: normal; font-size: 11.5px; font-weight: 500; color: var(--t3); }
.c-src-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--border);
  color: var(--t2);
  background: var(--surface-muted);
  white-space: nowrap;
}
.c-src-badge.src-amap { color: #1d4ed8; background: #eff6ff; border-color: #bfdbfe; }
.c-src-badge.src-baidu { color: #1e40af; background: #eef2ff; border-color: #c7d2fe; }
.c-src-badge.src-tianditu { color: #0369a1; background: #f0f9ff; border-color: #bae6fd; }
.c-src-badge.src-osm { color: #047857; background: #ecfdf5; border-color: #a7f3d0; }
.c-src-badge.src-web { color: #0f766e; background: #f0fdfa; border-color: #99f6e4; }
.c-src-badge.src-manual,
.c-src-badge.src-user_verified { color: #15803d; background: #f0fdf4; border-color: #bbf7d0; }
.c-src-badge.src-seed { color: #b45309; background: #fffbeb; border-color: #fde68a; }
.c-band {
  font-size: 11px;
  font-weight: 500;
  color: var(--t3);
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  background: var(--surface-muted);
}
/* 价格来源徽章样式在 components/PriceSourceBadge.vue（列表与地图共用） */
.c-addr { font-size: 12.5px; color: var(--t3); margin-top: 6px; word-break: break-word; }
/* 行内小图标：替代系统 emoji，统一为线性 SVG */
.ico { width: 13px; height: 13px; margin-right: 4px; vertical-align: -2px; stroke: var(--t3); fill: none; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }
.c-fac { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.c-fac .c-tag { max-width: 240px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.c-meta { display: flex; align-items: center; gap: 14px; margin-top: 8px; font-size: 12px; color: var(--t2); flex-wrap: wrap; }
.link-btn { background: none; color: var(--brand); font-size: 12px; padding: 0; transition: color 0.15s ease, opacity 0.15s ease; }
.link-btn:hover { color: var(--brand-600); text-decoration: underline; }

/* 加载骨架 */
.skeleton { display: flex; flex-direction: column; gap: 10px; }
.sk-line {
  height: 12px;
  border-radius: 6px;
  background: linear-gradient(90deg, var(--surface-muted) 25%, var(--surface-2) 50%, var(--surface-muted) 75%);
  background-size: 200% 100%;
  animation: sk 1.2s ease infinite;
}
.sk-line.w40 { width: 40%; }
.sk-line.w70 { width: 70%; }
.sk-line.w50 { width: 50%; }
@keyframes sk { from { background-position: 200% 0; } to { background-position: -200% 0; } }

/* 错误 / 空状态 */
.state-block { text-align: center; padding: 40px 20px; color: var(--t2); }
.state-block p { margin-bottom: 12px; font-size: 13px; word-break: break-word; }
.state-block.empty .empty-title { font-size: 15px; color: var(--t1); margin-bottom: 6px; }
.state-block.empty .empty-sub { color: var(--t3); font-size: 12.5px; margin-bottom: 0; }

.pager { display: flex; align-items: center; justify-content: center; gap: 14px; padding: 16px 0; flex-wrap: wrap; }
.page-info {
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  font-size: 12.5px;
  color: var(--t3);
}
.btn:disabled { opacity: 0.55; cursor: not-allowed; }

/* ============ 批量操作条 ============ */
/* 位置在滚动容器之外（列表自己滚），所以它天然常驻，不需要 sticky 也不会被滚走 */
.bulk-bar {
  position: sticky;
  top: 0;
  z-index: 3;
  display: flex;
  align-items: center;
  gap: 10px 14px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  padding: 8px 12px;
  background: var(--surface-grad);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  box-shadow: var(--shadow-1);
}
.bulk-check {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 12.5px;
  color: var(--t2);
  cursor: pointer;
  user-select: none;
}
.bulk-check input,
.row-check input {
  width: 15px;
  height: 15px;
  accent-color: var(--brand);
  cursor: pointer;
  flex-shrink: 0;
}
.bulk-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-left: auto;
}
.bulk-count {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--brand);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.bulk-stop { color: var(--danger); }
.bulk-stop:hover { color: var(--danger); border-color: var(--danger); background: rgba(220, 38, 38, 0.06); }
.bulk-stop:disabled { color: var(--danger); }

/* 批量结果面板：失败明细留在原地，用户可逐条核对后再刷新重试 */
.batch-report {
  margin-bottom: 10px;
  padding: 10px 12px;
  border: 1px solid var(--warning);
  border-radius: var(--radius-sm);
  background: rgba(217, 119, 6, 0.06);
  font-size: 12px;
  color: var(--t2);
}
.batch-report.ok { border-color: var(--success); background: rgba(22, 163, 74, 0.06); }
.br-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.br-head strong { color: var(--t1); font-size: 12.5px; }
.br-reason { margin-top: 4px; color: var(--warning); }
.batch-report.ok .br-reason { color: var(--success); }
.br-list { margin-top: 6px; padding-left: 18px; max-height: 132px; overflow-y: auto; }
.br-list li { margin-top: 2px; line-height: 1.5; }
.br-name { color: var(--t1); margin-right: 6px; }
.br-why { color: var(--t3); }

/* 卡片勾选与选中态：整圈品牌色描边 + 极淡底色，扫一眼就知道哪几条会被操作 */
.card.on {
  border-color: var(--brand);
  background: linear-gradient(180deg, #ffffff 0%, var(--brand-50) 100%);
  box-shadow: 0 0 0 1px var(--brand-100), var(--shadow-1);
}
.card.on.community {
  border-color: var(--accent);
  background: linear-gradient(180deg, #ffffff 0%, var(--accent-50) 100%);
  box-shadow: 0 0 0 1px rgba(13, 148, 136, 0.16), var(--shadow-1);
}
.row-check { display: inline-flex; align-items: center; align-self: center; }

/* 空态的两个可点操作：不只告诉用户「没有」，而是给出下一步 */
.empty-actions { display: flex; justify-content: center; gap: 10px; flex-wrap: wrap; margin-top: 14px; }

.feedback-mask {
  position: fixed; inset: 0; background: rgba(15, 23, 42, 0.42);
  backdrop-filter: blur(4px);
  display: flex; align-items: center; justify-content: center; z-index: 100;
  padding: 16px;
}
.feedback-dialog {
  background: var(--surface); border: 1px solid var(--border); border-radius: 16px;
  padding: 24px; width: min(380px, calc(100vw - 32px)); max-width: 100%;
  max-height: calc(100vh - 32px); overflow-y: auto;
  box-shadow: var(--shadow-3);
  animation: fade-up 0.2s var(--ease-out) both;
  display: flex; flex-direction: column; gap: 8px;
}
.feedback-dialog h4 { font-size: 15px; margin-bottom: 6px; word-break: break-word; }
.feedback-dialog label { font-size: 12px; color: var(--t2); margin-top: 4px; }
.dialog-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 12px; flex-wrap: wrap; }

@media (max-width: 768px) {
  .inp.num { width: 100%; }
  .card { padding: 12px 14px; }
}

.manage-toggle.on,
.more-toggle.on {
  border-color: rgba(37, 99, 235, 0.35);
  color: var(--brand);
  background: var(--brand-50);
  font-weight: 600;
}
.more-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--border);
}
.c-price-cityref {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  background: rgba(13, 148, 136, 0.08);
  border: 1px dashed rgba(13, 148, 136, 0.32);
  color: #0f766e;
  font-size: 12px;
  font-weight: 600;
  cursor: help;
}
.c-price-cityref em {
  font-style: normal;
  font-weight: 500;
  margin-left: 1px;
}
.cityref-src {
  font-size: 11px;
  font-weight: 500;
  color: #0d9488;
  text-decoration: none;
}
a.cityref-src:hover {
  text-decoration: underline;
}
.locate-btn {
  color: var(--brand);
  font-weight: 500;
}
.fav-filter-tab {
  margin-left: auto;
}
.fav-btn.on {
  color: #d97706;
  font-weight: 600;
}
.cmp-btn.on {
  color: #15803d;
  font-weight: 600;
}
.copy-chip {
  margin-left: 6px;
  padding: 1px 6px;
  border-radius: 4px;
  border: 1px solid var(--border);
  background: var(--surface-muted);
  color: var(--t3);
  font-size: 11px;
  cursor: pointer;
}
.copy-chip:hover { color: var(--brand); border-color: rgba(37, 99, 235, 0.35); }
.tel-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--t2);
  text-decoration: none;
}
.tel-link:hover { color: var(--brand); text-decoration: underline; }
.feature-tip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
  padding: 9px 12px;
  border-radius: var(--radius-sm);
  background: rgba(37, 99, 235, 0.06);
  border: 1px solid rgba(37, 99, 235, 0.18);
  font-size: 12px;
  color: var(--t2);
}
.tip-ok {
  padding: 3px 10px;
  font-size: 12px;
  white-space: nowrap;
}
.bank-quick-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding-top: 8px;
  border-top: 1px dashed var(--border);
}
.bq-label { font-size: 11.5px; color: var(--t3); font-weight: 600; }
.bq-sep { width: 1px; height: 14px; background: var(--border); margin: 0 2px; }
.bq-chip {
  padding: 3px 9px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--t2);
  font-size: 11.5px;
  cursor: pointer;
  transition: all 0.14s ease;
}
.bq-chip:hover { border-color: var(--brand); color: var(--brand); }
.bq-chip.on {
  background: var(--brand);
  border-color: var(--brand);
  color: #fff;
  font-weight: 600;
}
.bq-chip.guard.on {
  background: #0f766e;
  border-color: #0f766e;
}

/* 窄屏（手机）：列表本来就是卡片式，这里只做「不横向溢出 + 可点」的退化：
   - 价格从标题右侧独占一行，避免和名称挤在一起被截断；
   - 筛选控件与批量按钮铺满一行，触控目标不缩成小方块；
   - 批量结果里的失败明细限高滚动，不把卡片挤出屏幕。 */
@media (max-width: 640px) {
  .card-list { overflow-x: hidden; }
  .card-head { align-items: flex-start; }
  .c-price {
    margin-left: 0;
    width: 100%;
    flex-wrap: wrap;
    font-size: 19px;
  }
  .c-band { max-width: 100%; overflow-wrap: anywhere; }
  .filters > .inp,
  .filters > .sel { width: 100%; }
  .bulk-bar { padding: 8px 10px; }
  .bulk-actions { width: 100%; margin-left: 0; }
  .bulk-actions .btn { flex: 1 1 auto; justify-content: center; }
  .bulk-count { width: 100%; }
  .pager { gap: 8px; }
  .pager .page-info { width: 100%; text-align: center; }
}
</style>
