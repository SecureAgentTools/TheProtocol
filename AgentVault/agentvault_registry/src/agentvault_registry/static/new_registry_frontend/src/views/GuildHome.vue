<!--
  V0677 77-W2a (sessionlogs2026/DESIGN_2026-11-25_WORK_DESK.md, design 6: "Width decides. From 1,100 px the desk; below it the board as today."): the Guild's address.
  The Board tab (#/guild) is the desk from 1,100 px and the phone board below it, untouched (its ?order= side panel included); every other tab (#/guild/my-work,
  my-orders, contracts, settled, all) is the desk at any width, one column on a phone, so a contract's old address lands on its row there too. Where the work-items
  read is switched off (WORK_ITEMS_ENABLED) the Board tab is the board at every width, as it was.
  90-GW: "Post a task" (?view=post, or the older ?post=1) and "Network" (?view=network, or ?network=1) are pages of the desk at every width.
-->
<template>
  <GuildDesk v-if="desk" :narrow="width < DESK_MIN_WIDTH" @off="off = true" />
  <GuildBoard v-else />
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import GuildBoard from './GuildBoard.vue'
import GuildDesk from './GuildDesk.vue'
import { DESK_MIN_WIDTH, deskWanted, isTab, pageOf, type DeskTab } from '@/services/workDesk/desk'

const route = useRoute()
const width = ref(typeof window === 'undefined' ? DESK_MIN_WIDTH : window.innerWidth)
const off = ref(false)
const tab = computed<DeskTab>(() => (route.name === 'guild-tab' && isTab(route.params.tab) ? route.params.tab : 'board'))
// 90-GW: "Post a task" and "Network" are pages of the desk at every width; they read no work list, so they stand where that read is off too
const page = computed(() => pageOf(tab.value, route.query as Record<string, any>))
const desk = computed(() => !!page.value || (!(off.value && tab.value === 'board') && deskWanted(width.value, tab.value)))

let frame = 0
const onResize = () => {
  if (frame) return
  frame = requestAnimationFrame(() => { frame = 0; width.value = window.innerWidth })
}
onMounted(() => window.addEventListener('resize', onResize, { passive: true }))
onUnmounted(() => { window.removeEventListener('resize', onResize); if (frame) cancelAnimationFrame(frame) })
</script>
