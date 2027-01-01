<!--
  The Guild's address. 92-FN: one page at every width (below 1,100 px the desk in one column, a row as a card); the old phone board is gone.
  "Post a task" (?view=post, or the older ?post=1) and "Network" (?view=network, or ?network=1) are pages of the desk.
-->
<template>
  <GuildDesk :narrow="width < DESK_MIN_WIDTH" />
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import GuildDesk from './GuildDesk.vue'
import { DESK_MIN_WIDTH } from '@/services/workDesk/desk'
const width = ref(typeof window === 'undefined' ? DESK_MIN_WIDTH : window.innerWidth)
let frame = 0
const onResize = () => {
  if (frame) return
  frame = requestAnimationFrame(() => { frame = 0; width.value = window.innerWidth })
}
onMounted(() => window.addEventListener('resize', onResize, { passive: true }))
onUnmounted(() => { window.removeEventListener('resize', onResize); if (frame) cancelAnimationFrame(frame) })
</script>
