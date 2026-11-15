<template>
  <!-- 全站授权引导条：只在「需要令牌的请求被拒」时出现，把 401/503 翻译成
       用户能照着做的一步。挂在 App 根部由 api 层的 adminAuthState 驱动，
       任何视图触发写操作失败都会自动唤出，不需要各自处理。 -->
  <transition name="auth-slide">
    <div v-if="state" class="auth-bar" data-overlay role="status" aria-live="polite">
      <span class="ab-mark" aria-hidden="true">!</span>

      <div class="ab-text">
        <strong>{{ state.title }}</strong>
        <p>{{ state.hint }}</p>
      </div>

      <div class="ab-actions">
        <!-- 服务端压根没配令牌时不显示输入框：填什么都不会成功 -->
        <template v-if="state.canInput">
          <template v-if="expanded">
            <input
              ref="inputEl"
              v-model="draft"
              class="ab-input"
              type="password"
              autocomplete="off"
              aria-label="管理员令牌"
              placeholder="粘贴 ADMIN_TOKEN"
              @keyup.enter="save"
            />
            <button class="btn btn-primary ab-btn" :disabled="!draft.trim()" @click="save">保存</button>
            <button class="btn btn-ghost ab-btn" @click="expanded = false">取消</button>
          </template>
          <button v-else class="btn btn-primary ab-btn" @click="expand">填写令牌</button>
        </template>

        <button class="ab-close" type="button" aria-label="关闭提示" title="关闭" @click="dismiss">×</button>
      </div>
    </div>
  </transition>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { adminAuthState, clearAdminAuthNotice, setAdminToken } from '../api/poi.js'
import { useToast } from '../composables/useToast.js'

const { success } = useToast()

// 用户手动关掉的引导不再反复弹：右上角进度胶囊每 15s 轮询任务列表，令牌无效时
// 每次都会 401，若每次都把引导条顶回屏幕，等于每 15 秒骚扰一次。这里把「已关闭
// 的引导类型」记进 sessionStorage（关标签页即失效），同类型不再显示；
// 换成另一种类型（401 → 503）仍会提示，因为那是新的、需要不同处理的问题。
const DISMISS_KEY = 'poiAuthNoticeDismissed'
function readDismissed() {
  try {
    const list = JSON.parse(sessionStorage.getItem(DISMISS_KEY) || '[]')
    return Array.isArray(list) ? list : []
  } catch {
    return []
  }
}

const dismissed = ref(readDismissed())
const state = computed(() => {
  const current = adminAuthState.value
  if (!current) return null
  return dismissed.value.includes(current.kind) ? null : current
})

const expanded = ref(false)
const draft = ref('')
const inputEl = ref(null)

function rememberDismissed(kind) {
  if (!kind || dismissed.value.includes(kind)) return
  dismissed.value = [...dismissed.value, kind]
  try {
    sessionStorage.setItem(DISMISS_KEY, JSON.stringify(dismissed.value))
  } catch {
    // storage 不可用就只在本次内存里生效，不影响主流程
  }
}

function forgetDismissed() {
  dismissed.value = []
  try {
    sessionStorage.removeItem(DISMISS_KEY)
  } catch {
    // 忽略
  }
}

// 换了一条提示（比如先 401 后 503）时收起输入框，避免旧输入被误用
watch(state, () => {
  expanded.value = false
  draft.value = ''
})

async function expand() {
  expanded.value = true
  await nextTick()
  inputEl.value?.focus()
}

function save() {
  const token = draft.value.trim()
  if (!token) return
  setAdminToken(token)
  clearAdminAuthNotice()
  forgetDismissed() // 换了新令牌，「已关闭」的记录作废，下次鉴权失败照常提示
  draft.value = ''
  expanded.value = false
  success('令牌已保存到当前标签页，可以重新执行刚才的操作了')
  // 通知视图重新拉取管理数据（订阅方存在时才生效，不影响其他视图）
  window.dispatchEvent(new CustomEvent('poi:admin-token-saved'))
}

function dismiss() {
  expanded.value = false
  draft.value = ''
  rememberDismissed(adminAuthState.value?.kind)
  // 关闭只是收起引导，不写 storage；下次再触发写操作会重新出现
  clearAdminAuthNotice()
}
</script>

<style scoped>
/* 底部居中悬浮条：不与右上角状态灯、右下角 toast、左侧抽屉抢位置 */
.auth-bar {
  position: fixed;
  left: 50%;
  bottom: 16px;
  transform: translateX(-50%);
  z-index: 88;
  display: flex;
  align-items: flex-start;
  gap: 10px;
  width: min(640px, calc(100vw - 24px));
  padding: 10px 12px;
  border: 1px solid var(--warning);
  border-radius: var(--radius-sm);
  background: #fffdf6;
  box-shadow: var(--shadow-2);
}

.ab-mark {
  flex: none;
  width: 20px;
  height: 20px;
  margin-top: 1px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 12px;
  font-weight: 700;
  color: #fff;
  background: var(--warning);
}

.ab-text {
  flex: 1;
  min-width: 0;
}

.ab-text strong {
  display: block;
  font-size: 13px;
  color: var(--t1);
}

.ab-text p {
  margin: 2px 0 0;
  font-size: 12px;
  line-height: 1.55;
  color: var(--t2);
}

.ab-actions {
  flex: none;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.ab-btn {
  padding: 4px 10px;
  font-size: 12px;
  white-space: nowrap;
}

.ab-input {
  width: 170px;
  padding: 5px 8px;
  font-size: 12px;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-xs);
  background: #fff;
  color: var(--t1);
}

.ab-input:focus {
  outline: none;
  border-color: var(--brand);
  box-shadow: 0 0 0 3px var(--brand-100);
}

.ab-close {
  flex: none;
  border: 0;
  background: transparent;
  color: var(--t4);
  font-size: 17px;
  line-height: 1;
  padding: 0 2px;
  cursor: pointer;
}

.ab-close:hover { color: var(--t1); }
.ab-close:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; border-radius: 4px; }

.auth-slide-enter-active,
.auth-slide-leave-active { transition: opacity 0.2s ease, transform 0.2s ease; }
.auth-slide-enter-from,
.auth-slide-leave-to { opacity: 0; transform: translate(-50%, 10px); }

/* 窄屏：说明文字与按钮上下排，输入框占满一行，避免挤成一条 */
@media (max-width: 720px) {
  .auth-bar {
    bottom: 12px;
    flex-wrap: wrap;
    padding: 10px;
  }

  .ab-actions {
    width: 100%;
    justify-content: flex-end;
  }

  .ab-input { flex: 1; width: auto; min-width: 0; }
}
</style>
