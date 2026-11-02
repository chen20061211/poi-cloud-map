<template>
  <div class="app">
    <header class="header">
      <h1>统一消息管理平台</h1>
      <p class="subtitle">多平台连接器 · 消息集中管理</p>
    </header>
    <main>
      <MessageList />
    </main>
  </div>
</template>

<script setup>
import MessageList from './views/MessageList.vue'
</script>

<style>
* { margin: 0; padding: 0; box-sizing: border-box; }
body {
  font-family: -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  background: #f5f6f8;
  color: #1f2329;
}
.app { max-width: 900px; margin: 0 auto; padding: 24px; }
.header { margin-bottom: 24px; }
.header h1 { font-size: 22px; font-weight: 600; }
.subtitle { color: #86909c; font-size: 13px; margin-top: 4px; }
</style>
