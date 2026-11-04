<template>
  <div class="list-view">
    <!-- 筛选栏 -->
    <div class="filter-bar">
      <div class="tabs">
        <button class="tab" :class="{ on: type === 'bank' }" @click="switchType('bank')">银行网点</button>
        <button class="tab" :class="{ on: type === 'community' }" @click="switchType('community')">小区</button>
      </div>
      <div class="filters">
        <input v-model="keyword" class="inp" placeholder="搜索名称" @keyup.enter="load" />
        <input v-if="type === 'bank'" v-model="bankType" class="inp" placeholder="银行类型（如招商银行）" @keyup.enter="load" />
        <template v-else>
          <input v-model="priceMin" class="inp num" placeholder="最低价(元/㎡)" />
          <input v-model="priceMax" class="inp num" placeholder="最高价(元/㎡)" />
        </template>
        <button class="btn btn-primary" @click="load">查询</button>
      </div>
    </div>

    <!-- 列表 -->
    <div class="card-list">
      <div v-for="item in items" :key="item.id" class="card">
        <div class="card-head">
          <span class="c-name">{{ item.name }}</span>
          <span v-if="type === 'bank' && item.bank_type" class="c-tag">{{ item.bank_type }}</span>
          <span v-else-if="type === 'community' && item.avg_price" class="c-price">{{ (item.avg_price / 10000).toFixed(1) }}万/㎡</span>
        </div>
        <p class="c-addr" v-if="item.address">📍 {{ item.address }}</p>
        <div class="c-meta">
          <span v-if="type === 'bank' && item.phone">📞 {{ item.phone }}</span>
          <span v-else-if="type === 'community' && item.built_year">🏗️ {{ item.built_year }}年</span>
          <button class="link-btn" @click="openFeedback(item)">纠错 / 补充</button>
        </div>
      </div>
      <p v-if="!items.length" class="empty">暂无数据，请先触发抓取</p>
    </div>

    <!-- 分页 -->
    <div class="pager" v-if="total > pageSize">
      <button class="btn btn-ghost" :disabled="page <= 1" @click="page--; load()">上一页</button>
      <span class="page-info">{{ page }} / {{ Math.ceil(total / pageSize) }}（共 {{ total }} 条）</span>
      <button class="btn btn-ghost" :disabled="page >= Math.ceil(total / pageSize)" @click="page++; load()">下一页</button>
    </div>

    <!-- 反馈弹窗 -->
    <div v-if="feedback.visible" class="feedback-mask" @click.self="feedback.visible = false">
      <div class="feedback-dialog">
        <h4>纠错 / 补充：{{ feedback.item.name }}</h4>
        <label>字段</label>
        <select v-model="feedback.field" class="inp">
          <option value="name">名称</option>
          <option value="address">地址</option>
          <option value="phone">电话</option>
          <option v-if="type === 'bank'" value="business_hours">营业时间</option>
          <option v-if="type === 'community'" value="avg_price">均价</option>
          <option v-if="type === 'community'" value="built_year">建成年代</option>
          <option v-if="type === 'community'" value="property_fee">物业费</option>
        </select>
        <label>新值</label>
        <input v-model="feedback.newValue" class="inp" placeholder="请输入正确的值" />
        <label>说明（可选）</label>
        <textarea v-model="feedback.note" class="inp area" rows="2" placeholder="补充说明"></textarea>
        <div class="dialog-actions">
          <button class="btn btn-ghost" @click="feedback.visible = false">取消</button>
          <button class="btn btn-primary" @click="submitFeedback">提交（进入审核）</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { fetchBanks, fetchCommunities, submitCorrection } from '../api/poi.js'

const type = ref('bank')
const items = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const keyword = ref('')
const bankType = ref('')
const priceMin = ref('')
const priceMax = ref('')

const feedback = ref({ visible: false, item: {}, field: 'name', newValue: '', note: '' })

onMounted(load)

function switchType(t) {
  type.value = t
  page.value = 1
  keyword.value = ''
  bankType.value = ''
  priceMin.value = ''
  priceMax.value = ''
  load()
}

async function load() {
  const params = { page: page.value, page_size: pageSize, keyword: keyword.value || undefined }
  if (type.value === 'bank') {
    params.bank_type = bankType.value || undefined
    const res = await fetchBanks(params)
    items.value = res.items
    total.value = res.total
  } else {
    params.price_min = priceMin.value || undefined
    params.price_max = priceMax.value || undefined
    const res = await fetchCommunities(params)
    items.value = res.items
    total.value = res.total
  }
}

function openFeedback(item) {
  feedback.value = { visible: true, item, field: 'name', newValue: '', note: '' }
}

async function submitFeedback() {
  await submitCorrection({
    target_type: type.value,
    target_id: feedback.value.item.id,
    poi_name: feedback.value.item.name,
    field: feedback.value.field,
    old_value: '',
    new_value: feedback.value.newValue,
    note: feedback.value.note,
  })
  feedback.value.visible = false
  alert('已提交，等待审核')
}
</script>

<style scoped>
.list-view { display: flex; flex-direction: column; height: 100%; }
.filter-bar { margin-bottom: 16px; }
.tabs { display: flex; gap: 8px; margin-bottom: 12px; }
.tab {
  padding: 8px 20px;
  border-radius: 999px;
  background: var(--surface);
  border: 1px solid var(--border);
  color: var(--t2);
  font-size: 13px;
}
.tab.on { background: var(--brand); color: #fff; border-color: var(--brand); }
.filters { display: flex; gap: 10px; flex-wrap: wrap; }
.inp {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 13px;
  background: var(--surface);
}
.inp.num { width: 120px; }
.inp.area { width: 100%; resize: vertical; }
.card-list { flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 10px; }
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 14px 18px;
  box-shadow: var(--shadow-1);
}
.card-head { display: flex; align-items: center; gap: 10px; }
.c-name { font-size: 15px; font-weight: 600; }
.c-tag {
  font-size: 11px;
  color: var(--brand);
  background: var(--brand-50);
  padding: 2px 8px;
  border-radius: 4px;
}
.c-price { font-size: 13px; color: #f53f3f; font-weight: 600; }
.c-addr { font-size: 12.5px; color: var(--t3); margin-top: 6px; }
.c-meta { display: flex; align-items: center; gap: 14px; margin-top: 8px; font-size: 12px; color: var(--t2); }
.link-btn { background: none; color: var(--brand); font-size: 12px; padding: 0; }
.pager { display: flex; align-items: center; justify-content: center; gap: 14px; padding: 16px 0; }
.page-info { font-size: 13px; color: var(--t3); }
.empty { text-align: center; color: var(--t3); padding: 40px; }
.feedback-mask {
  position: fixed; inset: 0; background: rgba(0,0,0,0.35);
  display: flex; align-items: center; justify-content: center; z-index: 100;
}
.feedback-dialog {
  background: var(--surface); border-radius: var(--radius);
  padding: 22px; width: 360px; box-shadow: var(--shadow-2);
  display: flex; flex-direction: column; gap: 8px;
}
.feedback-dialog h4 { font-size: 15px; margin-bottom: 6px; }
.feedback-dialog label { font-size: 12px; color: var(--t2); margin-top: 4px; }
.dialog-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 12px; }
</style>
