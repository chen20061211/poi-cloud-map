<template>
  <!-- 全站唯一的提示出口：由 App 挂载一次，任何视图 pushToast 都渲染在这里。
       data-overlay 是必须的：不加会被 Chromium 当成遮挡物，压住下方高德 canvas
       导致地图发白（见 global.css 的统一护栏说明）。 -->
  <div class="toast-host" data-overlay aria-live="polite" aria-atomic="false">
    <transition-group name="toast-pop" tag="div" class="toast-stack">
      <div
        v-for="t in toasts"
        :key="t.id"
        class="toast"
        :class="t.type"
        role="status"
      >
        <span class="t-icon" aria-hidden="true">
          <svg v-if="t.type === 'success'" viewBox="0 0 16 16" width="11" height="11" fill="none">
            <path d="M3.5 8.5l3 3 6-6.5" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
          <svg v-else-if="t.type === 'error' || t.type === 'warning'" viewBox="0 0 16 16" width="11" height="11" fill="none">
            <path d="M8 4.2v4.6M8 11.6h.01" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
          </svg>
          <svg v-else viewBox="0 0 16 16" width="11" height="11" fill="none">
            <path d="M8 7v4.5M8 4.4h.01" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
          </svg>
        </span>
        <span class="t-text">{{ t.text }}</span>
        <button
          class="t-close"
          type="button"
          aria-label="关闭提示"
          title="关闭提示"
          @click="dismiss(t.id)"
        >×</button>
      </div>
    </transition-group>
  </div>
</template>

<script setup>
import { useToast } from '../composables/useToast.js'

const { toasts, dismiss } = useToast()
</script>

<style scoped>
/* 右下角堆叠，不遮挡左侧抽屉与地图主要区域 */
.toast-host {
  position: fixed;
  right: 16px;
  bottom: 16px;
  z-index: 90;
  display: flex;
  justify-content: flex-end;
  max-width: min(420px, calc(100vw - 32px));
  pointer-events: none;
}

.toast-stack {
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: stretch;
  width: 100%;
}

.toast {
  pointer-events: auto;
  display: flex;
  align-items: flex-start;
  gap: 9px;
  padding: 11px 14px;
  border-radius: 12px;
  border: 1px solid var(--border);
  background: var(--surface);
  box-shadow: var(--shadow-3);
  font-size: 13px;
  line-height: 1.5;
  color: var(--t1);
}

.t-icon {
  flex: none;
  width: 18px;
  height: 18px;
  margin-top: 1px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 11px;
  font-weight: 700;
  color: #fff;
  background: var(--t3);
}

.t-text {
  flex: 1;
  min-width: 0;
  word-break: break-word;
}

.t-close {
  flex: none;
  border: 0;
  background: transparent;
  color: var(--t4);
  font-size: 16px;
  line-height: 1;
  padding: 0 2px;
  cursor: pointer;
}

.t-close:hover { color: var(--t1); }
.t-close:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; border-radius: 4px; }

/* 整圈语义边框 + 图标形状区分状态，摒弃圆角单侧竖条 */
.toast.success { border-color: var(--success-border); background: #f8fffb; }
.toast.success .t-icon { background: var(--success); }
.toast.error { border-color: var(--danger-border); background: #fff9f9; }
.toast.error .t-icon { background: var(--danger); }
.toast.warning { border-color: var(--warning-border); background: #fffcf5; }
.toast.warning .t-icon { background: var(--warning); }
.toast.info { border-color: rgba(37, 99, 235, 0.28); background: #f8fbff; }
.toast.info .t-icon { background: var(--brand); }

.toast-pop-enter-active,
.toast-pop-leave-active { transition: opacity 0.18s ease, transform 0.18s ease; }
.toast-pop-enter-from,
.toast-pop-leave-to { opacity: 0; transform: translateY(8px); }

/* 窄屏：居中铺开，并抬高 76px 给底部的授权提示条让位，二者不重叠 */
@media (max-width: 720px) {
  .toast-host {
    right: 12px;
    left: 12px;
    bottom: 76px;
    max-width: none;
  }
}
</style>
