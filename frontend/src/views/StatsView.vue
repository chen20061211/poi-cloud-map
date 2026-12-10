<template>
  <div class="stats-view">
    <!-- 视角切换：默认 B 端「片区供需洞察」，一键切「数据治理与合规」（运营/审计视角） -->
    <div class="mode-bar" role="tablist" aria-label="统计视角切换">
      <div class="mode-tabs" @keydown="onModeTabKeydown">
        <button
          id="stats-tab-public"
          ref="modeTabPublic"
          type="button"
          class="mode-tab"
          :class="{ on: viewMode === 'public' }"
          role="tab"
          :aria-selected="viewMode === 'public'"
          aria-controls="stats-panel-public"
          :tabindex="viewMode === 'public' ? 0 : -1"
          @click="viewMode = 'public'"
        >
          片区供需洞察
        </button>
        <button
          id="stats-tab-pro"
          ref="modeTabPro"
          type="button"
          class="mode-tab"
          :class="{ on: viewMode === 'pro' }"
          role="tab"
          :aria-selected="viewMode === 'pro'"
          aria-controls="stats-panel-pro"
          :tabindex="viewMode === 'pro' ? 0 : -1"
          @click="viewMode = 'pro'"
        >
          数据治理与合规
        </button>
      </div>
      <span class="mode-hint">
        {{ viewMode === 'public' ? '面向选址调研：识别网点空白与高潜片区，点击区县可直达台账明细' : '面向数据运营与审计：新鲜度、闭环三数、房价来源凭证与异常巡检' }}
      </span>
    </div>

    <!-- 加载 / 错误状态条 -->
    <div v-if="error" class="state-bar" role="alert">
      <span>{{ error }}</span>
      <button class="btn btn-ghost" title="重新加载统计数据" @click="loadAll">重试</button>
    </div>
    <div v-else-if="loading" class="state-bar" role="status" aria-live="polite">正在加载统计数据…</div>

    <!-- B 端选址视角顶部 3 张结论卡 -->
    <div v-if="viewMode === 'public' && !loading && (bankDensity.length || priceDist.length || hotRegions.length || supplyRows.length)" class="insight-kpis">
      <button
        v-if="topOpportunity"
        type="button"
        class="kpi-card clickable"
        :title="`查看${topOpportunity.district}的小区台账`"
        @click="jumpDistrict(topOpportunity.district, 'community')"
      >
        <span class="kpi-label">优先关注片区（{{ topOpportunity.signal_label }}）</span>
        <strong class="kpi-val">{{ topOpportunity.district }}</strong>
        <span class="kpi-sub">{{ topOpportunity.community_count }} 小区 / {{ topOpportunity.bank_count }} 银行 · 点击核查 →</span>
      </button>
      <button
        v-else-if="bankDensity.length"
        type="button"
        class="kpi-card clickable"
        :title="`查看${top(bankDensity).label}银行网点台账`"
        @click="jumpDistrict(top(bankDensity).label, 'bank')"
      >
        <span class="kpi-label">网点最密集区</span>
        <strong class="kpi-val">{{ top(bankDensity).label }}</strong>
        <span class="kpi-sub">{{ top(bankDensity).count }} 家银行 · 点击查看 →</span>
      </button>
      <button
        v-if="priceDist.length"
        type="button"
        class="kpi-card clickable"
        :title="`查看${top(priceDist).label}价位的社区台账`"
        @click="jumpPriceRange(top(priceDist).label)"
      >
        <span class="kpi-label">主流客群价位带</span>
        <strong class="kpi-val">{{ top(priceDist).label }}</strong>
        <span class="kpi-sub">{{ top(priceDist).count }} 个小区 · 点击查看 →</span>
      </button>
      <button
        v-if="hotRegions.length"
        type="button"
        class="kpi-card clickable"
        :title="`查看${top(hotRegions).label}相关台账`"
        @click="jumpDistrict(top(hotRegions).label, 'bank')"
      >
        <span class="kpi-label">调研最热区县</span>
        <strong class="kpi-val">{{ top(hotRegions).label }}</strong>
        <span class="kpi-sub">{{ top(hotRegions).count }} 次查询 · 点击查看 →</span>
      </button>
    </div>

    <div class="stats-grid">
      <!-- G14：两个视角各包一层 tabpanel（display:contents，不改 grid 布局） -->
      <div id="stats-panel-public" class="stats-group" role="tabpanel" aria-labelledby="stats-tab-public" v-show="viewMode === 'public'">
      <!-- B 端核心交叉表：各区县银行-社区供需比（选址空白识别） -->
      <div v-show="viewMode === 'public'" class="stat-card quality-card supply-card" role="region" aria-label="各区县银行与社区供需比分析">
        <h4>各区县银行-社区供需比（选址空白识别）</h4>
        <p v-if="!loading && chartErrors.supply" class="chart-error" role="alert">
          {{ chartErrors.supply }} <button class="link-btn" @click="loadAll">重试</button>
        </p>
        <div class="chart-sum" v-if="!loading && supplySummary">
          <span>全市 <b>{{ supplySummary.total_banks }}</b> 银行 / <b>{{ supplySummary.total_communities }}</b> 小区</span>
          <span v-if="supplySummary.city_community_per_bank != null" class="chip">
            全市均比 {{ supplySummary.city_community_per_bank }} 小区/网点
          </span>
        </div>
        <div v-if="supplyRows.length" class="quality-table-wrap">
          <table class="quality-table supply-table">
            <thead>
              <tr>
                <th>区县</th>
                <th>银行(品牌)</th>
                <th>小区</th>
                <th>供需比</th>
                <th>参考均价</th>
                <th>选址信号</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="r in supplyRows"
                :key="r.district"
                class="clickable-row"
                tabindex="0"
                :title="`点击查看${r.district}社区台账`"
                @click="jumpDistrict(r.district, 'community')"
                @keydown.enter.prevent="jumpDistrict(r.district, 'community')"
              >
                <td><strong>{{ r.district }}</strong></td>
                <td class="mono">{{ r.bank_count }} ({{ r.bank_brand_count }})</td>
                <td class="mono">{{ r.community_count }}</td>
                <td class="mono">{{ r.community_per_bank == null ? '—' : r.community_per_bank }}</td>
                <td class="mono">{{ r.avg_price ? `${(r.avg_price / 10000).toFixed(1)}万` : '暂无' }}</td>
                <td><span class="sd-tag" :class="r.signal">{{ r.signal_label }}</span></td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else-if="!loading" class="empty">当前城市暂无供需交叉数据，触发采集后即可自动生成</p>
        <p class="hint">口径说明：供需比 = 活跃小区数 ÷ 活跃银行数（越高代表网点相对稀缺）；≥ 全市均比 1.25 倍判为「潜在布点机会」，≤ 0.75 倍判为「竞争密集区」，点击行可直达该区台账。</p>
      </div>

      <!-- 算法主动推荐：O(N) 空间哈希网格 + 3×3 邻域，找出社区密集/均价较高/网点极少的真实空白微片区 -->
      <div v-show="viewMode === 'public'" class="stat-card quality-card" role="region" aria-label="空白微片区算法推荐">
        <h4>优先关注片区 · 空网格算法推荐 <span class="algo-badge">O(N) 网格</span></h4>
        <p v-if="!loading && chartErrors.blank" class="chart-error" role="alert">
          {{ chartErrors.blank }} <button class="link-btn" @click="loadAll">重试</button>
        </p>
        <p class="hint" style="margin: 2px 0 10px;">按 1km 网格线性扫描全库真实点位，统计每格 3×3 邻域（约 1.5km）的小区数、均价与银行数，自动筛出高潜空白点。点击卡片飞到地图并自动画圈测算。</p>
        <div v-if="blankAreas?.items?.length" class="blank-area-list" role="list">
          <button
            v-for="a in blankAreas.items"
            :key="a.rank"
            type="button"
            class="blank-area-item"
            role="listitem"
            :title="`飞到 ${a.center.lng}, ${a.center.lat} 并自动测算 1km 商圈`"
            @click="jumpToAssess(a)"
          >
            <span class="ba-rank">{{ a.rank }}</span>
            <span class="ba-main">
              <strong>{{ a.district || '未分区县' }} · 空白微片区</strong>
              <span class="ba-metrics">
                {{ a.neighborhood.communities }} 小区 /
                {{ a.neighborhood.banks }} 银行 ·
                {{ a.neighborhood.avg_price ? `${(a.neighborhood.avg_price / 10000).toFixed(1)}万/㎡` : '均价未采集' }}
                <em v-if="a.price_confidence === 'none'" class="ba-noprice">（种子区·无均价）</em>
              </span>
            </span>
            <span class="ba-score">{{ a.score }}<small>分</small></span>
          </button>
        </div>
        <p v-else-if="!loading" class="empty">当前城市暂无满足「社区密集 + 网点极少」的空白网格</p>
        <p class="hint">口径说明：按 1km 网格对 3×3 邻域（约 3km 方形）做空间去重粗筛，中心点为网格几何中心（非虚构 POI）；点击卡片飞图后默认以 1km 精确圆复核测算，数字随范围收窄属正常口径差异。</p>
      </div>

      <div v-show="viewMode === 'public'" class="stat-card" role="region" aria-label="银行网点密度（按区县）">
        <h4>银行网点密度（按区县）</h4>
        <p v-if="!loading && chartErrors.bankDensity" class="chart-error" role="alert">
          {{ chartErrors.bankDensity }} <button class="link-btn" @click="loadAll">重试</button>
        </p>
        <div class="chart-sum" v-if="!loading && bankDensity.length">
          <span>合计 <b>{{ total(bankDensity) }}</b> 家</span>
          <span class="chip">最高 {{ top(bankDensity).label }} · {{ top(bankDensity).count }}</span>
        </div>
        <div class="bar-chart" role="list" aria-label="银行网点密度">
          <template v-if="loading">
            <div v-for="n in 3" :key="n" class="bar-row skeleton-row" aria-hidden="true">
              <span class="sk-bar label"></span>
              <div class="bar-track"><div class="sk-bar fill"></div></div>
              <span class="sk-bar val"></span>
            </div>
          </template>
          <template v-else-if="bankDensity.length">
            <div class="axis" aria-hidden="true" title="条形按本图最高值归一，右侧为占总量比例">
              <span v-for="(t, i) in axisTicks(bankDensity)" :key="i">{{ t }}</span>
            </div>
            <div
              v-for="d in bankDensity"
              :key="d.district"
              class="bar-row clickable"
              role="listitem"
              tabindex="0"
              :title="`点击查看${d.district}的银行网点列表`"
              @click="jumpDistrict(d.district, 'bank')"
              @keydown.enter.prevent="jumpDistrict(d.district, 'bank')"
            >
              <span class="bar-label">{{ d.district }}</span>
              <div class="bar-track">
                <div class="bar-fill bank" :style="{ width: barWidth(d.count, bankDensity) }"></div>
              </div>
              <span class="bar-val" :title="`${d.district}：${d.count} 家，占全市 ${percent(d.count, bankDensity)}%`">
                {{ d.count }}<em>{{ percent(d.count, bankDensity) }}%</em>
              </span>
            </div>
          </template>
          <p v-else class="empty">暂时没有银行密度数据，触发抓取后即可查看</p>
        </div>
      </div>

      <!-- 小区价格分布：SVG 环图 + 联动图例 -->
      <div v-show="viewMode === 'public'" class="stat-card" role="region" aria-label="小区价格分布">
        <h4>小区价格分布</h4>
        <p v-if="!loading && chartErrors.priceDist" class="chart-error" role="alert">
          {{ chartErrors.priceDist }} <button class="link-btn" @click="loadAll">重试</button>
        </p>
        <div class="chart-sum" v-if="!loading && priceDist.length">
          <span>合计 <b>{{ total(priceDist) }}</b> 个小区</span>
          <span class="chip">最多价位 {{ top(priceDist).label }} · {{ top(priceDist).count }}</span>
        </div>
        <div class="donut-wrap" role="list" aria-label="小区价格分布">
          <template v-if="loading">
            <div class="donut-skeleton" aria-hidden="true"></div>
          </template>
          <template v-else-if="donutSegs.length">
            <div class="donut-box">
              <svg viewBox="0 0 140 140" class="donut" aria-hidden="true">
                <circle cx="70" cy="70" r="52" class="donut-bg" />
                <circle
                  v-for="s in donutSegs"
                  :key="s.label"
                  cx="70" cy="70" r="52"
                  class="donut-seg"
                  :stroke="s.color"
                  :stroke-dasharray="`${s.len} ${donutC - s.len}`"
                  :stroke-dashoffset="s.offset"
                />
              </svg>
              <div class="donut-center">
                <b class="mono">{{ total(priceDist) }}</b>
                <span>小区</span>
              </div>
            </div>
            <div class="donut-legend" role="list">
              <div
                v-for="s in donutSegs"
                :key="s.label"
                class="legend-row clickable"
                role="listitem"
                tabindex="0"
                :title="`点击查看${s.label}的小区列表（${s.count} 个，占 ${s.pct}%）`"
                @click="jumpPriceRange(s.label)"
                @keydown.enter.prevent="jumpPriceRange(s.label)"
              >
                <span class="lg-dot" :style="{ background: s.color }"></span>
                <span class="lg-label">{{ s.label }}</span>
                <span class="lg-count mono">{{ s.count }}</span>
                <span class="lg-pct mono">{{ s.pct }}%</span>
              </div>
            </div>
          </template>
          <div v-else-if="cityPriceRef" class="city-ref-empty">
            <div class="cre-val mono">
              <span>参考城市均价</span>
              <strong>≈ {{ (cityPriceRef.avg_price / 10000).toFixed(2) }} 万/㎡</strong>
            </div>
            <p class="cre-meta">
              {{ cityPriceRef.source_short }} · {{ cityPriceRef.as_of }}（城市级口径，非单小区均价）
              <a
                v-if="cityPriceRef.source_url"
                :href="cityPriceRef.source_url"
                target="_blank"
                rel="noopener noreferrer"
              >查看出处 ↗</a>
            </p>
            <p class="cre-note">当前城市暂未采集逐小区价格，不编造小区级价格分档；欢迎通过「纠错 / 补充」提交真实小区价。</p>
          </div>
          <p v-else class="empty">暂时没有价格分布数据，用户纠错补充后会更完整</p>
        </div>
        <p class="hint">均价依据双期公开月报锚点校准的板块价格带 + 小区特征加权，非官方成交价；点价格旁「来源」可查看完整登记，也可由用户纠错更正</p>
      </div>

      <!-- 查询热点区域：名次徽章 + 进度条 -->
      <div v-show="viewMode === 'public'" class="stat-card" role="region" aria-label="查询热点区域">
        <h4>查询热点区域</h4>
        <p v-if="!loading && chartErrors.hotRegions" class="chart-error" role="alert">
          {{ chartErrors.hotRegions }} <button class="link-btn" @click="loadAll">重试</button>
        </p>
        <div class="chart-sum" v-if="!loading && hotRegions.length">
          <span>合计 <b>{{ total(hotRegions) }}</b> 次查询</span>
          <span class="chip">最热 {{ top(hotRegions).label }} · {{ top(hotRegions).count }}</span>
        </div>
        <div class="bar-chart hot-chart" role="list" aria-label="查询热点区域">
          <template v-if="loading">
            <div v-for="n in 3" :key="n" class="bar-row skeleton-row" aria-hidden="true">
              <span class="sk-bar label"></span>
              <div class="bar-track"><div class="sk-bar fill"></div></div>
              <span class="sk-bar val"></span>
            </div>
          </template>
          <template v-else-if="hotRegions.length">
            <div class="axis" aria-hidden="true" title="条形按本图最高值归一，右侧为占总量比例">
              <span v-for="(t, i) in axisTicks(hotRegions)" :key="i">{{ t }}</span>
            </div>
            <div
              v-for="(d, i) in hotRegions"
              :key="d.district"
              class="bar-row clickable"
              role="listitem"
              tabindex="0"
              :title="`点击查看${d.district}的银行网点列表`"
              @click="jumpDistrict(d.district, 'bank')"
              @keydown.enter.prevent="jumpDistrict(d.district, 'bank')"
            >
              <span class="rank-badge" :class="`r${i + 1}`" aria-hidden="true">{{ i + 1 }}</span>
              <span class="bar-label">{{ d.district }}</span>
              <div class="bar-track">
                <div class="bar-fill hot" :style="{ width: barWidth(d.count, hotRegions) }"></div>
              </div>
              <span class="bar-val" :title="`${d.district}：${d.count} 次查询，占 ${percent(d.count, hotRegions)}%`">
                {{ d.count }}<em>{{ percent(d.count, hotRegions) }}%</em>
              </span>
            </div>
          </template>
          <!-- 空态要写清是哪个城市没有记录：切换城市后如果仍显示别市区县，
               用户会以为功能坏了；这里明确「该城市暂无」。 -->
          <p v-else class="empty">
            {{ currentCity || '当前城市' }} 还没有查询记录，热点区域会随着使用逐步产生
          </p>
        </div>
        <p class="hint"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M9.5 18h5M10.5 21h3M12 3a5.8 5.8 0 0 0-3.6 10.3c.8.7 1.1 1.4 1.1 2.2v.5h5v-.5c0-.8.3-1.5 1.1-2.2A5.8 5.8 0 0 0 12 3z"/></svg>热门区域与过期时长共同决定下一轮抓取顺序（stale 优先，其次热点）</p>
      </div>
      </div>

      <!-- 数据质量与新鲜度：四维指标 + 14 天真实事件趋势 + 区县明细 -->
      <div id="stats-panel-pro" class="stats-group" role="tabpanel" aria-labelledby="stats-tab-pro" v-show="viewMode === 'pro'">
      <div v-show="viewMode === 'pro'" class="stat-card quality-card" role="region" aria-label="数据质量与新鲜度">
        <h4>数据质量与新鲜度</h4>
        <div v-if="qualityLoading" class="quality-note" role="status" aria-live="polite">正在计算数据质量指标…</div>
        <div v-else-if="qualityError" class="quality-note quality-error" role="alert">
          <span>{{ qualityError }}</span>
          <button class="btn btn-ghost" @click="loadQuality">重试</button>
        </div>
        <template v-else-if="summary">
          <div class="metric-row">
            <div class="metric" title="近 7 天内被成功抓取覆盖过的 POI 记录占比">
              <span>新鲜度分</span><b>{{ pctRatio(summary.freshness_score) }}</b>
            </div>
            <div class="metric" title="关键字段已填充数 / 记录数×字段数，不代表准确率">
              <span>完整率</span><b>{{ pctRatio(summary.completeness) }}</b>
            </div>
            <div class="metric" title="有 POI 记录的期望区县数 / 期望区县数">
              <span>覆盖率</span><b>{{ pctRatio(summary.coverage_ratio) }}</b>
            </div>
            <div class="metric" title="有均价的小区中来源非 user_verified 的占比">
              <span>估算占比</span><b>{{ pctRatio(summary.estimated_price_ratio) }}</b>
            </div>
          </div>
          <div class="trend-box">
            <div class="trend-head">
              <span>近 14 天更新趋势</span>
              <span class="trend-legend"><i class="dot crawl"></i>成功抓取<i class="dot fix"></i>纠错采纳</span>
            </div>
            <svg viewBox="0 0 300 70" class="trend-chart" role="img" aria-label="近 14 天成功抓取与纠错采纳次数折线图">
              <line x1="4" y1="66" x2="296" y2="66" class="trend-axis" />
              <path :d="trendPath.crawls" class="trend-line crawl" />
              <path :d="trendPath.fixes" class="trend-line fix" />
              <circle v-for="(p, i) in trendDots" :key="i" :cx="p.x" :cy="p.y" r="2.4" class="trend-dot" />
            </svg>
            <div class="trend-axis-label"><span class="mono">{{ trendStart }}</span><span class="mono">{{ trendEnd }}</span></div>
          </div>
          <div class="quality-table-wrap">
            <table class="quality-table">
              <thead><tr><th>区县</th><th>记录</th><th>完整率</th><th>最后成功抓取</th><th>状态</th></tr></thead>
              <tbody>
                <tr v-for="d in qualityDistricts" :key="d.district">
                  <td>{{ d.district }}</td>
                  <td class="mono">{{ d.record_count }}</td>
                  <td class="mono">{{ pctRatio(d.completeness) }}</td>
                  <td class="mono">{{ fmtTime(d.last_success_at) }}</td>
                  <td><span class="fresh-tag" :class="d.stale ? 'stale' : 'ok'">{{ freshLabel(d) }}</span></td>
                </tr>
              </tbody>
            </table>
            <p v-if="!qualityDistricts.length" class="empty">暂无 POI 数据，触发抓取后即可查看</p>
          </div>
          <p class="hint">新鲜度分按区县记录数加权，只统计真实数据源；趋势按 data_versions 真实事件逐日分桶，不做插值。下一轮优先：{{ priorityText }}</p>
        </template>
        <p v-else class="empty">数据质量指标暂不可用（需新版后端）</p>
      </div>

      <!-- 业务闭环三数：有留痕 → 有指标 -->
      <div v-show="viewMode === 'pro'" class="stat-card quality-card" role="region" aria-label="业务闭环量化指标">
        <h4>业务闭环量化指标</h4>
        <div v-if="qualityLoading" class="quality-note" role="status" aria-live="polite">正在计算闭环指标…</div>
        <div v-else-if="qualityError" class="quality-note quality-error" role="alert">
          <span>{{ qualityError }}</span>
          <button class="btn btn-ghost" @click="loadQuality">重试</button>
        </div>
        <template v-else-if="loop">
          <div class="metric-row loop-row">
            <div class="metric" title="审核通过数 / 全部提交数（含 pending）">
              <span>纠错采纳率</span><b>{{ pctRatio(loop.corrections.adoption_rate) }}</b>
            </div>
            <div class="metric" title="reviewed_at − created_at，仅统计时间完整的已审核记录">
              <span>平均审核时长</span><b>{{ loop.corrections.avg_review_minutes == null ? '—' : loop.corrections.avg_review_minutes + ' 分' }}</b>
            </div>
            <div class="metric" title="user_verified 小区 / 有均价的小区">
              <span>真实值占比</span><b>{{ pctRatio(loop.data.verified_price_ratio) }}</b>
            </div>
          </div>
          <div class="loop-detail">
            <div><span>纠错提交 / 审核完成</span><b class="mono">{{ loop.corrections.total }} / {{ loop.corrections.approved + loop.corrections.rejected }}</b></div>
            <div><span>查询日志 / 热点区县</span><b class="mono">{{ loop.feedback_loop.query_log_count }} / {{ loop.feedback_loop.hot_district_count }}</b></div>
            <div><span>查询驱动的定向抓取</span><b class="mono">{{ loop.feedback_loop.scheduled_district_crawl_count }} 次</b></div>
            <div><span>数据版本留痕</span><b class="mono">{{ loop.provenance.data_version_count }} 条</b></div>
          </div>
          <!-- S5 口径：纠错表无城市字段，传 city 也仍是全库；其余字段按城市过滤。
               后端 closed_loop_metrics 的 scope / scope_detail 如实分字段标注，
               这里原样展示，不把全库数冒充成当前城市数。 -->
          <p v-if="loop.scope" class="hint">口径：{{ loop.scope }}</p>
          <p class="hint">采纳率 = 通过 / 全部提交；真实值占比指用户核实均价的小区比例，<strong>字段准确率另由真实用户抽样证明</strong>，本页不冒充。定向抓取次数证明查询热点确实改变了下一轮采集区域。</p>
        </template>
        <p v-else class="empty">闭环指标暂不可用（需新版后端）</p>
      </div>

      <!-- 房价数据来源构成 + 实采价格趋势：让「房价从哪来」可量化、可复核 -->
      <div v-show="viewMode === 'pro'" class="stat-card" role="region" aria-label="房价数据来源构成与实采趋势">
        <h4>房价数据来源构成</h4>
        <div v-if="priceMetaLoading" class="state-bar" role="status" aria-live="polite">正在读取房价来源统计…</div>
        <p v-else-if="priceMetaError" class="empty">{{ priceMetaError }}</p>
        <template v-else-if="priceCoverage">
          <div class="chart-sum">
            <span>合计 <b>{{ priceCoverage.total }}</b> 个小区</span>
            <span class="chip">原始采集凭证 {{ priceCoverage.quotes }} 条</span>
            <span class="chip">真实价占比 {{ pctRatio(priceCoverage.real_price_ratio) }}</span>
          </div>
          <div class="bar-chart" role="list" aria-label="房价来源分布">
            <div v-for="b in coverageBars" :key="b.key" class="bar-row" role="listitem">
              <span class="bar-label">{{ b.label }}</span>
              <div class="bar-track"><div class="bar-fill" :style="{ width: b.pct + '%', background: b.color }"></div></div>
              <span class="bar-val" :title="`${b.label}：${b.count} 个小区`">{{ b.count }}<em>{{ b.pct }}%</em></span>
            </div>
          </div>
          <div v-if="priceTrendRows.length" class="quality-table-wrap">
            <table class="quality-table">
              <thead><tr><th>数据期</th><th>样本数</th><th>均价</th><th>最低</th><th>最高</th><th>环比</th></tr></thead>
              <tbody>
                <tr v-for="r in priceTrendRows" :key="r.as_of">
                  <td class="mono">{{ r.as_of }}</td>
                  <td class="mono">{{ r.count }}</td>
                  <td class="mono">{{ (r.avg / 10000).toFixed(2) }} 万</td>
                  <td class="mono">{{ (r.min / 10000).toFixed(2) }} 万</td>
                  <td class="mono">{{ (r.max / 10000).toFixed(2) }} 万</td>
                  <td class="mono">{{ r.mom_pct == null ? '—' : (r.mom_pct > 0 ? '+' : '') + r.mom_pct + '%' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="hint">
            三层优先级：人工核实 &gt; 合规网页实采 &gt; 公开基准预估。实采价来自公开汇总页并逐条留存来源页与数据期，
            是参考均价而非成交价；点列表页价格旁的「实采价」徽章可查看原始凭证。
          </p>
        </template>
        <p v-else class="empty">尚无房价来源统计，到「管理工作台 → 数据采集」触发一次房价采集即可查看</p>
      </div>

      <!-- 数据异常自动巡检：发现问题 → 一键跳列表定位修复的数据治理闭环 -->
      <div v-show="viewMode === 'pro'" class="stat-card quality-card" role="region" aria-label="数据异常自动巡检">
        <h4>数据异常自动巡检</h4>
        <div v-if="anomalyLoading" class="quality-note" role="status" aria-live="polite">正在巡检活跃点位数据质量…</div>
        <div v-else-if="anomalyError" class="quality-note quality-error" role="alert">
          <span>{{ anomalyError }}</span>
          <button class="btn btn-ghost" @click="loadAnomalies">重试</button>
        </div>
        <template v-else-if="anomalies">
          <div class="metric-row">
            <div class="metric" title="经纬度缺失或超出中国大陆范围">
              <span>坐标无效</span><b>{{ anomalies.summary?.invalid_coord ?? 0 }}</b>
            </div>
            <div class="metric" title="地址、电话或核心房产字段缺失">
              <span>缺关键字段</span><b>{{ anomalies.summary?.missing_fields ?? 0 }}</b>
            </div>
            <div class="metric" title="均价超出合理区间">
              <span>异常均价</span><b>{{ anomalies.summary?.abnormal_price ?? 0 }}</b>
            </div>
            <div class="metric" title="同区县、严格同名且距离小于 50 米的疑似重复记录">
              <span>疑似重复</span><b>{{ anomalies.summary?.suspected_duplicate ?? 0 }}</b>
            </div>
          </div>
          <div v-if="anomalies.items?.length" class="anomaly-list">
            <div v-for="a in anomalies.items.slice(0, 8)" :key="`${a.kind}-${a.target_type}-${a.id}`" class="anomaly-row">
              <span class="anom-tag" :class="a.kind">{{ anomalyLabel(a.kind) }}</span>
              <span class="anom-name">{{ a.name || `#${a.id}` }}</span>
              <span class="anom-reason">{{ a.reason }}</span>
              <button
                type="button"
                class="link-btn anom-fix"
                :title="`跳到列表页定位「${a.name}」并修复`"
                @click="jumpFixAnomaly(a)"
              >
                去修复 →
              </button>
            </div>
          </div>
          <p v-else class="hint">当前城市未检出异常记录，数据健康度良好。</p>
        </template>
      </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch, nextTick, onMounted } from 'vue'
import { useCity } from '../composables/useCity.js'
import {
  fetchBankDensity, fetchDistrictSupplyDemand, fetchBlankMicroAreas, fetchPriceDistribution, fetchHotRegions,
  fetchFreshness, fetchClosedLoop, fetchPriceCoverage, fetchPriceTrend, fetchAnomalies,
} from '../api/poi.js'
import {
  pctRatio, fmtTime, freshLabel, topDistricts,
  trendPaths, trendDots as computeTrendDots,
  priorityText as priorityLabel, parsePriceRange,
} from '../utils/qualityFormat.js'
import { describeError } from '../utils/apiError.js'
import { createRequestGate } from '../utils/requestGate.js'

// F6：各路统计请求各自的门闩——快速切城时旧城市响应后到直接丢弃，
// 不再覆盖新城市的数据（ListView/MapView 同款模式）。
const statsGate = createRequestGate()
const qualityGate = createRequestGate()
const priceMetaGate = createRequestGate()
const anomalyGate = createRequestGate()

const { currentCity, currentCityMeta } = useCity()
const cityPriceRef = computed(() => currentCityMeta.value?.price_ref || null)
const viewMode = ref('public') // 'public' = 片区供需洞察 | 'pro' = 数据治理与合规
const modeTabPublic = ref(null)
const modeTabPro = ref(null)

// G14：tablist 方向键漫游（自动激活）：左右键切换视角并把焦点移到新 tab。
function onModeTabKeydown(e) {
  if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return
  e.preventDefault()
  const next = viewMode.value === 'public' ? 'pro' : 'public'
  viewMode.value = next
  nextTick(() => {
    const el = next === 'public' ? modeTabPublic.value : modeTabPro.value
    el?.focus?.()
  })
}
const bankDensity = ref([])
const supplyDemand = ref(null)
const blankAreas = ref(null) // 空白微片区算法推荐（失败时保持 null，不阻塞其他统计）
const priceDist = ref([])
const hotRegions = ref([])
const loading = ref(false)
const error = ref('')
// F6：图表级失败文案（只影响对应图表）。任一主图表失败不再整页清空，
// 旧数据保留、图表下方给重试；五路全失败才亮全局错误条。
const chartErrors = ref({ bankDensity: '', priceDist: '', hotRegions: '', supply: '', blank: '' })

const supplySummary = computed(() => supplyDemand.value?.summary || null)
const supplyRows = computed(() => supplyDemand.value?.items || [])
const topOpportunity = computed(
  () => supplyRows.value.find((r) => r.signal === 'blank' || r.signal === 'underserved') || null,
)

function jumpDistrict(district, type = 'bank') {
  if (!district) return
  window.dispatchEvent(new CustomEvent('poi:goto-list', { detail: { district, type } }))
}

// 算法推荐的空白微片区：飞到网格中心并自动画 1km 圈测算（App 收起抽屉、MapView 执行）。
function jumpToAssess(item) {
  const lng = Number(item?.center?.lng)
  const lat = Number(item?.center?.lat)
  if (!Number.isFinite(lng) || !Number.isFinite(lat)) return
  window.dispatchEvent(new CustomEvent('poi:assess-point', {
    detail: { lng, lat, radius: 1000, source: 'blank-micro-area' },
  }))
}


function jumpPriceRange(label) {
  const { priceMin, priceMax } = parsePriceRange(label)
  window.dispatchEvent(new CustomEvent('poi:goto-list', {
    detail: { type: 'community', district: '', priceMin, priceMax },
  }))
}

// 新指标单独请求、单独三态：旧版后端没有这两个接口时，上面三张图照常可用，
// 不会让整个统计页一起报错（与后端「统计服务不可用时降级」同一思路）。
const freshness = ref(null)
const loop = ref(null)
const qualityLoading = ref(false)
const qualityError = ref('')

// 房价来源构成与实采趋势也是独立请求：旧版后端没有这两个接口时，
// 上面几张图照常可用，不让整个统计页一起报错。
const priceCoverage = ref(null)
const priceTrendRows = ref([])
const priceMetaLoading = ref(false)
const priceMetaError = ref('')

const anomalies = ref(null)
const anomalyLoading = ref(false)
const anomalyError = ref('')

const ANOMALY_LABELS = {
  invalid_coord: '坐标无效',
  missing_fields: '缺字段',
  abnormal_price: '异常均价',
  suspected_duplicate: '疑似重复',
}
function anomalyLabel(kind) {
  return ANOMALY_LABELS[kind] || kind
}

function jumpFixAnomaly(row) {
  window.dispatchEvent(new CustomEvent('poi:goto-list', {
    detail: { type: row.target_type || 'bank', district: '', keyword: row.name || '' },
  }))
}

async function loadAnomalies() {
  const seq = anomalyGate.next()
  anomalyLoading.value = true
  anomalyError.value = ''
  try {
    anomalies.value = await fetchAnomalies(currentCity.value || '深圳', 20)
    if (!anomalyGate.isCurrent(seq)) return
  } catch (e) {
    if (!anomalyGate.isCurrent(seq)) return
    anomalyError.value = '异常巡检加载失败：' + describeError(e)
    anomalies.value = null
  } finally {
    if (anomalyGate.isCurrent(seq)) anomalyLoading.value = false
  }
}

const PRICE_COLORS = {
  user_verified: '#7c5cff', crawled: '#0d9488', estimated: '#e0a33e', none: '#94a3b8',
}
const PRICE_LABELS = {
  user_verified: '人工核实', crawled: '合规实采', estimated: '公开基准预估', none: '尚无均价',
}
const coverageBars = computed(() => {
  const c = priceCoverage.value
  if (!c) return []
  return Object.keys(PRICE_LABELS).map((key) => {
    const count = c.buckets?.[key] || 0
    return {
      key, count, label: PRICE_LABELS[key], color: PRICE_COLORS[key],
      pct: c.total ? Math.round(count / c.total * 100) : 0,
    }
  })
})

async function loadPriceMeta() {
  const seq = priceMetaGate.next()
  priceMetaLoading.value = true
  priceMetaError.value = ''
  try {
    const city = currentCity.value || '深圳'
    const [coverage, trendData] = await Promise.all([
      fetchPriceCoverage(city), fetchPriceTrend(city),
    ])
    if (!priceMetaGate.isCurrent(seq)) return
    priceCoverage.value = coverage
    priceTrendRows.value = trendData.items || []
  } catch (e) {
    if (!priceMetaGate.isCurrent(seq)) return
    priceMetaError.value = '房价来源统计加载失败：' + describeError(e)
    priceCoverage.value = null
    priceTrendRows.value = []
  } finally {
    if (priceMetaGate.isCurrent(seq)) priceMetaLoading.value = false
  }
}

// 专业视角（新鲜度 / 闭环三数 / 房价来源 / 异常巡检）按需懒加载：
// 默认打开「生活洞察」只发 3 个轻量图表请求，切到「数据质量与闭环」才拉取 5 个重聚合接口，
// 首屏并发请求量减少 60%+，页面秒开且不挤占单进程后端。
const proLoaded = ref(false)
function loadProPanels() {
  proLoaded.value = true
  loadQuality()
  loadPriceMeta()
  loadAnomalies()
}

onMounted(() => {
  loadAll()
  if (viewMode.value === 'pro') loadProPanels()
})

watch(viewMode, (mode) => {
  if (mode === 'pro' && !proLoaded.value) loadProPanels()
})

watch(currentCity, () => {
  loadAll()
  if (viewMode.value === 'pro') {
    loadProPanels()
  } else {
    // 切换城市后标记专业面板失效，下次点开专业视角时自动按新城市重拉
    proLoaded.value = false
  }
})

async function loadAll() {
  const seq = statsGate.next()
  loading.value = true
  error.value = ''
  const city = currentCity.value || '深圳'
  // F6：五路各自 .catch(()=>null)——一路 500/超时只让本图降级，
  // 不再像旧 Promise.all 那样整页报错清空其余四张已成功的图。
  const [d1, d2, d3, sd, ba] = await Promise.all([
    fetchBankDensity(city).catch(() => null),
    fetchPriceDistribution(city).catch(() => null),
    fetchHotRegions(city).catch(() => null),
    fetchDistrictSupplyDemand(city).catch(() => null),
    fetchBlankMicroAreas(city).catch(() => null),
  ])
  if (!statsGate.isCurrent(seq)) return // 快速切城：旧城市响应直接丢弃
  // 失败的图保留旧数据（不清空），只记图表级错误；成功的图正常更新。
  chartErrors.value = {
    bankDensity: d1 ? '' : '银行密度加载失败，已保留上次数据',
    priceDist: d2 ? '' : '价格分布加载失败，已保留上次数据',
    hotRegions: d3 ? '' : '热点区域加载失败，已保留上次数据',
    supply: sd ? '' : '供需比加载失败，已保留上次数据',
    blank: ba ? '' : '空白片区推荐加载失败，已保留上次数据',
  }
  if (d1) bankDensity.value = d1.items || []
  if (d2) priceDist.value = d2.items || []
  if (d3) hotRegions.value = d3.items || []
  if (sd) supplyDemand.value = sd
  if (ba) blankAreas.value = ba
  // 五路全失败（且此前无任何数据）才亮全局错误条，给整页重试入口
  if (!d1 && !d2 && !d3 && !sd && !ba
    && !bankDensity.value.length && !priceDist.value.length && !hotRegions.value.length
    && !supplyDemand.value && !blankAreas.value) {
    error.value = '统计数据加载失败：请检查网络后重试'
  }
  loading.value = false
}

// 闭环接口可能因后端版本 / 局部降级少返回子对象。模板里的指标是 v-show 常驻的，
// 少了 corrections 就会在渲染期抛错、整个统计页白屏。这里把缺失分组补成 0 值，
// 保证「指标降级」不会演变成「整页不可用」。
function normalizeLoop(raw) {
  if (!raw || typeof raw !== 'object') return null
  return {
    ...raw,
    corrections: {
      total: 0, approved: 0, rejected: 0, adoption_rate: 0, avg_review_minutes: null,
      ...(raw.corrections || {}),
    },
    data: { verified_price_ratio: 0, ...(raw.data || {}) },
    feedback_loop: {
      query_log_count: 0, hot_district_count: 0, scheduled_district_crawl_count: 0,
      ...(raw.feedback_loop || {}),
    },
    provenance: { data_version_count: 0, ...(raw.provenance || {}) },
  }
}

async function loadQuality() {
  const seq = qualityGate.next()
  qualityLoading.value = true
  qualityError.value = ''
  try {
    const city = currentCity.value || '深圳'
    const [f, c] = await Promise.all([fetchFreshness(city), fetchClosedLoop(city)])
    if (!qualityGate.isCurrent(seq)) return
    freshness.value = f
    loop.value = normalizeLoop(c)
  } catch (e) {
    if (!qualityGate.isCurrent(seq)) return
    qualityError.value = '数据质量指标加载失败：' + describeError(e)
    freshness.value = null
    loop.value = null
  } finally {
    if (qualityGate.isCurrent(seq)) qualityLoading.value = false
  }
}

// ============ 数据质量 / 闭环指标（新增） ============
// 格式化与折线坐标放在无 Vue 依赖的 qualityFormat.js，便于 node:test 直接回归。
const summary = computed(() => freshness.value?.summary || null)
const trend = computed(() => freshness.value?.trend || [])
const qualityDistricts = computed(() => topDistricts(freshness.value))
const priorityText = computed(() => priorityLabel(summary.value))
const trendStart = computed(() => (trend.value[0]?.date || '').slice(5))
const trendEnd = computed(() => (trend.value[trend.value.length - 1]?.date || '').slice(5))
const trendPath = computed(() => trendPaths(trend.value))
const trendDots = computed(() => computeTrendDots(trend.value))

function barWidth(count, arr) {
  const max = Math.max(...arr.map((d) => d.count), 1)
  return `${Math.max((count / max) * 100, 2)}%`
}

// 条长按「本图最高值」归一，轴刻度必须同口径给出绝对数量。
// 旧版轴写死 0/25/50/75/100%，会被读成占总量百分比，与右侧的
// percent()（占总量）互相矛盾：最高项条长 100% 却标着 30%。
function axisTicks(arr) {
  const max = Math.max(...arr.map((d) => d.count), 1)
  return [0, 0.25, 0.5, 0.75, 1].map((f) => String(Math.round(max * f)))
}

// 三个图表的数据结构不同（district / range / district），统一取展示标签
function labelOf(d) {
  return d.district || d.range || ''
}

function total(arr) {
  return arr.reduce((sum, d) => sum + (d.count || 0), 0)
}

function top(arr) {
  if (!arr.length) return { label: '', count: 0 }
  let best = arr[0]
  for (const d of arr) {
    if ((d.count || 0) > (best.count || 0)) best = d
  }
  return { label: labelOf(best), count: best.count || 0 }
}

// 占比用于坐标轴刻度对齐与 tooltip，分母为 0 时按 1 兜底避免 NaN
function percent(count, arr) {
  const sum = total(arr) || 1
  return Math.round(((count || 0) / sum) * 100)
}

// ============ 价格分布环图（手写 SVG，零依赖） ============
// 半径 52 的圆周长；各分段用 stroke-dasharray 画弧，dashoffset 累计偏移。
// 前三/四分位数区间色与热力图同语言（蓝→青→黄→橙→红），低段用中性蓝灰。
const donutC = 2 * Math.PI * 52
const DONUT_COLORS = ['#94a3b8', '#3b82f6', '#0d9488', '#f59e0b', '#dc2626']
const donutSegs = computed(() => {
  const sum = total(priceDist.value)
  if (!sum) return []
  let acc = 0 // 已占弧长，用于下一段的负向偏移
  return priceDist.value.map((d, i) => {
    const frac = (d.count || 0) / sum
    const len = frac * donutC
    const seg = {
      label: d.range,
      count: d.count || 0,
      pct: Math.round(frac * 100),
      color: DONUT_COLORS[i % DONUT_COLORS.length],
      len,
      // dashoffset 越大弧越往逆时针退：-acc 让各段顺次排列
      offset: -acc,
    }
    acc += len
    return seg
  })
})
</script>

<style scoped>
.stats-view { display: flex; flex-direction: column; height: 100%; overflow-y: auto; min-width: 0; }
.state-bar {
  margin-bottom: 16px;
  padding: 10px 14px;
  border-radius: var(--radius-sm);
  font-size: 13px;
  background: var(--surface);
  border: 1px solid var(--border);
  color: var(--t2);
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  word-break: break-word;
}
.state-bar[role="alert"] { border-color: var(--danger); color: var(--danger); }
.btn:disabled { opacity: 0.55; cursor: not-allowed; }
.stats-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 16px; }
/* G14：视角 tabpanel 包裹层——display:contents 让卡片仍是 grid 的直接子项，布局不变 */
.stats-group { display: contents; }
@keyframes cardEnter {
  from { opacity: 0; transform: translateY(6px); }
  to { opacity: 1; transform: translateY(0); }
}
.stat-card {
  background: linear-gradient(180deg, #ffffff 0%, #fbfcfe 100%);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 18px;
  box-shadow: var(--shadow-1);
  min-width: 0;
  animation: cardEnter 0.22s var(--ease-out) both;
  transition: box-shadow 0.18s var(--ease-out), border-color 0.18s var(--ease-out), transform 0.18s var(--ease-out);
}
.stat-card:hover {
  border-color: var(--border-strong);
  box-shadow: var(--shadow-2);
}
/* 卡片标题：左侧信号条 */
.stat-card h4 {
  position: relative;
  font-size: 14px;
  letter-spacing: 0.02em;
  margin-bottom: 14px;
  padding-left: 11px;
}
.stat-card h4::before {
  content: "";
  position: absolute;
  left: 0;
  top: 2px;
  bottom: 2px;
  width: 3px;
  border-radius: 2px;
  background: var(--brand-grad);
}
/* 图表摘要：总量 + 峰值，先给结论再看图形 */
.chart-sum {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--t2);
  margin-bottom: 14px;
}
.chart-sum b {
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  font-size: 15px;
  color: var(--t1);
}
.chart-sum .chip {
  background: var(--surface-muted);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 2px 8px;
  color: var(--t2);
}
.bar-chart { display: flex; flex-direction: column; gap: 10px; }
/* 刻度尺与条形对齐：label 70 + gap 10 ｜ track ｜ gap 10 + val 86 */
.axis {
  display: flex;
  justify-content: space-between;
  margin-left: 80px;
  margin-right: 96px;
  font-size: 10.5px;
  color: var(--t3);
}
/* 热点区每行多一枚 20px 名次徽章 + 10px 间距，刻度尺要一起右移才对齐条形 */
.hot-chart .axis { margin-left: 110px; }
.bar-row {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  padding: 3px 6px;
  margin: 0 -6px;
  border-radius: 8px;
  transition: background 0.14s ease;
}
.bar-row:hover {
  background: rgba(37, 99, 235, 0.045);
}
.bar-label { width: 70px; font-size: 12.5px; color: var(--t2); text-align: right; flex-shrink: 0; word-break: break-word; }
.bar-track {
  flex: 1;
  min-width: 0;
  height: 14px;
  background-color: var(--surface-muted);
  /* 25% 一条淡参考线，读数时有基准 */
  background-image: repeating-linear-gradient(
    to right,
    transparent 0 25%,
    rgba(15, 23, 42, 0.07) 25% calc(25% + 1px)
  );
  border-radius: 7px;
  overflow: hidden;
}
/* 渐变圆角条：银行=品蓝渐变，热点=琥珀渐变 */
.bar-fill {
  height: 100%;
  border-radius: 7px;
  transition: width 0.5s cubic-bezier(0.22, 1, 0.36, 1);
}
.bar-fill.bank {
  background: linear-gradient(90deg, #7aa7ff 0%, var(--brand) 60%, var(--brand-600) 100%);
}
.bar-fill.hot {
  background: linear-gradient(90deg, #fcd34d 0%, var(--series-hot) 70%, #d97706 100%);
}
/* 热点名次徽章：1 金 2 银 3 铜，其余灰 */
.rank-badge {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 11px;
  font-weight: 700;
  flex-shrink: 0;
  color: #fff;
  background: var(--t4);
}
.rank-badge.r1 { background: linear-gradient(135deg, #fbbf24, #d97706); }
.rank-badge.r2 { background: linear-gradient(135deg, #cbd5e1, #94a3b8); }
.rank-badge.r3 { background: linear-gradient(135deg, #d6a06a, #b45309); }
.bar-val {
  width: 86px;
  display: flex;
  justify-content: flex-end;
  align-items: baseline;
  gap: 4px;
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  font-size: 12px;
  color: var(--t2);
  flex-shrink: 0;
}
.bar-val em { font-style: normal; font-size: 10.5px; color: var(--t3); }
.empty { text-align: center; color: var(--t3); padding: 20px; font-size: 13px; }
/* F6：图表级失败提示（只影响本图，旧数据保留）：琥珀底 + 就地重试 */
.chart-error {
  margin: 8px 0 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: rgba(217, 119, 6, 0.1);
  border: 1px solid rgba(217, 119, 6, 0.3);
  color: #92400e;
  font-size: 12px;
}
.chart-error .link-btn {
  color: var(--brand);
  font-weight: 600;
}
.hint { font-size: 12px; color: var(--t3); margin-top: 12px; }
/* 行内小图标 */
.ico { width: 13px; height: 13px; margin-right: 4px; vertical-align: -2px; stroke: var(--t3); fill: none; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }

/* ============ 价格分布环图 ============ */
.donut-wrap {
  display: flex;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
}
.donut-box { position: relative; width: 140px; height: 140px; flex-shrink: 0; }
.donut { width: 100%; height: 100%; transform: rotate(-90deg); /* 12 点方向起步 */ }
.donut-bg { fill: none; stroke: var(--surface-muted); stroke-width: 16; }
.donut-seg {
  fill: none;
  stroke-width: 16;
  transition: stroke-dasharray 0.6s cubic-bezier(0.22, 1, 0.36, 1);
}
.donut-center {
  position: absolute;
  inset: 0;
  display: grid;
  place-content: center;
  text-align: center;
}
.donut-center b { font-size: 20px; color: var(--t1); line-height: 1.1; }
.donut-center span { font-size: 11px; color: var(--t3); }
.donut-legend { flex: 1; min-width: 150px; display: flex; flex-direction: column; gap: 6px; }
.legend-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--t2);
  padding: 3px 4px;
  border-radius: 6px;
}
.legend-row:hover { background: var(--surface-muted); }
.lg-dot { width: 10px; height: 10px; border-radius: 3px; flex-shrink: 0; }
.lg-label { flex: 1; }
.lg-count { color: var(--t1); font-weight: 600; }
.lg-pct { color: var(--t3); width: 36px; text-align: right; }
/* 环图加载骨架 */
.donut-skeleton {
  width: 140px;
  height: 140px;
  border-radius: 50%;
  border: 16px solid var(--surface-muted);
  animation: sk 1.2s ease infinite;
}

/* 加载骨架 */
.skeleton-row .sk-bar {
  display: block;
  border-radius: 6px;
  background: linear-gradient(90deg, var(--surface-muted) 25%, var(--surface-2) 50%, var(--surface-muted) 75%);
  background-size: 200% 100%;
  animation: sk 1.2s ease infinite;
}
.sk-bar.label { width: 70px; height: 12px; flex-shrink: 0; }
.sk-bar.fill { width: 60%; height: 100%; }
.sk-bar.val { width: 36px; height: 12px; flex-shrink: 0; }
@keyframes sk { from { background-position: 200% 0; } to { background-position: -200% 0; } }

/* ============ 数据质量 / 闭环指标卡片 ============ */
.quality-note {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  font-size: 12.5px; color: var(--t3); padding: 12px 2px;
}
.quality-error { color: var(--danger); }
.metric-row {
  display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px; margin-bottom: 16px;
}
.loop-row { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.metric {
  background: linear-gradient(180deg, #ffffff 0%, #f6f9fe 100%);
  border: 1px solid var(--border);
  border-top: 2px solid rgba(37, 99, 235, 0.28);
  border-radius: var(--radius-sm);
  padding: 12px 8px;
  min-height: 76px;
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  text-align: center;
  min-width: 0;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.03);
  transition: transform 0.16s var(--ease-out), box-shadow 0.16s var(--ease-out), border-color 0.16s var(--ease-out);
}
.metric:hover {
  transform: translateY(-1px);
  border-color: var(--border-strong);
  border-top-color: var(--brand);
  box-shadow: var(--shadow-1);
}
.metric span { display: block; font-size: 11px; color: var(--t3); margin-bottom: 5px; white-space: nowrap; }
.metric b {
  display: block; font-family: var(--mono); font-variant-numeric: tabular-nums;
  font-size: 19px; font-weight: 700; color: var(--t1); white-space: nowrap;
}
.trend-box { margin-bottom: 14px; }
.trend-head, .trend-axis-label {
  display: flex; justify-content: space-between; align-items: center;
  font-size: 11.5px; color: var(--t3);
}
.trend-legend { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; }
.trend-legend .dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
.trend-legend .dot.crawl { background: var(--brand); }
.trend-legend .dot.fix { background: var(--series-hot); margin-left: 8px; }
.trend-chart { width: 100%; height: 70px; display: block; }
.trend-axis { stroke: var(--border); stroke-width: 1; }
.trend-line { fill: none; stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
.trend-line.crawl { stroke: var(--brand); }
.trend-line.fix { stroke: var(--series-hot); }
.trend-dot { fill: var(--brand); }
.trend-axis-label { font-size: 10.5px; }
.quality-table-wrap { overflow-x: auto; }
.quality-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.quality-table th {
  text-align: left; font-weight: 500; color: var(--t3);
  padding: 6px; border-bottom: 1px solid var(--border); white-space: nowrap;
}
.quality-table td {
  padding: 7px 6px; border-bottom: 1px solid var(--border);
  color: var(--t2); white-space: nowrap;
}
.quality-table tbody tr:last-child td { border-bottom: none; }
.quality-table tbody tr:hover { background: var(--surface-muted); }
.fresh-tag { font-size: 11px; padding: 2px 7px; border-radius: 9px; white-space: nowrap; }
.fresh-tag.ok { color: var(--success); background: rgba(22, 163, 74, 0.1); }
.fresh-tag.stale { color: var(--series-hot); background: rgba(245, 158, 11, 0.14); }
.loop-detail { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.loop-detail > div {
  display: flex; justify-content: space-between; gap: 8px;
  padding: 8px 10px; border-radius: var(--radius-sm);
  background: var(--surface-muted); font-size: 12px; color: var(--t3);
}
.loop-detail b { color: var(--t1); white-space: nowrap; }

/* 视角切换条 + 大众白话结论卡 + 可点击区县行 */
.mode-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 14px;
  padding: 10px 14px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow-1);
}
.mode-tabs {
  display: inline-flex;
  gap: 4px;
  padding: 3px;
  border-radius: var(--radius-pill);
  background: var(--surface-muted);
  border: 1px solid var(--border);
}
.mode-tab {
  padding: 6px 16px;
  border-radius: var(--radius-pill);
  font-size: 13px;
  font-weight: 500;
  color: var(--t2);
  background: transparent;
  transition: all 0.16s ease;
}
.mode-tab:hover { color: var(--t1); }
.mode-tab.on {
  background: var(--brand-grad);
  color: var(--brand-ink);
  font-weight: 600;
  box-shadow: 0 2px 6px rgba(37, 99, 235, 0.25);
}
.mode-hint {
  font-size: 12px;
  color: var(--t3);
}
.insight-kpis {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  align-items: stretch;
  gap: 12px;
  margin-bottom: 14px;
}
.kpi-card {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  align-items: flex-start;
  gap: 6px;
  min-height: 96px;
  padding: 14px 16px;
  border-radius: var(--radius);
  background: linear-gradient(180deg, #ffffff 0%, #f8fafc 100%);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-1);
  text-align: left;
  animation: cardEnter 0.22s var(--ease-out) both;
  transition: border-color 0.18s var(--ease-out), transform 0.18s var(--ease-out), box-shadow 0.18s var(--ease-out);
}
.kpi-card.clickable { cursor: pointer; }
.kpi-card.clickable:hover {
  border-color: rgba(37, 99, 235, 0.4);
  transform: translateY(-1px);
  box-shadow: 0 6px 16px rgba(37, 99, 235, 0.1);
}
.kpi-label { font-size: 12px; color: var(--t3); font-weight: 500; }
.kpi-val {
  font-size: 20px;
  font-weight: 700;
  color: var(--t1);
  line-height: 1.25;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.02em;
}
.kpi-sub { font-size: 12px; color: var(--brand); }
.bar-row.clickable {
  cursor: pointer;
  border-radius: 6px;
  padding: 3px 6px;
  margin: 0 -6px;
  transition: background 0.14s ease;
}
.bar-row.clickable:hover,
.bar-row.clickable:focus-visible,
.legend-row.clickable:hover,
.legend-row.clickable:focus-visible {
  background: rgba(37, 99, 235, 0.06);
}
.legend-row.clickable {
  cursor: pointer;
  border-radius: 6px;
  padding: 3px 6px;
  margin: 0 -6px;
  transition: background 0.14s ease;
}
.anomaly-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 10px;
}
.anomaly-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 7px 10px;
  border-radius: var(--radius-sm);
  background: var(--surface-muted);
  font-size: 12px;
}
.anom-tag {
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  background: rgba(245, 158, 11, 0.14);
  color: #b45309;
  white-space: nowrap;
}
.anom-tag.invalid_coord,
.anom-tag.abnormal_price {
  background: rgba(220, 38, 38, 0.12);
  color: var(--danger);
}
.anom-name { font-weight: 600; color: var(--t1); }
.anom-reason { color: var(--t3); flex: 1; min-width: 140px; }
.anom-fix {
  background: transparent;
  color: var(--brand);
  font-size: 12px;
  font-weight: 500;
  padding: 0;
  white-space: nowrap;
}
.anom-fix:hover { text-decoration: underline; }
.city-ref-empty {
  width: 100%;
  padding: 14px 16px;
  border-radius: var(--radius-sm);
  background: rgba(13, 148, 136, 0.06);
  border: 1px dashed rgba(13, 148, 136, 0.32);
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.cre-val {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 12.5px;
  color: #0f766e;
}
.cre-val strong {
  font-size: 20px;
  font-weight: 700;
}
.cre-meta {
  font-size: 12px;
  color: var(--t2);
  margin: 0;
}
.cre-meta a {
  color: #0f766e;
  margin-left: 6px;
  text-decoration: underline;
}
.cre-note {
  font-size: 11.5px;
  color: var(--t3);
  margin: 0;
  line-height: 1.5;
}
.supply-table .clickable-row {
  cursor: pointer;
  transition: background 0.14s ease;
}
.supply-table .clickable-row:hover {
  background: rgba(37, 99, 235, 0.05);
}
.sd-tag {
  display: inline-block;
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}
.sd-tag.blank,
.sd-tag.underserved {
  background: rgba(22, 163, 74, 0.14);
  color: #15803d;
}
.sd-tag.saturated {
  background: rgba(217, 119, 6, 0.14);
  color: #b45309;
}
.sd-tag.balanced {
  background: rgba(37, 99, 235, 0.12);
  color: var(--brand);
}
.sd-tag.no_community {
  background: var(--surface-muted);
  color: var(--t3);
}

/* 空白微片区算法推荐卡片 */
.algo-badge {
  display: inline-block;
  margin-left: 6px;
  padding: 1px 7px;
  font-size: 10.5px;
  font-weight: 600;
  color: var(--brand);
  background: rgba(37, 99, 235, 0.1);
  border-radius: 10px;
  vertical-align: middle;
}
.blank-area-list { display: flex; flex-direction: column; gap: 6px; }
.blank-area-item {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 8px 10px;
  text-align: left;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  cursor: pointer;
  transition: border-color .15s, background .15s;
}
.blank-area-item:hover { border-color: var(--brand); background: var(--surface-hover, #f8fafc); }
.blank-area-item:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.ba-rank {
  flex: 0 0 22px;
  height: 22px;
  display: grid;
  place-items: center;
  font-size: 11px;
  font-weight: 700;
  color: #fff;
  background: var(--brand);
  border-radius: 50%;
}
.ba-main { display: flex; flex-direction: column; gap: 2px; flex: 1 1 auto; min-width: 0; }
.ba-main strong { font-size: 12.5px; color: var(--t1); }
.ba-metrics { font-size: 11px; color: var(--t2); }
.ba-noprice { font-style: normal; color: var(--t3); }
.ba-score { flex: 0 0 auto; font-size: 17px; font-weight: 800; color: var(--brand); }
.ba-score small { font-size: 10px; font-weight: 500; color: var(--t2); margin-left: 2px; }

@media (max-width: 768px) {
  .insight-kpis { grid-template-columns: minmax(0, 1fr); }
  /* 窄屏改单列，避免 minmax(320px) 造成横向溢出 */
  .stats-grid { grid-template-columns: minmax(0, 1fr); }
  .bar-label { width: 56px; }
  .axis { margin-left: 66px; margin-right: 96px; }
  /* 窄屏：徽章 20 + gap 10 + 标签 48 + gap 10 = 88 */
  .hot-chart .axis { margin-left: 88px; }
  .rank-badge + .bar-label { width: 48px; }
  .stat-card { padding: 14px; }
  .metric-row, .loop-row { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .metric b { font-size: 16px; }
  .loop-detail { grid-template-columns: minmax(0, 1fr); }
}

@media (prefers-reduced-motion: reduce) {
  .stat-card,
  .kpi-card {
    animation: none;
  }
}
</style>
