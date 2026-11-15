<template>
  <!-- 抓取任务详情：右侧浮层抽屉。
       为什么从内联块改成抽屉：原来「实时进度 + 抓取内容 + 逐条明细 + 日志」
       直接插在采集面板中间，一跑任务就把下面的「新增 / 审核 / 版本」全部顶下去，
       用户滚动位置被打断。抽成抽屉后，采集面板保持稳定高度，详情按需展开，
       并且能盖住整屏、专心看过程与内容。
       Teleport 到 body + data-overlay：global.css 的地图遮挡护栏会按
       `body > :not(#app)` 与 `[data-overlay]` 两条路径命中，避免压在地图上的
       浮层被 Chromium 当遮挡物剔除、导致背景地图发白。 -->
  <Teleport to="body">
    <Transition name="td-slide">
      <div v-if="open" class="td-mask" data-overlay @click.self="requestClose">
        <aside
          ref="panelEl"
          class="td-panel"
          role="dialog"
          aria-modal="true"
          aria-labelledby="task-drawer-title"
          tabindex="-1"
        >
          <header class="td-head">
            <div class="td-head-text">
              <h3 id="task-drawer-title">{{ titleText }}</h3>
              <p class="td-sub">{{ subtitle }}</p>
            </div>
            <button
              ref="closeBtn"
              type="button"
              class="td-close"
              aria-label="关闭任务详情"
              title="关闭任务详情（Esc）"
              @click="requestClose"
            >
              ×
            </button>
          </header>

          <div class="td-body">
            <p v-if="loading" class="state-line" role="status">正在读取任务详情…</p>
            <div v-else-if="error" class="state-line err td-error" role="alert">
              <span>{{ error }}</span>
              <button
                type="button"
                class="btn btn-ghost td-action"
                title="重新读取任务详情"
                @click="emit('reload')"
              >
                重试
              </button>
            </div>

            <template v-else-if="task">
              <!-- 进度与操作：停止采集与重跑都放在这里，不必回列表找按钮 -->
              <div class="live-head">
                <span class="live-step">{{ task.current_step || '准备中' }}</span>
                <span class="live-count">新增 {{ task.new_count }} / 共 {{ task.total_count }}</span>
                <strong class="live-pct">{{ task.progress || 0 }}%</strong>
                <button
                  v-if="cancellable"
                  type="button"
                  class="btn btn-ghost td-action"
                  :disabled="cancelling"
                  title="协作式停止：下一页前收尾，已入库数据保留不回滚"
                  @click="emit('cancel', task)"
                >
                  {{ cancelling ? '停止中…' : '停止采集' }}
                </button>
                <button
                  v-if="task.status === 'failed'"
                  type="button"
                  class="btn btn-ghost td-action"
                  :disabled="retrying"
                  title="用该任务原配置重跑一次"
                  @click="emit('retry', task)"
                >
                  {{ retrying ? '重跑中…' : '重跑' }}
                </button>
              </div>
              <div
                class="track"
                role="progressbar"
                :aria-valuenow="task.progress || 0"
                aria-valuemin="0"
                aria-valuemax="100"
                :aria-label="`任务 #${task.id} 进度`"
              >
                <div
                  class="track-fill"
                  :class="{ done: task.status === 'done', failed: task.status === 'failed' }"
                  :style="{ width: (task.progress || 0) + '%' }"
                ></div>
              </div>

              <div class="live-grid">
                <div class="live-col">
                  <h5>本次抓取内容（{{ itemNames.length }} 条）</h5>
                  <div class="item-chips">
                    <span v-for="(n, i) in itemNames.slice(-12)" :key="i" class="item-chip">{{ n }}</span>
                  </div>
                  <p v-if="!itemNames.length" class="state-line empty">还没有抓到数据，稍等片刻…</p>
                </div>
                <div class="live-col">
                  <h5>逐页日志 / 合规检查</h5>
                  <div class="log-box">
                    <div v-for="(l, i) in logs" :key="i" class="log-line">{{ l }}</div>
                  </div>
                  <p v-if="!logs.length" class="state-line empty">等待任务启动…</p>
                </div>
              </div>

              <details v-if="config" class="cfg-echo">
                <summary>本次任务配置（核对「爬了什么、怎么爬的」）</summary>
                <pre>{{ JSON.stringify(config, null, 2) }}</pre>
              </details>

              <!-- 逐条明细：原始值 → 清洗后值 + 动作 + 跳过原因，是「抓到了什么」的可核对证据 -->
              <details class="items-detail" @toggle="emit('toggle-items', $event)">
                <summary>
                  抓取内容明细（{{ itemsTotal ? `共 ${itemsTotal} 条` : '点击加载' }}，可按动作 / 页号筛选）
                </summary>
                <div class="items-filters">
                  <select
                    class="inp sel"
                    aria-label="按动作筛选"
                    :value="itemsAction"
                    @change="onActionChange"
                  >
                    <option value="">全部动作</option>
                    <option value="inserted">新增 inserted</option>
                    <option value="updated">更新 updated</option>
                    <option value="skipped">跳过 skipped</option>
                    <option value="invalid">无效 invalid</option>
                  </select>
                  <input
                    class="inp inp-num"
                    type="number"
                    min="0"
                    placeholder="页号（留空=全部）"
                    aria-label="按抓取页号筛选"
                    :value="itemsPageNo ?? ''"
                    @change="onPageNoChange"
                  />
                  <button
                    type="button"
                    class="btn btn-ghost"
                    :disabled="itemsLoading"
                    title="重新读取明细"
                    @click="emit('load-items', itemsPage)"
                  >
                    {{ itemsLoading ? '读取中…' : '刷新明细' }}
                  </button>
                  <span v-if="itemsTotal" class="items-total">共 {{ itemsTotal }} 条</span>
                </div>
                <div v-if="itemsError" class="state-line err" role="alert">{{ itemsError }}</div>
                <div v-else-if="itemsRows.length" class="items-table-wrap">
                  <table class="items-table">
                    <thead>
                      <tr><th>页</th><th>动作</th><th>名称</th><th>页面原始值 → 清洗后值</th><th>原因 / 变更</th></tr>
                    </thead>
                    <tbody>
                      <tr v-for="row in itemsRows" :key="row.id">
                        <td class="mono">{{ row.page_no }}</td>
                        <td><span class="act" :class="actionTone(row.action)">{{ actionLabel(row.action) }}</span></td>
                        <td class="nm" :title="row.name">{{ row.name }}</td>
                        <td class="vals">
                          <div class="raw" :title="row.raw_value">{{ row.raw_value || '—' }}</div>
                          <div class="clean" :title="row.clean_value">→ {{ row.clean_value || '—' }}</div>
                        </td>
                        <td class="why">
                          <span v-if="itemReason(row)">{{ itemReason(row) }}</span>
                          <span v-if="changeSummary(row.detail && row.detail.changes)" class="chg">
                            {{ changeSummary(row.detail && row.detail.changes) }}
                          </span>
                          <a v-if="row.source_url" :href="row.source_url" target="_blank" rel="noopener" class="src-link">来源页</a>
                        </td>
                      </tr>
                    </tbody>
                  </table>
                  <div class="items-pager">
                    <button type="button" class="btn btn-ghost" :disabled="itemsPage <= 1 || itemsLoading" @click="emit('load-items', itemsPage - 1)">上一页</button>
                    <span class="mono">第 {{ itemsPage }} / {{ itemsPageCount }} 页</span>
                    <button type="button" class="btn btn-ghost" :disabled="itemsPage >= itemsPageCount || itemsLoading" @click="emit('load-items', itemsPage + 1)">下一页</button>
                  </div>
                </div>
                <p v-else class="state-line empty">
                  {{ itemsLoading ? '正在读取明细…' : '该任务还没有落明细（旧任务只有条名与日志，新抓取会自动逐条记录）' }}
                </p>
              </details>
            </template>

            <p v-else class="state-line empty">还没有选中的任务，点任务历史里的任意一行查看过程。</p>
          </div>
        </aside>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { actionLabel, actionTone, changeSummary, itemReason } from '../utils/crawlItems.js'
import { lockScroll, unlockScroll } from '../utils/scrollLock.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  task: { type: Object, default: null },
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' },
  // 抓取内容条名 / 逐页日志 / 本次任务配置：与详情接口返回一一对应
  items: { type: Array, default: () => [] },
  logs: { type: Array, default: () => [] },
  config: { type: Object, default: null },
  cancellable: { type: Boolean, default: false },
  cancelling: { type: Boolean, default: false },
  retrying: { type: Boolean, default: false },
  // 明细表：筛选与分页状态仍由运营页持有，这里只负责展示与回传
  itemsRows: { type: Array, default: () => [] },
  itemsTotal: { type: Number, default: 0 },
  itemsPage: { type: Number, default: 1 },
  itemsPageCount: { type: Number, default: 1 },
  itemsLoading: { type: Boolean, default: false },
  itemsError: { type: String, default: '' },
  itemsAction: { type: String, default: '' },
  itemsPageNo: { type: [Number, String], default: null },
})

const emit = defineEmits([
  'close', 'reload', 'cancel', 'retry', 'load-items', 'toggle-items',
  'update:itemsAction', 'update:itemsPageNo',
])

// 同名短别名，模板里少写一层 props.
const itemNames = computed(() => props.items || [])

const titleText = computed(() => {
  const t = props.task
  if (!t) return '抓取任务详情'
  return `任务 #${t.id} · ${t.source_label || t.source || '采集'}`
})

const subtitle = computed(() => {
  const t = props.task
  if (!t) return '进度、抓取内容与合规日志'
  const status = {
    pending: '等待开始', running: '抓取中', done: '已完成',
    failed: '执行失败', cancelled: '已停止', cancelling: '停止中',
  }[t.status] || t.status
  return `${status}${t.category ? ` · ${t.category === 'bank' ? '银行网点' : '住宅小区'}` : ''}`
})

function onActionChange(event) {
  emit('update:itemsAction', event.target.value)
  emit('load-items', 1)
}

function onPageNoChange(event) {
  const raw = event.target.value
  emit('update:itemsPageNo', raw === '' ? null : Number(raw))
  emit('load-items', 1)
}

// ============ 焦点管理 / 键盘 ============
const panelEl = ref(null)
const closeBtn = ref(null)
let lastFocused = null
// 本组件是否已持有滚动锁：与编辑抽屉共用引用计数锁（utils/scrollLock.js），
// 谁后关谁负责还原，避免同时打开时先关的那个把背景提前解锁。
let scrollLocked = false

function lockBodyScroll() {
  if (scrollLocked) return
  // 背景滚动穿透：抽屉是全屏遮罩，只有抽屉内部允许滚动
  lockScroll()
  scrollLocked = true
}

function unlockBodyScroll() {
  if (!scrollLocked) return
  unlockScroll()
  scrollLocked = false
}

function requestClose() {
  emit('close')
}

function focusableNodes() {
  const root = panelEl.value
  if (!root) return []
  const selector = [
    'button:not([disabled])',
    'a[href]',
    'input:not([disabled])',
    'select:not([disabled])',
    'textarea:not([disabled])',
    'summary',
    '[tabindex]:not([tabindex="-1"])',
  ].join(',')
  return [...root.querySelectorAll(selector)]
    // offsetParent === null 表示被 CSS 隐藏（例如 :disabled 之外的折叠区），不参与 Tab 循环
    .filter((el) => el.offsetParent !== null || el === document.activeElement)
}

// 捕获阶段监听 document：必须比 App.vue 里「Esc 退回地图视图」的冒泡监听更早，
// 否则按一次 Esc 会把整个运营页抽屉一起关掉；stopPropagation 让事件不再下传。
function onKeyDown(event) {
  if (!props.open) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    requestClose()
    return
  }
  if (event.key !== 'Tab') return
  const nodes = focusableNodes()
  if (!nodes.length) {
    // 抽屉里没有任何可聚焦元素时，别让焦点跑回背景页
    event.preventDefault()
    panelEl.value?.focus()
    return
  }
  const first = nodes[0]
  const last = nodes[nodes.length - 1]
  const active = document.activeElement
  if (event.shiftKey && (active === first || !panelEl.value?.contains(active))) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && (active === last || !panelEl.value?.contains(active))) {
    event.preventDefault()
    first.focus()
  }
}

watch(
  () => props.open,
  async (open) => {
    if (open) {
      lastFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null
      lockBodyScroll()
      document.addEventListener('keydown', onKeyDown, true)
      await nextTick()
      // 打开即把焦点交给关闭按钮：读屏用户第一时间能听到对话框标题与退出方式
      ;(closeBtn.value || panelEl.value)?.focus()
    } else {
      document.removeEventListener('keydown', onKeyDown, true)
      unlockBodyScroll()
      // 焦点回到触发元素：任务行 / 「手动触发抓取」按钮，用户不会丢失上下文
      if (lastFocused && lastFocused.isConnected) lastFocused.focus()
      lastFocused = null
    }
  },
)

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeyDown, true)
  if (props.open) unlockBodyScroll()
})
</script>

<style scoped>
/* 遮罩本身承载 data-overlay（全局护栏按此标记降低不透明度），
   所以这里不要再声明 opacity: 1，否则会把护栏覆盖回去。 */
.td-mask {
  position: fixed;
  inset: 0;
  /* 压在运营页抽屉(35)与顶栏(40)之上，但低于授权引导条(88)与全站提示(90)：
     否则抽屉打开时「令牌失效」「保存成功」这类反馈会被遮罩盖住。 */
  z-index: 80;
  display: flex;
  justify-content: flex-end;
  background: rgba(15, 23, 42, 0.36);
  backdrop-filter: blur(2px);
}

.td-panel {
  display: flex;
  flex-direction: column;
  /* 右侧滑入：min(620px, 100vw) 保证窄屏不横向溢出 */
  width: min(620px, 100vw);
  height: 100%;
  background: var(--surface-grad, var(--surface));
  border-left: 1px solid var(--border);
  box-shadow: var(--shadow-3, var(--shadow-2));
  outline: none;
}

.td-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 16px 18px;
  border-bottom: 1px solid var(--border);
  background: linear-gradient(180deg, #fff 0%, #fbfcfe 100%);
}

.td-head-text { min-width: 0; flex: 1; }

.td-head h3 {
  font-size: 15px;
  font-weight: 700;
  letter-spacing: 0.01em;
  word-break: break-word;
}

.td-sub {
  margin-top: 3px;
  font-size: 12px;
  color: var(--t3);
}

/* 32px 以上：图标/× 按钮也要有足够的点击面积 */
.td-close {
  flex-shrink: 0;
  width: 36px;
  height: 36px;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--t3);
  font-size: 20px;
  line-height: 1;
}

.td-close:hover { background: var(--surface-muted); color: var(--t1); }

.td-close:focus-visible,
.td-action:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}

.td-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  /* 抽屉内部滚到底时不把滚动链传给背景页 */
  overscroll-behavior: contain;
  padding: 16px 18px 24px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.td-action { min-height: 32px; }

/* 抽屉滑入 / 滑出 */
.td-slide-enter-active,
.td-slide-leave-active { transition: opacity 0.2s ease; }
.td-slide-enter-active .td-panel,
.td-slide-leave-active .td-panel { transition: transform 0.24s ease; }
.td-slide-enter-from,
.td-slide-leave-to { opacity: 0; }
.td-slide-enter-from .td-panel,
.td-slide-leave-to .td-panel { transform: translateX(28px); }

/* ===== 以下为从运营页搬过来的详情样式（保持原视觉不变） ===== */
.live-head { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; font-size: 12.5px; }
.live-step { color: var(--brand); min-width: 0; word-break: break-word; }
.live-count { color: var(--t2); font-family: var(--mono); }
.live-pct { margin-left: auto; color: var(--brand); font-variant-numeric: tabular-nums; }
.track { height: 8px; border-radius: 999px; background: var(--surface-2); overflow: hidden; }
.track-fill { height: 100%; border-radius: 999px; background: var(--brand); transition: width 0.3s ease; }
.track-fill.done { background: var(--success); }
.track-fill.failed { background: var(--danger); }
.live-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.live-col { min-width: 0; }
.live-col h5 { font-size: 12px; margin: 0 0 8px; color: var(--t2); font-weight: 600; }
.item-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.item-chip { padding: 3px 8px; font-size: 11.5px; border-radius: 999px; background: var(--brand-50); color: var(--brand); border: 1px solid var(--brand-100); }
.log-box { max-height: 180px; overflow: auto; border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 8px 10px; background: var(--surface-2); }
.log-line { font-size: 11.5px; line-height: 1.7; color: var(--t2); font-family: var(--mono); word-break: break-word; }
.cfg-echo { font-size: 12px; }
.cfg-echo summary { cursor: pointer; color: var(--brand); }
.cfg-echo pre { max-height: 180px; overflow: auto; padding: 10px; background: var(--surface-2); border-radius: var(--radius-sm); font-size: 11.5px; color: var(--t2); }

.items-detail { border-top: 1px dashed var(--border); padding-top: 10px; }
.items-detail > summary { cursor: pointer; font-size: 12px; color: var(--t2); font-weight: 600; }
.items-filters { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin: 10px 0 8px; }
.items-filters .sel { max-width: 170px; }
.items-total { font-size: 11px; color: var(--t3); }
.items-table-wrap { border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }
.items-table { width: 100%; border-collapse: collapse; font-size: 11.5px; table-layout: fixed; }
.items-table th, .items-table td { padding: 6px 8px; text-align: left; vertical-align: top; border-bottom: 1px solid var(--border); }
.items-table thead th { background: var(--bg-soft, #f6f8fc); font-weight: 600; color: var(--t2); }
.items-table tbody tr:last-child td { border-bottom: none; }
.items-table th:nth-child(1), .items-table td:nth-child(1) { width: 34px; }
.items-table th:nth-child(2), .items-table td:nth-child(2) { width: 52px; }
.items-table th:nth-child(3), .items-table td:nth-child(3) { width: 120px; }
.items-table .nm { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.items-table .raw { color: var(--t3); word-break: break-all; }
.items-table .clean { color: var(--t1); word-break: break-all; }
.items-table .why { font-size: 11px; color: var(--t2); }
.items-table .chg { display: block; color: var(--t3); margin-top: 2px; }
.act { display: inline-block; padding: 1px 6px; border-radius: 6px; font-size: 10.5px; }
.act.ok { background: rgba(13, 148, 136, .12); color: var(--success); }
.act.warn { background: rgba(217, 119, 6, .12); color: #b45309; }
.act.bad { background: rgba(220, 38, 38, .10); color: var(--danger); }
.src-link { display: inline-block; margin-top: 3px; font-size: 10.5px; }
.items-pager { display: flex; gap: 10px; align-items: center; justify-content: flex-end; padding: 6px 8px; }
.items-pager .mono { font-size: 11px; color: var(--t3); }

/* 输入框：运营页用的是全局 .inp 习惯，这里补白底与 ring，保持同一套表单语言 */
.inp {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 13px;
  background: var(--surface);
  box-shadow: inset 0 1px 2px rgba(15, 23, 42, 0.04);
  color: var(--t1);
  min-width: 0;
}
.inp.sel { min-width: 120px; cursor: pointer; }
.inp-num { width: 150px; }
.inp:focus { border-color: var(--brand); box-shadow: var(--ring, 0 0 0 3px rgba(37, 99, 235, 0.12)); }

.state-line { font-size: 12.5px; color: var(--t3); word-break: break-word; }
.state-line.err { color: var(--danger); }
/* 失败态要能当场重试（例如刚保存完令牌），不要只给一行红字 */
.td-error { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.state-line.empty { text-align: center; padding: 16px; }

@media (max-width: 768px) {
  .td-panel { width: 100vw; }
  .live-grid { grid-template-columns: 1fr; }
}
</style>
