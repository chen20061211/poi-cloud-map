<template>
  <span class="platform-badge" :class="platform" :style="{ '--pc': color }">
    <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path :d="iconPath" />
    </svg>
    <span v-if="showName" class="pb-name">{{ name }}</span>
  </span>
</template>

<script setup>
import { computed } from 'vue'
import { platformName, platformColor, platformIcon } from '../utils/platform.js'

const props = defineProps({
  platform: { type: String, default: '' },
  showName: { type: Boolean, default: false },
})

const name = computed(() => platformName(props.platform))
const color = computed(() => platformColor(props.platform))
const iconPath = computed(() => platformIcon(props.platform))
</script>

<style scoped>
.platform-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--pc);
}

.platform-badge svg {
  width: 1em;
  height: 1em;
  flex-shrink: 0;
}

.pb-name {
  font-size: 13px;
  font-weight: 500;
}

/* 平台徽章底色版本 */
.platform-badge.chip {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 6px;
  background: color-mix(in srgb, var(--pc) 10%, white);
}
</style>
