<template>
  <div class="admin-view">
    <!-- 抓取控制 -->
    <div class="panel">
      <h4>数据抓取</h4>
      <div class="crawl-controls">
        <select v-model="crawlCategory" class="inp">
          <option value="bank">银行网点</option>
          <option value="community">小区</option>
        </select>
        <button class="btn btn-primary" :disabled="crawling" @click="doCrawl">
          {{ crawling ? '抓取中…' : '手动触发抓取' }}
        </button>
      </div>
      <p class="hint">定时自动抓取由后端调度器驱动，也支持此处手动触发。</p>

      <!-- 抓取任务历史 -->
      <div class="task-list" v-if="tasks.length">
        <div v-for="t in tasks" :key="t.id" class="task-row">
          <span class="t-cat">{{ t.category === 'bank' ? '银行' : '小区' }}</span>
          <span class="t-status" :class="t.status">{{ statusText(t.status) }}</span>
          <span class="t-count">新增 {{ t.new_count }} / 共 {{ t.total_count }}</span>
          <span class="t-time">{{ t.created_at?.slice(5, 16) }}</span>
        </div>
      </div>
    </div>

    <!-- 审核队列 -->
    <div class="panel">
      <h4>纠错审核队列</h4>
      <div class="correction-list">
        <div v-for="c in corrections" :key="c.id" class="correction-item">
          <div class="corr-main">
            <span class="corr-name">{{ c.poi_name || '（新POI）' }}</span>
            <span class="corr-field">{{ c.field }}</span>
            <span class="corr-new">→ {{ c.new_value }}</span>
          </div>
          <p class="corr-note" v-if="c.note">{{ c.note }}</p>
          <div class="corr-actions" v-if="c.status === 'pending'">
            <button class="btn ok" @click="review(c.id, true)">通过</button>
            <button class="btn reject" @click="review(c.id, false)">拒绝</button>
          </div>
          <span v-else class="corr-status" :class="c.status">{{ statusText(c.status) }}</span>
        </div>
        <p v-if="!corrections.length" class="empty">暂无纠错请求</p>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { triggerCrawl, listCrawlTasks, fetchCorrections, reviewCorrection } from '../api/poi.js'

const crawlCategory = ref('bank')
const crawling = ref(false)
const tasks = ref([])
const corrections = ref([])

onMounted(async () => {
  await Promise.all([loadTasks(), loadCorrections()])
})

async function doCrawl() {
  crawling.value = true
  try {
    await triggerCrawl({ category: crawlCategory.value })
    await loadTasks()
    alert('抓取任务已启动，可在任务列表查看进度')
  } finally {
    crawling.value = false
  }
}

async function loadTasks() {
  const res = await listCrawlTasks()
  tasks.value = res.items || []
}

async function loadCorrections() {
  const res = await fetchCorrections()
  corrections.value = res.items || []
}

async function review(id, approve) {
  await reviewCorrection(id, approve)
  await loadCorrections()
}

function statusText(s) {
  return { pending: '待审核', running: '抓取中', done: '已完成', failed: '失败', approved: '已通过', rejected: '已拒绝' }[s] || s
}
</script>

<style scoped>
.admin-view { display: flex; flex-direction: column; gap: 16px; overflow-y: auto; }
.panel {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 18px;
  box-shadow: var(--shadow-1);
}
.panel h4 { font-size: 15px; margin-bottom: 14px; }
.crawl-controls { display: flex; gap: 10px; align-items: center; }
.inp {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 13px;
  background: var(--surface);
}
.hint { font-size: 12px; color: var(--t3); margin-top: 10px; }
.task-list { margin-top: 14px; display: flex; flex-direction: column; gap: 8px; }
.task-row {
  display: flex; align-items: center; gap: 12px;
  padding: 9px 12px; background: var(--bg); border-radius: var(--radius-sm);
  font-size: 12.5px;
}
.t-cat { font-weight: 600; }
.t-status { padding: 2px 8px; border-radius: 4px; font-size: 11px; }
.t-status.done { background: #e8f7ee; color: #00b42a; }
.t-status.running { background: var(--brand-50); color: var(--brand); }
.t-status.failed { background: #ffece8; color: #f53f3f; }
.t-status.pending { background: #fff7e8; color: #ff8800; }
.t-count { color: var(--t2); }
.t-time { margin-left: auto; color: var(--t3); }
.correction-list { display: flex; flex-direction: column; gap: 10px; }
.correction-item {
  padding: 12px; border: 1px solid var(--border); border-radius: var(--radius-sm);
}
.corr-main { display: flex; align-items: center; gap: 10px; font-size: 13px; }
.corr-name { font-weight: 600; }
.corr-field { color: var(--t3); font-size: 12px; }
.corr-new { color: var(--brand); }
.corr-note { font-size: 12px; color: var(--t3); margin-top: 6px; }
.corr-actions { display: flex; gap: 8px; margin-top: 10px; }
.btn.ok { background: #00b42a; color: #fff; }
.btn.reject { background: #f53f3f; color: #fff; }
.corr-status { font-size: 12px; }
.corr-status.approved { color: #00b42a; }
.corr-status.rejected { color: #f53f3f; }
.empty { text-align: center; color: var(--t3); padding: 24px; font-size: 13px; }
</style>
