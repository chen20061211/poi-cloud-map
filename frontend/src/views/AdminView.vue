<template>
  <!-- 注意：.admin-view 自己就是滚动容器（overflow-y: auto；App 的 .drawer-body 只负责定高），
       所以粘性分区导航必须放在它内部，滚动监听的 root 也得用这个元素，不能用 window。 -->
  <div ref="scrollRoot" class="admin-view">
    <!-- 分区导航：8 个功能区原来一页纵向堆叠，用户要一路往下滚才能找到入口。
         这里用粘性 chips 做「目录」，点击平滑跳转、滚动时高亮当前区。 -->
    <nav class="admin-toc" aria-label="运营页分区导航">
      <button
        v-for="s in sections"
        :key="s.key"
        type="button"
        class="toc-chip"
        :class="{ on: activeSection === s.key }"
        :aria-current="activeSection === s.key ? 'true' : undefined"
        :title="`跳到「${s.title}」`"
        @click="scrollToSection(s.key)"
      >
        {{ s.label }}
      </button>
    </nav>

    <!-- 管理令牌：仅本次会话（sessionStorage），公网启用 ADMIN_TOKEN 后填写 -->
    <div class="panel" data-section="token">
      <h4>管理令牌（仅本次会话）</h4>
      <div class="token-controls">
        <input
          v-model="adminTokenInput"
          type="password"
          class="inp"
          autocomplete="off"
          placeholder="输入 ADMIN_TOKEN"
          aria-label="管理令牌"
          @keyup.enter="saveAdminToken"
        />
        <button class="btn btn-primary" :disabled="!adminTokenInput.trim()" title="保存到本次会话" @click="saveAdminToken">保存</button>
      </div>
      <p class="hint">
        公网部署启用 ADMIN_TOKEN 后，在此填写令牌，抓取 / 审核等写操作才会附带 X-Admin-Token 请求头。
        <strong>这不是唯一入口</strong>：授权失败时页面底部会自动弹出引导条，也可以直接在那里填写并保存，
        保存后本页会自动重新加载管理数据，不用手动刷新。
      </p>
      <p class="hint">令牌只保存在<strong>当前标签页</strong>（sessionStorage），不写入 localStorage，关闭标签页即失效。</p>
      <p v-if="!adminTokenInput.trim()" class="hint note">
        未填写令牌时，采集 / 编辑 / 导入等写操作会被后端拒绝（这是 fail-closed 的安全默认值，不是系统故障）。
      </p>
      <p v-if="tokenSaved" class="hint ok">已保存，当前会话生效。</p>
    </div>

    <!-- 数据采集控制台：来源可配置 / 手动与自动触发 / 过程与内容可见 -->
    <div class="panel" data-section="crawl">
      <h4>数据采集控制台</h4>
      <div class="crawl-controls">
        <select v-model="selectedSource" class="inp sel" aria-label="数据源" @change="onSourceChange">
          <option v-for="s in sources" :key="s.key" :value="s.key" :disabled="!s.available">
            {{ s.label }}{{ s.available ? '' : '（不可用）' }}{{ s.default ? ' · 默认' : '' }}
          </option>
        </select>
        <select v-model="crawlCategory" class="inp sel" aria-label="抓取类别">
          <option value="bank">银行网点</option>
          <option value="community">住宅小区</option>
        </select>
        <button
          class="btn btn-primary"
          :disabled="crawling || polling || !activeSource || !activeSource.available"
          :title="crawling || polling ? '任务进行中，请稍候' : '按下方配置手动触发一次抓取'"
          @click="doCrawl"
        >
          {{ crawling ? '启动中…' : polling ? '抓取中…' : '手动触发抓取' }}
        </button>
        <button class="btn btn-ghost" :disabled="scheduleLoading" title="切换定时自动抓取（60 秒内生效，重启不丢失）" @click="toggleSchedule">
          {{ scheduleLoading ? '切换中…' : scheduleEnabled ? '关闭自动抓取' : '开启自动抓取' }}
        </button>
      </div>
      <p class="hint">
        触发方式：<strong>{{ scheduleEnabled ? '自动抓取已开启' : '自动抓取已关闭' }}</strong>
        · 每 {{ scheduleIntervalHours }} 小时按数据新鲜度与查询热点定向增量重抓（周期可在下方「全局采集配置」里改，改完下一轮即生效）；也可随时手动触发。{{ scheduleNote }}
      </p>

      <!-- 当前数据源说明 + 逐条合规护栏，直接回应「数据从哪来、抓取是否合规」 -->
      <div v-if="activeSource" class="source-card">
        <div class="source-head">
          <span class="source-kind">{{ kindText(activeSource.kind) }}</span>
          <span class="source-name">{{ activeSource.label }}</span>
          <span v-if="activeSource.requires_key" class="source-tag">需配置 Key</span>
          <span v-if="!activeSource.available" class="source-tag warn">当前不可用</span>
        </div>
        <p class="source-desc">{{ activeSource.description }}</p>
        <details class="source-compliance">
          <summary>合规护栏（{{ activeSource.compliance.length }} 条，点击展开）</summary>
          <ul><li v-for="(c, i) in activeSource.compliance" :key="i">{{ c }}</li></ul>
        </details>
      </div>

      <!-- 抓取内容配置：逐项可改，全部写入任务 config_json 供核对 -->
      <div class="crawl-config">
        <label class="cfg-item"><span>城市</span><input v-model="crawlCity" class="inp" placeholder="默认 深圳" aria-label="城市" /></label>
        <label class="cfg-item"><span>区县</span><input v-model="crawlDistrict" class="inp" placeholder="留空 = 全市" aria-label="区县" /></label>
        <label class="cfg-item"><span>关键词</span><input v-model="crawlKeyword" class="inp" placeholder="留空 = 按类别全量" aria-label="关键词" /></label>
        <label class="cfg-item"><span>最大页数</span><input v-model.number="maxPages" type="number" min="1" max="100" class="inp" aria-label="最大页数" /></label>
        <label class="cfg-item"><span>页间间隔 (ms)</span><input v-model.number="intervalMs" type="number" min="500" max="60000" step="500" class="inp" aria-label="页间间隔" /></label>
        <label class="cfg-item cfg-wide"><span>目标页面 URL（分号分隔；留空使用内置离线演示镜像）</span><input v-model="crawlTargets" class="inp" placeholder="留空 = 随仓库分发的离线镜像，无需外网" aria-label="目标页面" /></label>
      </div>
      <p class="hint">合规旋钮只能调得更保守：实际间隔取 robots.txt 的 Crawl-delay 与服务端下限的较大者，页数与体积均有上限，禁止暴力抓取。</p>

      <!-- 全局采集配置（落库 · 热更新）：改完下一次抓取 / 下一轮定时调度即生效 -->
      <div class="global-cfg">
        <div class="gc-head">
          <h5>全局采集配置（落库 · 热更新）</h5>
          <span v-if="cfgUpdatedAt" class="gc-stamp">上次更新 {{ fmtStamp(cfgUpdatedAt) }}</span>
          <button class="btn btn-ghost" :disabled="cfgLoading" title="重新从服务端读取当前生效值" @click="loadCrawlConfig">
            {{ cfgLoading ? '读取中…' : '重新读取' }}
          </button>
          <button class="btn btn-primary" :disabled="cfgSaving || !cfgFieldKeys.length" title="写入数据库，下一次抓取即生效，无需重启容器" @click="saveCrawlConfig">
            {{ cfgSaving ? '保存中…' : '保存并生效' }}
          </button>
        </div>
        <p class="hint">
          这些是<strong>全站生效</strong>的护栏与周期，写入数据库后<strong>下一次抓取 / 下一轮定时调度立即生效</strong>，不需要重启容器。
          接口只能把护栏调得<strong>更保守</strong>：白名单只能收窄，间隔只能更慢，页数 / 体积 / 超时只能更小。
        </p>
        <div v-if="cfgFieldKeys.length" class="crawl-config">
          <label v-for="key in cfgFieldKeys" :key="key" class="cfg-item" :class="{ 'cfg-wide': cfgFields[key].type === 'str' }">
            <span>{{ cfgFields[key].label }}<template v-if="cfgFields[key].unit">（{{ cfgFields[key].unit }}）</template></span>
            <input
              v-model="cfgDraft[key]"
              :type="cfgFields[key].type === 'str' ? 'text' : 'number'"
              :step="cfgFields[key].type === 'float' ? 'any' : 1"
              :min="cfgFields[key].min != null ? cfgFields[key].min : undefined"
              :max="cfgFields[key].max != null ? cfgFields[key].max : undefined"
              class="inp"
              :aria-label="cfgFields[key].label"
              :title="cfgFields[key].description || ''"
            />
          </label>
        </div>
        <p v-else-if="!cfgLoading" class="state-line empty">配置字段加载失败或为空，可用「重新读取」重试。</p>
        <ul v-if="cfgRejected.length" class="gc-rejected" role="alert">
          <li v-for="(item, i) in cfgRejected" :key="i"><strong>{{ item.key }}</strong>：{{ item.reason }}</li>
        </ul>
        <details v-if="cfgLockCount" class="source-compliance">
          <summary>部署级锁定项（{{ cfgLockCount }} 项，只能在 .env 改并重启）</summary>
          <ul><li v-for="lock in cfgLocks" :key="lock.key"><strong>{{ lock.key }}</strong>：{{ lock.reason }}</li></ul>
        </details>
      </div>

      <!-- 过程与内容（进度 / 抓取明细 / 日志 / 停止 / 重跑）已搬到右侧浮层抽屉，
           采集面板高度保持稳定：跑一次任务不会再把下面的审核、版本区整体顶下去。 -->
      <p v-if="activeTask" class="hint drawer-entry">
        最近查看：任务 #{{ activeTask.id }}（{{ statusText(activeTask.status) }}）
        <button type="button" class="link-btn" @click="openTaskDrawer(activeTask.id, $event)">重新打开详情抽屉</button>
      </p>
      <div v-if="crawlProgress" class="progress-bar" role="status" aria-live="polite">
        <span class="spinner"></span> {{ crawlProgress }}
      </div>

      <!-- 抓取任务历史：来源徽章 + 运行中迷你进度，点击可查看过程 -->
      <div class="task-list" v-if="tasks.length" role="list" aria-label="抓取任务历史">
        <div v-for="t in tasks" :key="t.id" class="task-row clickable" role="listitem"
             tabindex="0"
             :aria-label="`任务 #${t.id}，${statusText(t.status)}，点击查看进度、抓取内容与合规日志`"
             title="点击查看该任务的进度、抓取内容与合规日志"
             @click="openTaskDrawer(t.id, $event)"
             @keydown.enter.prevent="openTaskDrawer(t.id, $event)"
             @keydown.space.prevent="openTaskDrawer(t.id, $event)">
          <span class="t-cat">{{ t.category === 'bank' ? '银行' : '小区' }}</span>
          <span class="t-status" :class="t.status">{{ statusText(t.status) }}</span>
          <span class="t-source" :class="t.source">{{ t.source_label || t.source }}</span>
          <span v-if="t.status === 'running'" class="t-mini-track"><i :style="{ width: (t.progress || 0) + '%' }"></i></span>
          <span class="t-count">新增 {{ t.new_count }} / 共 {{ t.total_count }}</span>
          <span class="t-time">{{ fmtTime(t.created_at) }}</span>
          <span v-if="t.status === 'failed' && t.error" class="t-error" :title="t.error">{{ t.error }}</span>
          <button v-if="t.status === 'failed'" class="btn btn-ghost t-retry"
                  :disabled="retryingTaskId === t.id" :title="`用原配置重跑任务 ${t.id}`"
                  @click.stop="retryTask(t)">
            {{ retryingTaskId === t.id ? '重跑中…' : '重跑' }}
          </button>
          <button v-if="isCancellable(t)" class="btn btn-ghost t-cancel"
                  :disabled="cancellingId === t.id" title="协作式停止该任务，已入库数据保留"
                  @click.stop="cancelTask(t)">
            {{ cancellingId === t.id ? '停止中…' : '停止' }}
          </button>
        </div>
      </div>
      <p v-if="tasksLoading" class="state-line" role="status">正在加载任务记录…</p>
      <div v-else-if="tasksError" class="state-line err" role="alert">
        <span>{{ tasksError }}</span>
        <button class="btn btn-ghost" title="重新加载任务列表" @click="loadTasks">重试</button>
      </div>
      <p v-else-if="!tasks.length" class="state-line empty">
        还没有采集任务，点上方「手动触发抓取」开始一次；跑起来后点任务行就能看过程与抓取内容。
      </p>
    </div>

    <!-- 房价采集：独立链路（公开汇总页合规爬虫 + 原始凭证 + 三层优先级） -->
    <!-- data-section 用属性透传挂在组件根节点（PriceCrawlPanel 单根 .panel）上，
         分区导航才能定位到它；不额外包一层 div，避免多一层盒模型影响布局。 -->
    <PriceCrawlPanel data-section="price" />

    <!-- 新增 POI：用户发现系统里没有的银行/小区，提交后进审核队列；
         审核通过会自动按该名称重新抓取，把真实坐标与字段补进来 -->
    <div class="panel" data-section="new">
      <h4>新增 POI 申请</h4>
      <div class="new-controls">
        <select v-model="newType" class="inp sel" aria-label="新增类别">
          <option value="new_bank">新增银行</option>
          <option value="new_community">新增小区</option>
        </select>
        <input
          v-model="newName"
          class="inp"
          maxlength="200"
          placeholder="输入银行或小区名称，如「招商银行科技园支行」"
          aria-label="名称"
          @keyup.enter="doSubmitNew"
        />
        <button
          class="btn btn-primary"
          :disabled="newSubmitting || !newName.trim()"
          title="提交后进入审核队列"
          @click="doSubmitNew"
        >
          {{ newSubmitting ? '提交中…' : '提交申请' }}
        </button>
      </div>
      <input
        v-model="newNote"
        class="inp full"
        maxlength="500"
        placeholder="补充说明（可选）：地址、所属区县等，便于审核判断"
        aria-label="补充说明"
      />
      <p class="hint">提交后进入审核队列，审核通过会按该名称自动重新抓取，用合规采集补全真实坐标与字段。若已掌握完整信息，也可到「列表查询」页用「＋ 人工录入」直接建档，两种方式都会逐字段留痕、标注数据来源。</p>
    </div>

    <!-- 审核队列 -->
    <div class="panel" data-section="review">
      <h4>纠错审核队列</h4>
      <div class="correction-list" role="list" aria-label="纠错审核队列">
        <div v-for="c in corrections" :key="c.id" class="correction-item" role="listitem">
          <div class="corr-main">
            <!-- 新增 POI：直接写「新增申请：名称」；已有纠错：字段名 + 旧值 → 新值 -->
            <template v-if="isNewPoi(c.target_type)">
              <span class="corr-name">新增申请：{{ c.poi_name || c.new_value || '（新POI）' }}</span>
              <span class="corr-field">{{ targetText(c.target_type) }}</span>
            </template>
            <template v-else>
              <span class="corr-name">{{ c.poi_name || '（新POI）' }}</span>
              <span class="corr-field">{{ targetText(c.target_type) }}</span>
              <span class="corr-field">{{ fieldText(c.field) }}</span>
              <span class="corr-old">{{ c.old_value || '（空）' }}</span>
              <span class="corr-arrow">→</span>
              <span class="corr-new">{{ c.new_value }}</span>
            </template>
          </div>
          <p class="corr-note" v-if="c.note">{{ c.note }}</p>

          <!-- AI 审核建议：后端返回 ai_suggestion，有值才显示；来源由返回文本自带 -->
          <div v-if="c.ai_suggestion" class="ai-suggestion">
            <span class="ai-label">AI 审核建议</span>
            <span class="ai-text">{{ c.ai_suggestion }}</span>
          </div>

          <div class="corr-actions">
            <template v-if="c.status === 'pending'">
              <button class="btn ok" :disabled="reviewingId === c.id" title="通过该纠错" @click="review(c.id, true)">通过</button>
              <button class="btn reject" :disabled="reviewingId === c.id" title="拒绝该纠错" @click="review(c.id, false)">拒绝</button>
              <!-- 审核按钮旁显示当前状态 -->
              <span class="corr-status-text">当前状态：{{ statusText(c.status) }}</span>
            </template>
            <span v-else class="corr-status" :class="c.status">{{ statusText(c.status) }}</span>
          </div>
        </div>
        <!-- 审核队列：加载 / 错误 / 空 -->
        <p v-if="corrLoading" class="state-line" role="status">正在加载审核队列…</p>
        <div v-else-if="corrError" class="state-line err" role="alert">
          <span>{{ corrError }}</span>
          <button class="btn btn-ghost" title="重新加载审核队列" @click="loadCorrections">重试</button>
        </div>
        <p v-else-if="!corrections.length" class="state-line empty">
          审核队列是空的：用户提交的纠错或「新增 POI 申请」会排到这里，通过后系统会按名称重新采集补齐字段。
        </p>
      </div>
    </div>

    <!-- 数据版本记录：每次抓取 / 纠错对主表的影响条数，闭环可追溯 -->
    <div class="panel" data-section="version">
      <h4>数据版本记录</h4>
      <div class="version-list" v-if="versions.length" role="list" aria-label="数据版本记录">
        <div v-for="v in versions" :key="v.id" class="version-row" role="listitem">
          <span class="v-src" :class="v.source">{{ sourceText(v.source) }}</span>
          <span class="v-cat">{{ categoryText(v.category) }}</span>
          <span class="v-count">{{ v.record_count }} 条</span>
          <span class="v-time">{{ fmtTime(v.created_at) }}</span>
        </div>
      </div>
      <p v-if="verLoading" class="state-line" role="status">正在加载版本记录…</p>
      <div v-else-if="verError" class="state-line err" role="alert">
        <span>{{ verError }}</span>
        <button class="btn btn-ghost" title="重新加载版本记录" @click="loadVersions">重试</button>
      </div>
      <p v-else-if="!versions.length" class="state-line empty">
        暂无版本记录：完成一次采集、审核或人工编辑后，这里会记下「哪次操作改了多少条」。
      </p>
    </div>

    <!-- 人工录入 / 直接编辑的字段级变更审计：回答「谁在什么时候把哪个字段从什么改成什么」 -->
    <div class="panel" data-section="edits">
      <div class="panel-title-row">
        <h4>人工录入 / 直接编辑记录</h4>
        <div class="panel-title-actions">
          <button class="btn btn-ghost" :disabled="exportingEdits" title="导出字段级变更审计 CSV（含操作者与改前改后）" @click="exportEdits">
            {{ exportingEdits ? '导出中…' : '导出变更记录 CSV' }}
          </button>
          <button class="btn btn-ghost" :disabled="editLoading" title="重新加载变更记录" @click="loadEdits">刷新</button>
        </div>
      </div>
      <p class="hint">「列表查询」页的每条记录都可人工录入或直接编辑。这里按时间倒序列出逐字段改动（改前 → 改后）、操作者与说明；合规采集的原始价格凭证另见「房价采集」控制台。</p>
      <div class="edit-log" v-if="editLogs.length" role="list" aria-label="人工录入与编辑记录">
        <div v-for="e in editLogs" :key="e.id" class="edit-row" role="listitem">
          <div class="edit-row-head">
            <span class="e-action" :class="e.action">{{ e.action === 'create' ? '人工录入' : '直接编辑' }}</span>
            <span class="e-type">{{ e.target_type === 'bank' ? '银行网点' : '小区' }}</span>
            <span class="e-name">{{ e.poi_name }}</span>
            <span class="e-actor">{{ e.actor || 'admin' }}</span>
            <span class="v-time">{{ fmtTime(e.created_at) }}</span>
          </div>
          <div class="e-changes">
            <span v-for="(c, i) in e.changes" :key="i" class="e-change">
              {{ c.label }}：<em>{{ c.old == null || c.old === '' ? '空' : c.old }}</em> → <b>{{ c.new == null || c.new === '' ? '空' : c.new }}</b>
            </span>
          </div>
          <p v-if="e.reason" class="e-reason">说明：{{ e.reason }}</p>
        </div>
      </div>
      <p v-if="editLoading" class="state-line" role="status">正在加载变更记录…</p>
      <div v-else-if="editError" class="state-line err" role="alert">
        <span>{{ editError }}</span>
        <button class="btn btn-ghost" title="重新加载变更记录" @click="loadEdits">重试</button>
      </div>
      <p v-else-if="!editLogs.length" class="state-line empty">暂无人工录入 / 编辑记录，可到「列表查询」页试一次</p>
    </div>

    <!-- 已停用记录：公共查询只显示有效行，这里补上管理端的反向视图。
         停用不删行，历史审计与房价凭证都还在，恢复后数据原样回到列表和地图。 -->
    <div class="panel" data-section="inactive">
      <div class="panel-title-row">
        <h4>已停用记录（可恢复）</h4>
        <button class="btn btn-ghost" :disabled="inactiveLoading" title="重新加载已停用记录" @click="loadInactive">刷新</button>
      </div>
      <p class="hint">在「列表查询」编辑抽屉里点「停用此记录」后，该行不再出现在列表 / 地图 / 统计与导出中，但不会被删除；这里可逐条恢复，避免停用后记录失联。</p>
      <div v-if="inactiveRows.length" class="inactive-list" role="list" aria-label="已停用记录">
        <div v-for="row in inactiveRows" :key="`${row.target_type}-${row.id}`" class="inactive-row" role="listitem">
          <span class="i-type">{{ row.target_type === 'bank' ? '银行网点' : '小区' }}</span>
          <span class="i-name">{{ row.name }}</span>
          <span class="i-district">{{ row.district || '—' }}</span>
          <span class="v-time">{{ fmtTime(row.updated_at) }}</span>
          <button class="btn btn-ghost" :disabled="restoringId === row.target_type + '-' + row.id"
                  :title="`恢复「${row.name}」到列表与地图`" @click="restore(row)">
            {{ restoringId === row.target_type + '-' + row.id ? '恢复中…' : '恢复' }}
          </button>
        </div>
      </div>
      <p v-if="inactiveLoading" class="state-line" role="status">正在加载已停用记录…</p>
      <div v-else-if="inactiveError" class="state-line err" role="alert">
        <span>{{ inactiveError }}</span>
        <button class="btn btn-ghost" title="重新加载已停用记录" @click="loadInactive">重试</button>
      </div>
      <p v-else-if="!inactiveRows.length" class="state-line empty">
        暂无已停用记录：在「列表查询」编辑抽屉里点「停用此记录」后，可在这里逐条恢复。
      </p>
    </div>

    <!-- 抓取任务详情抽屉：Teleport 到 body 的右侧浮层，带 data-overlay 走地图遮挡护栏。
         进度 / 停止 / 抓取内容明细 / 日志 / 重跑都由它承载，运营页主体不再被顶长。 -->
    <TaskDetailDrawer
      :open="drawerOpen"
      :task="activeTask"
      :loading="taskDetailLoading"
      :error="taskDetailError"
      :items="taskItems"
      :logs="taskLogs"
      :config="taskConfig"
      :cancellable="!!activeTask && isCancellable(activeTask)"
      :cancelling="!!activeTask && cancellingId === activeTask.id"
      :retrying="!!activeTask && retryingTaskId === activeTask.id"
      :items-rows="itemsRows"
      :items-total="itemsTotal"
      :items-page="itemsPage"
      :items-page-count="itemsPageCount"
      :items-loading="itemsLoading"
      :items-error="itemsError"
      :items-action="itemsAction"
      :items-page-no="itemsPageNo"
      @close="closeTaskDrawer"
      @reload="reloadTaskDetail"
      @cancel="cancelTask"
      @retry="retryTask"
      @load-items="loadItems"
      @toggle-items="onItemsToggle"
      @update:items-action="itemsAction = $event"
      @update:items-page-no="itemsPageNo = $event"
    />
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { describeError } from '../utils/apiError.js'
import {
  ADMIN_SECTIONS, pickActiveSection, isScrolledToBottom,
} from '../utils/adminSections.js'
import { useToast } from '../composables/useToast.js'
// 任务详情抽屉独立成组件：Teleport / 焦点陷阱 / 滚动锁都是「浮层」自己的职责，
// 留在 AdminView 里会让本来就很长的运营页更难读，也容易和地图遮挡护栏打架。
import TaskDetailDrawer from '../components/TaskDetailDrawer.vue'
import PriceCrawlPanel from './PriceCrawlPanel.vue'
import {
  triggerCrawl, listCrawlTasks, listCrawlSources, getCrawlTask,
  getCrawlSchedule, setCrawlSchedule,
  fetchCorrections, reviewCorrection, submitCorrection,
  fetchDataVersions, setAdminToken, getAdminToken, fetchEdits,
  retryCrawlTask, fetchInactive, setPoiActive, downloadEditsCsv,
  getCrawlConfig, updateCrawlConfig, cancelCrawlTask, getCrawlItems,
  clearAdminAuthNotice,
} from '../api/poi.js'

const crawlCategory = ref('bank')
// 采集配置：数据源、范围、页数、间隔、目标页面，全部随任务写入 config_json
const sources = ref([])
const selectedSource = ref('web')
const crawlCity = ref('')
const crawlDistrict = ref('')
const crawlKeyword = ref('')
const maxPages = ref(20)
const intervalMs = ref(1000)
const crawlTargets = ref('')
const scheduleEnabled = ref(false)
const scheduleLoading = ref(false)
const scheduleNote = ref('')
// 调度周期（小时）：来自 GET /poi/crawl/schedule，随全局配置热更新变化
const scheduleIntervalHours = ref(6)
// 全局采集配置（落库热更新）：fields 是服务端下发的字段元信息，前端不抄规则
const cfgFields = ref({})
const cfgDraft = ref({})
const cfgLocks = ref([])
const cfgRejected = ref([])
const cfgUpdatedAt = ref('')
const cfgLoading = ref(false)
const cfgSaving = ref(false)
const cfgFieldKeys = computed(() => Object.keys(cfgFields.value || {}))
const cfgLockCount = computed(() => cfgLocks.value.length)
const activeSource = computed(() => sources.value.find((s) => s.key === selectedSource.value) || null)
// 当前任务的实时详情：进度、当前步骤、抓到的 POI 名称、逐页合规日志、配置
const activeTask = ref(null)
const taskItems = ref([])
const taskLogs = ref([])
const taskConfig = ref(null)

const crawling = ref(false)
const polling = ref(false)
const crawlProgress = ref('')
const activeTaskId = ref(null) // 本次手动触发的任务 id，来自 /poi/crawl 响应
const tasks = ref([])
const tasksLoading = ref(false)
const tasksError = ref('')
const corrections = ref([])
const corrLoading = ref(false)
const corrError = ref('')
const reviewingId = ref(null)

// ============ 统一提示 ============
// 原先这里自带一套 toast（ref + 4 秒定时器 + 模板顶部 .toast 节点 + 一段 CSS）。
// 删掉的理由：同一类失败在列表页/运营页停留时间与样式都不一样，用户学不会，
// 而且 .toast 是 fixed 浮层，还要额外挂 data-overlay 才不压白地图。现在统一由
// App 挂载的 ToastHost 渲染，这里只负责「发一条消息」。
const {
  success: toastSuccess, error: toastError, warning: toastWarning, info: toastInfo,
} = useToast()

// 保留同名薄包装：页面里有三十多处 showToast('success', ...) 调用，
// 保持签名不变可以把改动收敛到「谁来渲染」这一件事上，降低回归风险。
const TOAST_SENDERS = {
  success: toastSuccess, error: toastError, warning: toastWarning, info: toastInfo,
}
function showToast(type, text) {
  const send = TOAST_SENDERS[type] || toastInfo
  send(text)
}

// ============ 分区导航 ============
// 滚动容器是 .admin-view 自己（overflow-y: auto），不是 window：App 的
// .drawer-body 只负责 flex 定高 + overflow: hidden，真正的滚动发生在运营页内部。
const sections = ADMIN_SECTIONS
const scrollRoot = ref(null)
const activeSection = ref(ADMIN_SECTIONS[0].key)
let sectionObserver = null
let syncRaf = 0
// 视线上沿放在粘性导航下方，否则区块上沿刚滚到容器顶部时高亮会慢一拍
const TOC_LINE = 52

// ============ 任务详情抽屉 ============
const drawerOpen = ref(false)
const taskDetailLoading = ref(false)
const taskDetailError = ref('')

// 新增 POI 表单
const newType = ref('new_bank')
const newName = ref('')
const newNote = ref('')
const newSubmitting = ref(false)

// 数据版本记录
const versions = ref([])
const verLoading = ref(false)
const verError = ref('')

// 人工录入 / 直接编辑的字段级变更审计
const editLogs = ref([])
const editLoading = ref(false)
const editError = ref('')
const exportingEdits = ref(false)
// 失败任务重跑 / 已停用记录恢复
const retryingTaskId = ref(null)
const inactiveRows = ref([])
const inactiveLoading = ref(false)

// 协作式停止：同时只允许一个在飞的取消请求，避免连点
const cancellingId = ref(null)
const CANCELLABLE = new Set(['pending', 'running'])
function isCancellable(task) {
  return !!task && CANCELLABLE.has(task.status) && !task.cancel_requested
}

// 抓取内容明细（crawl_items）：按需懒加载，切换任务时重置
const itemsRows = ref([])
const itemsTotal = ref(0)
const itemsPage = ref(1)
const itemsPageSize = 10
const itemsAction = ref('')
const itemsPageNo = ref(null)
const itemsLoading = ref(false)
const itemsError = ref('')
const itemsPageCount = computed(() => Math.max(1, Math.ceil(itemsTotal.value / itemsPageSize)))

function resetItems() {
  itemsRows.value = []
  itemsTotal.value = 0
  itemsPage.value = 1
  itemsAction.value = ''
  itemsPageNo.value = null
  itemsError.value = ''
}

async function loadItems(page = 1) {
  const id = activeTask.value && activeTask.value.id
  if (!id) return
  itemsLoading.value = true
  itemsError.value = ''
  try {
    const params = { page, page_size: itemsPageSize }
    if (itemsAction.value) params.action = itemsAction.value
    if (itemsPageNo.value !== null && itemsPageNo.value !== '' && !Number.isNaN(itemsPageNo.value)) {
      params.page_no = itemsPageNo.value
    }
    const res = await getCrawlItems(id, params)
    itemsRows.value = res.items || []
    itemsTotal.value = res.total || 0
    itemsPage.value = res.page || page
  } catch (e) {
    itemsError.value = adminErrText(e, '抓取明细读取失败')
  } finally {
    itemsLoading.value = false
  }
}

// details 展开时才请求，避免每次轮询都打一次明细接口
function onItemsToggle(event) {
  if (event.target.open && !itemsRows.value.length) loadItems(1)
}

async function cancelTask(task) {
  if (!isCancellable(task) || cancellingId.value != null) return
  cancellingId.value = task.id
  try {
    await cancelCrawlTask(task.id, '运营页手动停止')
    showToast('success', `已请求停止任务 ${task.id}：下一页前收尾，已入库数据保留不回滚`)
    // 取消接口只回 {task_id,status:"cancelling"}，不能当成任务详情覆盖 activeTask；
    // 先本地打标让按钮立即置灰，再拉一次真实详情（轮询会继续跟进到 cancelled）。
    if (activeTask.value && activeTask.value.id === task.id) {
      activeTask.value = { ...activeTask.value, cancel_requested: true }
      try {
        applyTaskDetail(await getCrawlTask(task.id))
      } catch { /* 详情由后续轮询刷新 */ }
    }
    await loadTasks()
    // 右上角进度胶囊据此立刻知道「有过任务变更」，不必等下一个 15s 周期
    window.dispatchEvent(new CustomEvent('poi:crawl-changed'))
  } catch (e) {
    showToast('error', adminErrText(e, '停止采集失败'))
  } finally {
    cancellingId.value = null
  }
}
const inactiveError = ref('')
const restoringId = ref(null)

// 管理令牌（仅本次会话）：sessionStorage，不写入 localStorage 的新键
const adminTokenInput = ref(getAdminToken() || '')
const tokenSaved = ref(!!getAdminToken())

const POLL_INTERVAL = 2000 // 轮询间隔 2s：网页爬虫逐页可见，官方 API 源也要跟得住
const POLL_MAX = 40 // 最多轮询 40 次（约 80s），覆盖多关键词 / 多区县抓取
let pollTimer = null
let pollCount = 0
let pollGeneration = 0 // 每轮轮询的自增代号，卸载 / 重启时让旧回调失效
let destroyed = false // 组件是否已卸载

onMounted(() => {
  loadSources()
  loadSchedule()
  loadCrawlConfig()
  loadTasks()
  loadCorrections()
  loadVersions()
  loadEdits()
  loadInactive()
  setupSectionSpy()
  // 底部引导条里保存令牌后，本页要立刻按新令牌重拉管理数据，
  // 否则用户看到的仍是上次 401 留下的「加载失败」，会以为令牌无效。
  window.addEventListener('poi:admin-token-saved', onAdminTokenSaved)
})

onBeforeUnmount(() => {
  // 标记销毁并递增代号：避免卸载后定时器 / 在途 await 把轮询「复活」
  destroyed = true
  pollGeneration++
  stopPolling()
  teardownSectionSpy()
  window.removeEventListener('poi:admin-token-saved', onAdminTokenSaved)
})

// ============ 分区导航：滚动定位与高亮 ============
// 锚点用 data-section 找，而不是 id：PriceCrawlPanel 的锚点是靠属性透传挂在
// 子组件根节点上的，data-* 比 id 更不容易和子组件/第三方库的 id 撞车。
function sectionEl(key) {
  const root = scrollRoot.value
  return root ? root.querySelector(`[data-section="${key}"]`) : null
}

// 把每个锚点相对滚动容器顶部的偏移量量出来，交给纯函数判定当前区。
// 用相对偏移而不是视口坐标：容器本身也在随抽屉动画移动。
function measureSections() {
  const root = scrollRoot.value
  if (!root) return []
  const rootTop = root.getBoundingClientRect().top
  const entries = []
  for (const s of ADMIN_SECTIONS) {
    const el = sectionEl(s.key)
    if (!el) continue
    const rect = el.getBoundingClientRect()
    entries.push({ key: s.key, top: rect.top - rootTop, bottom: rect.bottom - rootTop })
  }
  return entries
}

function syncActiveSection() {
  const root = scrollRoot.value
  if (!root) return
  const atBottom = isScrolledToBottom(root.scrollTop, root.clientHeight, root.scrollHeight)
  const next = pickActiveSection(measureSections(), TOC_LINE, { atBottom })
  if (next && next !== activeSection.value) activeSection.value = next
}

function scheduleSync() {
  if (syncRaf) return
  // rAF 合并：IntersectionObserver 与 scroll 可能在同一帧里各触发一次
  syncRaf = requestAnimationFrame(() => {
    syncRaf = 0
    syncActiveSection()
  })
}

function setupSectionSpy() {
  teardownSectionSpy()
  const root = scrollRoot.value
  if (!root) return
  // 用 IntersectionObserver 当触发源：只在容器顶部一条窄带内的区块进出时回调，
  // 正好对应「当前区切换」的时刻；判定逻辑仍走纯函数，便于单测。
  if (typeof IntersectionObserver !== 'undefined') {
    sectionObserver = new IntersectionObserver(scheduleSync, {
      root,
      rootMargin: `-${TOC_LINE}px 0px -88% 0px`,
      threshold: 0,
    })
    for (const s of ADMIN_SECTIONS) {
      const el = sectionEl(s.key)
      if (el) sectionObserver.observe(el)
    }
  }
  // scroll 兜底：末区比视口矮时它上沿永远进不了窄带，只有滚到底才该高亮它
  root.addEventListener('scroll', scheduleSync, { passive: true })
  syncActiveSection()
}

function teardownSectionSpy() {
  if (sectionObserver) {
    sectionObserver.disconnect()
    sectionObserver = null
  }
  if (syncRaf) {
    cancelAnimationFrame(syncRaf)
    syncRaf = 0
  }
  if (scrollRoot.value) scrollRoot.value.removeEventListener('scroll', scheduleSync)
}

function scrollToSection(key) {
  const el = sectionEl(key)
  if (!el) return
  // 粘性导航会盖住区块上沿，偏移量由 CSS 的 scroll-margin-top 统一处理
  const reduce = typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  el.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' })
  // 立即高亮，不用等平滑滚动结束（否则点击后有一瞬间「点了没反应」）
  activeSection.value = key
}

// 三态鉴权下的错误翻译：直接把 axios 的英文消息贴给用户，管理端看不懂
// 也不知道去哪补令牌；401/503 明确指向「管理令牌」这一处可操作的位置。
function adminErrText(e, prefix) {
  const st = e?.response?.status
  if (st === 401) return `${prefix}：管理令牌无效，请在下方「管理令牌」输入正确的值`
  if (st === 503) return `${prefix}：服务端未配置审核令牌（ADMIN_TOKEN），管理接口已按 fail-closed 禁用`
  return `${prefix}：${describeError(e)}`
}

// ============ 采集控制台：数据源 / 自动开关 / 任务详情 ============
async function loadSources() {
  try {
    const res = await listCrawlSources()
    sources.value = res.items || []
    if (res.default) selectedSource.value = res.default
  } catch (e) {
    showToast('error', '数据源清单加载失败：' + describeError(e))
  }
}

async function loadSchedule() {
  try {
    const res = await getCrawlSchedule()
    scheduleEnabled.value = !!res.enabled
    scheduleNote.value = res.note ? String(res.note) : ''
    if (res.interval_hours != null) scheduleIntervalHours.value = res.interval_hours
  } catch {
    // 开关读取失败不影响其它面板，保留默认「关闭」显示即可
    scheduleNote.value = ''
  }
}

async function toggleSchedule() {
  if (scheduleLoading.value) return
  scheduleLoading.value = true
  try {
    const res = await setCrawlSchedule(!scheduleEnabled.value)
    scheduleEnabled.value = !!res.enabled
    showToast('success', scheduleEnabled.value ? '定时自动抓取已开启' : '定时自动抓取已关闭')
  } catch (e) {
    showToast('error', adminErrText(e, '自动抓取开关设置失败'))
  } finally {
    scheduleLoading.value = false
  }
}

function onSourceChange() {
  if (selectedSource.value !== 'web' && crawlTargets.value.trim()) {
    showToast('info', '目标页面 URL 仅对网页爬虫源生效，已保留但不会下发')
  }
}

// ============ 全局采集配置（落库热更新）============
// 字段、上下界、单位全部来自服务端 /poi/crawl/config 的 fields，
// 前端只负责渲染与回填；真正的校验仍在后端，非法项会在 rejected 里说明原因。
function fmtStamp(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? String(iso) : d.toLocaleString()
}

async function loadCrawlConfig() {
  if (cfgLoading.value) return
  cfgLoading.value = true
  try {
    const res = await getCrawlConfig()
    cfgFields.value = res.fields || {}
    const next = {}
    for (const key of Object.keys(cfgFields.value)) {
      next[key] = (res.config && res.config[key] != null) ? res.config[key] : ''
    }
    cfgDraft.value = next
    cfgLocks.value = Object.entries(res.deploy_locks || {}).map(([key, reason]) => ({ key, reason }))
    cfgUpdatedAt.value = res.updated_at || ''
    cfgRejected.value = []
  } catch (e) {
    showToast('error', '全局配置读取失败：' + describeError(e))
  } finally {
    cfgLoading.value = false
  }
}

async function saveCrawlConfig() {
  if (cfgSaving.value) return
  cfgSaving.value = true
  cfgRejected.value = []
  try {
    // 数值项按字段类型转型：空字符串不提交（留空 = 不改），避免把 '' 写成 0
    const payload = {}
    for (const key of cfgFieldKeys.value) {
      const meta = cfgFields.value[key]
      const raw = cfgDraft.value[key]
      if (raw === '' || raw == null) continue
      payload[key] = meta.type === 'str' ? String(raw) : Number(raw)
    }
    const res = await updateCrawlConfig(payload)
    cfgRejected.value = res.rejected || []
    const next = {}
    for (const key of Object.keys(cfgFields.value)) {
      next[key] = (res.config && res.config[key] != null) ? res.config[key] : ''
    }
    cfgDraft.value = next
    cfgUpdatedAt.value = res.updated_at || ''
    if (cfgRejected.value.length) {
      showToast('error', `${cfgRejected.value.length} 项未生效（原因见下方红色清单），其余已保存并生效`)
    } else {
      showToast('success', '全局配置已保存，下一次抓取 / 下一轮调度即生效（无需重启）')
    }
    // 周期与护栏可能已变，顺手刷新调度显示
    loadSchedule()
  } catch (e) {
    showToast('error', adminErrText(e, '全局配置保存失败'))
  } finally {
    cfgSaving.value = false
  }
}

function applyTaskDetail(d) {
  const prevId = activeTask.value && activeTask.value.id
  activeTask.value = d
  taskItems.value = d.items || []
  taskLogs.value = d.logs || []
  taskConfig.value = d.config || null
  // 详情一到就收起抽屉里的「正在读取…」，失败文案也一并清掉
  taskDetailLoading.value = false
  taskDetailError.value = ''
  // 换任务才清空明细；轮询同一任务时保留用户正在看的筛选与页码
  if (prevId !== d.id) resetItems()
}

// 点击历史任务：先开抽屉（立刻有反馈），再拉详情填进去。
// 详情接口慢或失败时，用户看到的是「正在读取…/失败原因」，而不是点了没反应。
async function openTaskDrawer(id, event) {
  // 记录触发元素，关闭抽屉时把焦点还回去（键盘用户不会丢失位置）。
  // 抽屉组件也会在打开瞬间兜底记录 document.activeElement。
  if (event && event.currentTarget && typeof event.currentTarget.focus === 'function') {
    event.currentTarget.focus({ preventScroll: true })
  }
  drawerOpen.value = true
  activeTaskId.value = id
  // 换任务时先把旧详情清掉，避免抽屉里短暂显示上一个任务的数据
  if (!activeTask.value || activeTask.value.id !== id) {
    activeTask.value = null
    taskItems.value = []
    taskLogs.value = []
    taskConfig.value = null
    resetItems()
  }
  await loadTaskDetail(id)
}

// 详情加载抽成独立函数：抽屉里的「重试」与「保存令牌后自动刷新」都复用它
async function loadTaskDetail(id) {
  if (id == null) return
  taskDetailLoading.value = true
  taskDetailError.value = ''
  try {
    applyTaskDetail(await getCrawlTask(id))
  } catch (e) {
    taskDetailError.value = adminErrText(e, '任务详情加载失败')
  } finally {
    taskDetailLoading.value = false
  }
}

function reloadTaskDetail() {
  loadTaskDetail(activeTaskId.value)
}

function closeTaskDrawer() {
  drawerOpen.value = false
}

function kindText(k) {
  return {
    official_api: '官方 API', web_crawler: '网页爬虫',
    fixture: '离线 Fixture', manual: '人工录入',
  }[k] || k
}

async function loadTasks() {
  tasksLoading.value = true
  tasksError.value = ''
  try {
    const res = await listCrawlTasks()
    tasks.value = res.items || []
  } catch (e) {
    tasksError.value = adminErrText(e, '任务列表加载失败')
  } finally {
    tasksLoading.value = false
  }
}

async function loadCorrections() {
  corrLoading.value = true
  corrError.value = ''
  try {
    // 只取待审项，避免旧已审记录挤掉待审项（审核队列里非待审无需显示）
    const res = await fetchCorrections('pending')
    corrections.value = res.items || []
  } catch (e) {
    corrError.value = adminErrText(e, '审核队列加载失败')
  } finally {
    corrLoading.value = false
  }
}

async function doCrawl() {
  if (crawling.value || polling.value) return
  crawling.value = true
  crawlProgress.value = ''
  activeTask.value = null
  taskItems.value = []
  taskLogs.value = []
  taskConfig.value = null
  const params = {
    category: crawlCategory.value,
    source: selectedSource.value,
    city: crawlCity.value.trim() || undefined,
    district: crawlDistrict.value.trim() || undefined,
    keyword: crawlKeyword.value.trim() || undefined,
    max_pages: Number(maxPages.value) || 20,
    interval_ms: Number(intervalMs.value) || 1000,
    // targets 只对网页爬虫源有意义，其他源不下发，避免后端 400
    targets: selectedSource.value === 'web' ? (crawlTargets.value.trim() || undefined) : undefined,
  }
  try {
    const res = await triggerCrawl(params)
    // 后端返回 { task_id, status }：记住本次任务，轮询按 id 精确查找，不取列表第一项
    activeTaskId.value = res?.task_id ?? res?.id ?? null
    showToast('success', '抓取任务已启动，右侧抽屉会实时显示进度与抓取内容')
    await loadTasks() // 立即拉一次，拿到最新任务
    // 触发即开抽屉：过程要「看得见」，不用用户再点一次任务行
    drawerOpen.value = true
    taskDetailLoading.value = true
    taskDetailError.value = ''
    // 通知右上角全局进度胶囊立刻刷新（它按 poi:crawl-changed 事件拉一次任务列表）
    window.dispatchEvent(new CustomEvent('poi:crawl-changed'))
    startPolling() // 启动轻量轮询跟踪进度
  } catch (e) {
    showToast('error', adminErrText(e, '抓取启动失败，请检查配置或管理令牌'))
  } finally {
    crawling.value = false
  }
}

// 启动轮询：每 2s 拉一次「任务详情 + 历史列表」，最多 40 次或任务结束
function startPolling() {
  stopPolling()
  pollGeneration++ // 新的一轮：让上一轮在途回调立即失效
  polling.value = true
  pollCount = 0
  crawlProgress.value = '抓取进行中，正在同步任务状态…'
  pollTimer = setTimeout(pollOnce, POLL_INTERVAL)
}

function stopPolling() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

// 卸载 / 重启轮询后，旧代号或已销毁的回调一律不再继续
function pollStale(gen) {
  return destroyed || gen !== pollGeneration
}

async function pollOnce() {
  const gen = pollGeneration
  if (pollStale(gen)) return // await 前校验
  try {
    const id = activeTaskId.value
    // 详情给出真实进度 / 当前步骤 / 抓到的内容 / 合规日志；列表用于刷新历史
    const [detail, list] = await Promise.all([
      id ? getCrawlTask(id) : Promise.resolve(null),
      listCrawlTasks(),
    ])
    if (pollStale(gen)) return // await 后校验
    tasks.value = list.items || []
    if (detail) applyTaskDetail(detail)
    // 按本次触发的任务 id 精确查找，不取列表第一项（列表里还有历史任务）
    const status = detail?.status
    if (status && status !== 'running' && status !== 'pending') {
      finishPolling(status)
      return
    }
    pollCount += 1
    crawlProgress.value = `抓取进行中… ${detail?.current_step || ''}（${detail?.progress || 0}%，已同步 ${pollCount}/${POLL_MAX} 次）`
    if (pollCount >= POLL_MAX) {
      finishPolling('running', true)
      return
    }
    if (pollStale(gen)) return // 再次 setTimeout 前校验
    pollTimer = setTimeout(pollOnce, POLL_INTERVAL)
  } catch (e) {
    if (pollStale(gen)) return
    finishPolling('', false, '任务状态同步失败：' + describeError(e))
  }
}

function finishPolling(status, timeout = false, errMsg = '') {
  stopPolling()
  polling.value = false
  crawlProgress.value = ''
  if (errMsg) showToast('error', errMsg)
  else if (timeout) showToast('info', '任务仍在运行，可在任务列表继续查看进度')
  else if (status === 'done') showToast('success', '抓取任务已完成')
  else if (status === 'failed') showToast('error', '抓取任务执行失败，请查看任务列表')
}

async function loadVersions() {
  verLoading.value = true
  verError.value = ''
  try {
    const res = await fetchDataVersions(20)
    versions.value = res.items || []
  } catch (e) {
    // 失败与「暂无版本记录」区分开，不要把失败伪装成空数据
    verError.value = adminErrText(e, '版本记录加载失败')
    versions.value = []
  } finally {
    verLoading.value = false
  }
}

// 字段级变更审计：与「数据版本记录」互补——那条只给影响条数，
// 这条给出具体字段的改前 / 改后，是「每条信息可编辑」的可见证据。
async function loadEdits() {
  editLoading.value = true
  editError.value = ''
  try {
    const res = await fetchEdits({ limit: 20 })
    editLogs.value = res.items || []
  } catch (e) {
    editError.value = adminErrText(e, '变更记录加载失败')
    editLogs.value = []
  } finally {
    editLoading.value = false
  }
}

// 失败 / 中断任务：直接复用后端保存的 config_json 重跑，不用手填一遍参数
async function retryTask(t) {
  if (retryingTaskId.value != null) return
  retryingTaskId.value = t.id
  try {
    const res = await retryCrawlTask(t.id)
    showToast('success', `已按原配置重跑任务 ${t.id}，新任务号 ${res.task_id}`)
    await loadTasks()
    window.dispatchEvent(new CustomEvent('poi:crawl-changed'))
  } catch (e) {
    showToast('error', adminErrText(e, '重跑失败'))
  } finally {
    retryingTaskId.value = null
  }
}

// 变更审计导出：管理端只读，用 blob 下载保证请求带上 X-Admin-Token
async function exportEdits() {
  if (exportingEdits.value) return
  exportingEdits.value = true
  try {
    await downloadEditsCsv({})
    showToast('success', '字段级变更记录 CSV 已导出')
  } catch (e) {
    showToast('error', adminErrText(e, '导出失败'))
  } finally {
    exportingEdits.value = false
  }
}

async function loadInactive() {
  inactiveLoading.value = true
  inactiveError.value = ''
  try {
    const res = await fetchInactive({ limit: 100 })
    inactiveRows.value = res.items || []
  } catch (e) {
    inactiveError.value = adminErrText(e, '已停用记录加载失败')
    inactiveRows.value = []
  } finally {
    inactiveLoading.value = false
  }
}

async function restore(row) {
  const key = `${row.target_type}-${row.id}`
  if (restoringId.value != null) return
  restoringId.value = key
  try {
    await setPoiActive(row.target_type, row.id, true, '运营页恢复', row.revision)
    showToast('success', `已恢复「${row.name}」，列表与地图已同步`)
    await Promise.all([loadInactive(), loadEdits(), loadVersions()])
  } catch (e) {
    showToast('error', adminErrText(e, '恢复失败'))
  } finally {
    restoringId.value = null
  }
}

// 提交「新增 POI」：进入审核队列，审核通过后由后端触发重新抓取
async function doSubmitNew() {
  const name = newName.value.trim()
  if (!name || newSubmitting.value) return
  newSubmitting.value = true
  try {
    await submitCorrection({
      target_type: newType.value,
      poi_name: name,
      new_value: name,
      note: newNote.value.trim(),
    })
    showToast('success', '申请已提交，等待审核')
    newName.value = ''
    newNote.value = ''
    await loadCorrections()
  } catch (e) {
    showToast('error', '提交失败：' + describeError(e, '请稍后重试'))
  } finally {
    newSubmitting.value = false
  }
}

async function review(id, approve) {
  if (reviewingId.value !== null) return
  reviewingId.value = id
  try {
    await reviewCorrection(id, approve)
    showToast('success', approve ? '已通过该纠错' : '已拒绝该纠错')
    await loadCorrections()
    await loadVersions() // 审核会写 data_versions，同步刷新留痕
  } catch (e) {
    // 后端 401 / 校验失败会在 detail 里给出可读原因，优先展示
    showToast('error', '审核操作失败：' + describeError(e, '请稍后重试'))
  } finally {
    reviewingId.value = null
  }
}

function statusText(s) {
  return { pending: '待审核', running: '抓取中', done: '已完成', failed: '失败', approved: '已通过', rejected: '已拒绝' }[s] || s
}

// 审核队列里区分「纠错已有 POI」与「申请新增 POI」两类来源
function targetText(t) {
  return { bank: '纠错', community: '纠错', new_bank: '新增银行', new_community: '新增小区' }[t] || t
}

// 是否为「申请新增 POI」类（而非对已有 POI 的纠错）
function isNewPoi(t) {
  return t === 'new_bank' || t === 'new_community'
}

// 纠错字段中文名，便于审核队列展示「字段名 + 旧值 → 新值」
function fieldText(f) {
  return {
    name: '名称', address: '地址', phone: '电话',
    business_hours: '营业时间', avg_price: '均价',
    built_year: '建成年代', property_fee: '物业费',
  }[f] || f || '字段'
}

// 管理令牌保存到 sessionStorage（仅本次会话），不写 localStorage 的新键
function saveAdminToken() {
  const t = adminTokenInput.value.trim()
  setAdminToken(t)
  tokenSaved.value = !!t
  if (t) {
    // 手动填的是「同一份授权」的另一条路径：填完就把底部引导条收起，
    // 否则引导条会一直挂着，看起来像「保存了也没用」。
    clearAdminAuthNotice()
  }
  showToast(t ? 'success' : 'info', t ? '管理令牌已保存到本次会话' : '已清除管理令牌')
  // 立刻按新令牌重拉管理端只读接口（任务 / 审核 / 版本 / 停用 / 变更 / 采集配置）：
  // 若只保存不重载，用户填完令牌看到的仍是上次 401 留下的「加载失败」，会以为令牌无效。
  refreshAdminData()
}

// 令牌保存后的统一重拉：手动保存与底部引导条保存都走这里，行为保持一致
function refreshAdminData() {
  loadTasks()
  loadCorrections()
  loadVersions()
  loadInactive()
  loadEdits()
  loadCrawlConfig()
  loadSchedule()
}

// 底部 TokenBanner 保存成功会广播 poi:admin-token-saved（模块级事件，不依赖状态管理）
function onAdminTokenSaved() {
  adminTokenInput.value = getAdminToken() || ''
  tokenSaved.value = !!adminTokenInput.value
  refreshAdminData()
  // 抽屉正开着且上次详情加载失败（多半是 401）：换了令牌立刻重试，不用手动关掉再点开
  if (drawerOpen.value && taskDetailError.value) reloadTaskDetail()
}

function sourceText(s) {
  return { amap: '高德抓取', user_correction: '用户纠错', estimated: '公开数据校准', manual: '手工录入' }[s] || s
}

function categoryText(c) {
  return { bank: '银行', community: '小区', new_bank: '新增银行', new_community: '新增小区' }[c] || c || '—'
}

// 后端返回带 Z 的 UTC 时间，这里转成浏览器本地时区再显示，
// 避免管理端时间比实际慢 8 小时（此前直接截字符串，等于显示 UTC）。
function fmtTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return String(iso).slice(5, 16)
  const p = (n) => String(n).padStart(2, '0')
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}
</script>

<style scoped>
.admin-view { display: flex; flex-direction: column; gap: 16px; overflow-y: auto; min-width: 0; }

/* 定位锚点：scrollIntoView 时给粘性导航留出高度，否则区块标题会被导航条盖住。
   用 :deep() 是因为「房价」区的锚点挂在 PriceCrawlPanel 的根节点上（属性透传），
   它带的是子组件自己的 scope id。 */
.admin-view :deep([data-section]) { scroll-margin-top: 58px; }

/* 粘性分区导航：横向 chips，窄屏可横向滚动而不是换行挤压内容。
   sticky 生效的前提是它就在滚动容器（.admin-view）内部，且祖先没有 overflow: hidden。 */
.admin-toc {
  position: sticky;
  top: 0;
  z-index: 8;
  /* 关键：设置 overflow 后 flex 项的自动最小尺寸会变成 0，导航会被同列的
     长面板挤扁（chips 只露出下半截）。明确不参与收缩。 */
  flex: 0 0 auto;
  display: flex;
  gap: 6px;
  padding: 8px;
  overflow-x: auto;
  overflow-y: hidden;
  scrollbar-width: none;
  background: rgba(255, 255, 255, 0.96);
  backdrop-filter: blur(8px) saturate(120%);
  border: 1px solid var(--border);
  border-radius: var(--radius-pill);
  box-shadow: var(--shadow-1);
}
.admin-toc::-webkit-scrollbar { display: none; }

.toc-chip {
  flex: 0 0 auto;
  /* 32px 以上：鼠标 / 触屏都好点，键盘聚焦轮廓也有足够空间 */
  min-height: 32px;
  padding: 0 14px;
  border: 1px solid transparent;
  border-radius: var(--radius-pill);
  background: transparent;
  color: var(--t2);
  font-size: 12.5px;
  white-space: nowrap;
  transition: background 0.16s ease, color 0.16s ease, border-color 0.16s ease;
}
.toc-chip:hover { background: var(--brand-50); color: var(--brand); }
.toc-chip.on {
  background: var(--brand-grad);
  color: var(--brand-ink);
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(37, 99, 235, 0.35);
}
/* 键盘可见焦点：chips 是导航入口，必须能看清「现在停在哪个分区」 */
.toc-chip:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.panel {
  background: var(--surface-grad, var(--surface));
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 18px;
  box-shadow: var(--shadow-1);
  max-width: 100%;
  transition: box-shadow 0.18s ease;
}
.panel:hover { box-shadow: var(--shadow-2); }
/* 面板标题：左侧信号条，统一四个功能区的标题语言 */
.panel h4 {
  position: relative;
  font-size: 14px;
  letter-spacing: 0.02em;
  margin-bottom: 14px;
  padding-left: 10px;
}
.panel h4::before {
  content: "";
  position: absolute;
  left: 0;
  top: 2px;
  bottom: 2px;
  width: 3px;
  border-radius: 2px;
  background: var(--brand-grad, var(--brand));
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.08);
}
.crawl-controls { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }

/* 采集控制台：数据源卡片与合规护栏 */
.source-card {
  margin-top: 12px; padding: 12px 14px;
  border: 1px solid var(--border); border-radius: var(--radius-sm);
  background: var(--surface);
}
.source-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.source-kind { padding: 2px 9px; border-radius: 999px; font-size: 11px; background: var(--brand-50); color: var(--brand); }
.source-name { font-weight: 600; font-size: 13px; }
.source-tag { padding: 2px 8px; border-radius: 999px; font-size: 11px; background: var(--surface-2); color: var(--t3); }
.source-tag.warn { background: rgba(220, 38, 38, 0.12); color: var(--danger); }
.source-desc { margin: 8px 0 0; font-size: 12px; color: var(--t2); line-height: 1.65; }
.source-compliance { margin-top: 8px; font-size: 12px; color: var(--t2); }
.source-compliance summary { cursor: pointer; color: var(--brand); }
.source-compliance ul { margin: 6px 0 0; padding-left: 18px; line-height: 1.7; }

/* 抓取内容配置 */
.crawl-config { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-top: 12px; }
.cfg-item { display: flex; flex-direction: column; gap: 5px; font-size: 11.5px; color: var(--t3); min-width: 0; }
.cfg-item .inp { width: 100%; box-sizing: border-box; }
.cfg-wide { grid-column: 1 / -1; }

/* 全局采集配置：落库热更新面板（与「本次任务配置」区分开，避免混淆） */
.global-cfg {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px dashed var(--border);
}
.gc-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.gc-head h5 { margin: 0; font-size: 12.5px; font-weight: 600; color: var(--t2); }
.gc-stamp { font-size: 11px; color: var(--t3); }
.gc-head .btn { margin-left: auto; }
.gc-head .btn + .btn { margin-left: 0; }
.gc-rejected {
  margin: 10px 0 0; padding: 9px 12px; list-style: none;
  border: 1px solid var(--danger-border, #e6b7b7); border-radius: var(--radius-sm);
  background: var(--danger-bg, #fdf2f2); color: var(--danger, #b3261e);
  font-size: 12px; display: flex; flex-direction: column; gap: 4px;
}

/* 实时进度 / 抓取内容 / 日志的样式已随详情块搬进 TaskDetailDrawer.vue，
   这里只保留采集面板自己的进度提示条。 */

/* 任务历史：数据来源徽章 + 运行中迷你进度 */
.t-source { padding: 2px 9px; border-radius: 999px; font-size: 11px; background: var(--brand-50); color: var(--brand); }
.t-source.web { background: rgba(13, 148, 136, 0.12); color: #0d9488; }
.t-source.seed { background: rgba(124, 58, 237, 0.12); color: #7c3aed; }
.t-source.manual { background: var(--accent-50); color: var(--warning); }
.task-row.clickable { cursor: pointer; }
.t-mini-track { width: 60px; height: 5px; border-radius: 999px; background: var(--surface-2); overflow: hidden; }
.t-mini-track i { display: block; height: 100%; background: var(--brand); }

.new-controls { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.new-controls .inp { flex: 1; min-width: 220px; }
.token-controls { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.token-controls .inp { flex: 1; min-width: 220px; }
.inp.full { width: 100%; margin-top: 10px; box-sizing: border-box; }
.inp {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 13px;
  background: var(--surface);
  box-shadow: inset 0 1px 2px rgba(15, 23, 42, 0.04);
  color: var(--t1);
  min-width: 0;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.inp:focus {
  border-color: var(--brand);
  box-shadow: var(--ring, 0 0 0 3px rgba(37, 99, 235, 0.12));
}
.hint { font-size: 12px; color: var(--t3); margin-top: 10px; }
.hint.ok { color: var(--success); }
/* 「未填令牌会被拒绝」只是温和提示，不用错误红，避免像故障 */
.hint.note {
  color: var(--t2);
  background: var(--surface-muted);
  border-left: 2px solid var(--border-strong);
  border-radius: var(--radius-xs);
  padding: 7px 10px;
}
/* 最近查看的任务入口：一行提示 + 文字按钮，不重新撑高面板 */
.drawer-entry { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.drawer-entry .link-btn { min-height: 32px; }

/* 抓取进度 */
.progress-bar {
  margin-top: 12px;
  padding: 9px 12px;
  background: var(--brand-50);
  color: var(--brand);
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  display: flex;
  align-items: center;
  gap: 8px;
  word-break: break-word;
}
.spinner {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  border: 2px solid var(--brand-100);
  border-top-color: var(--brand);
  animation: spin 0.8s linear infinite;
  flex-shrink: 0;
}
@keyframes spin { to { transform: rotate(360deg); } }

.task-list { margin-top: 14px; display: flex; flex-direction: column; gap: 8px; }
.task-row {
  display: flex; align-items: center; gap: 12px;
  padding: 10px 12px; background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-sm);
  font-size: 12.5px; flex-wrap: wrap;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6);
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.task-row:hover { border-color: var(--border-strong); box-shadow: var(--shadow-1); }
/* 任务行改成可 Tab 聚焦（tabindex=0）后，必须有可见焦点环，否则键盘用户不知道停在哪 */
.task-row:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.t-cat { font-weight: 600; }
.t-status { padding: 2px 9px; border-radius: 999px; font-size: 11px; }
.t-status.done { background: rgba(22, 163, 74, 0.12); color: var(--success); }
.t-status.running { background: var(--brand-50); color: var(--brand); }
.t-status.failed { background: rgba(220, 38, 38, 0.12); color: var(--danger); }
.t-status.pending { background: var(--accent-50); color: var(--warning); }
.t-seed { padding: 2px 9px; border-radius: 999px; font-size: 11px; font-family: var(--mono); background: rgba(124, 58, 237, 0.12); color: #7c3aed; }
.t-count { color: var(--t2); font-family: var(--mono); font-variant-numeric: tabular-nums; }
.t-time { margin-left: auto; color: var(--t3); font-family: var(--mono); font-variant-numeric: tabular-nums; }
.t-error { flex-basis: 100%; font-size: 11.5px; color: var(--danger); word-break: break-word; }

/* 下拉选择框 */
.inp.sel { min-width: 120px; cursor: pointer; }

/* 数据版本记录 */
.version-list { display: flex; flex-direction: column; gap: 8px; }
.version-row {
  display: flex; align-items: center; gap: 12px;
  padding: 10px 12px; background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-sm);
  font-size: 12.5px; flex-wrap: wrap;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6);
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.version-row:hover { border-color: var(--border-strong); box-shadow: var(--shadow-1); }
.v-src {
  padding: 2px 9px; border-radius: 999px; font-size: 11px;
  background: var(--brand-50); color: var(--brand);
}
.v-src.user_correction { background: var(--accent-50); color: var(--warning); }
.v-src.estimated { background: var(--surface-2); color: var(--t3); }
.v-cat { font-weight: 600; }
.v-count { color: var(--t2); font-family: var(--mono); font-variant-numeric: tabular-nums; }
.v-time { margin-left: auto; color: var(--t3); font-family: var(--mono); font-variant-numeric: tabular-nums; }

/* 人工录入 / 直接编辑的字段级变更审计 */
.panel-title-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.panel-title-row h4 { margin-bottom: 0; }
.panel-title-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.t-retry { padding: 3px 10px; font-size: 11px; margin-left: auto; }
.inactive-list { display: flex; flex-direction: column; gap: 8px; margin-top: 12px; }
.inactive-row {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  padding: 9px 12px; background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-sm); font-size: 12px;
}
.i-type { padding: 2px 8px; border-radius: var(--radius-pill); font-size: 11px; background: var(--surface-2); color: var(--t3); }
.i-name { font-weight: 600; color: var(--t1); }
.i-district { color: var(--t3); }
.inactive-row .v-time { margin-left: auto; }
.edit-log { display: flex; flex-direction: column; gap: 8px; margin-top: 12px; }
.edit-row {
  padding: 10px 12px; background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-sm); font-size: 12px;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.edit-row:hover { border-color: var(--border-strong); box-shadow: var(--shadow-1); }
.edit-row-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.e-action {
  padding: 2px 8px; border-radius: var(--radius-pill); font-size: 11px;
  background: var(--brand-50); color: var(--brand);
}
.e-action.update { background: var(--accent-50); color: var(--accent); }
.e-type { color: var(--t3); }
.e-name { font-weight: 600; color: var(--t1); }
.e-actor { color: var(--t2); }
.e-changes { display: flex; flex-wrap: wrap; gap: 6px 8px; margin-top: 8px; }
.e-change {
  padding: 3px 8px; border-radius: var(--radius-xs);
  background: var(--surface-muted); color: var(--t2); font-size: 11px;
}
.e-change em { font-style: normal; color: var(--t3); text-decoration: line-through; }
.e-change b { font-weight: 600; color: var(--brand); }
.e-reason { margin: 8px 0 0; font-size: 11px; color: var(--t3); }

/* 加载 / 错误 / 空状态 */
.state-line { margin-top: 12px; font-size: 12.5px; color: var(--t3); word-break: break-word; }
.state-line.err { color: var(--danger); display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.state-line.empty { text-align: center; padding: 18px; }
.btn:disabled { opacity: 0.55; cursor: not-allowed; }

.correction-list { display: flex; flex-direction: column; gap: 10px; }
.correction-item {
  padding: 12px; border: 1px solid var(--border); border-radius: var(--radius-sm);
  background: var(--surface);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6);
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.correction-item:hover { box-shadow: var(--shadow-1); }
.correction-item:hover { border-color: var(--border-strong); }
.corr-main { display: flex; align-items: center; gap: 10px; font-size: 13px; flex-wrap: wrap; }
.corr-name { font-weight: 600; word-break: break-word; min-width: 0; }
.corr-field { color: var(--t3); font-size: 12px; }
.corr-new { color: var(--brand); word-break: break-word; }
.corr-old { color: var(--t3); font-size: 12px; word-break: break-word; }
.corr-arrow { color: var(--t3); font-size: 12px; }
.corr-note { font-size: 12px; color: var(--t3); margin-top: 6px; word-break: break-word; }

/* AI 审核建议：浅色提示块 */
.ai-suggestion {
  margin-top: 8px;
  padding: 9px 11px;
  background: linear-gradient(180deg, var(--brand-50), rgba(255, 255, 255, 0.9));
  border: 1px solid var(--brand-100);
  /* 左侧品蓝竖线：与面板标题信号条同一套语言，区分「建议」与正文 */
  border-left: 3px solid var(--brand);
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  color: var(--t2);
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
.ai-label { flex-shrink: 0; color: var(--brand); font-weight: 600; }
.ai-text { word-break: break-word; white-space: pre-wrap; }

.corr-actions { display: flex; gap: 8px; margin-top: 10px; align-items: center; flex-wrap: wrap; }
.btn.ok { background: var(--success); color: #f0fdf4; font-weight: 600; }
.btn.reject { background: var(--danger); color: #fef2f2; font-weight: 600; }
.btn.ok:disabled, .btn.reject:disabled { opacity: 0.55; cursor: not-allowed; }
.corr-status { font-size: 12px; }
.corr-status.approved { color: var(--success); }
.corr-status.rejected { color: var(--danger); }
.corr-status-text { font-size: 12px; color: var(--t3); }

@media (max-width: 768px) {
  .panel { padding: 14px; }
  .t-time { margin-left: 0; }
}

/* 协作式停止按钮（与「重跑」同一视觉层级，避免抢占主按钮注意力） */
.t-cancel { padding: 3px 10px; font-size: 11px; margin-left: 6px; color: var(--danger); }

</style>
