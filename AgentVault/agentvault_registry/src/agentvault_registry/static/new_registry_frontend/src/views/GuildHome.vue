<!--
  V0677 77-W2a (sessionlogs2026/DESIGN_2026-11-25_WORK_DESK.md, design 6: "Width decides. From 1,100 px the desk; below it the board as today."): the Guild's address.
  The Board tab (#/guild) is the desk from 1,100 px and the phone board below it, untouched (its ?order= side panel included); every other tab (#/guild/my-work,
  my-orders, contracts, settled, all) is the desk at any width, one column on a phone, so a contract's old address lands on its row there too. Where the work-items
  read is switched off (WORK_ITEMS_ENABLED) the Board tab is the board at every width, as it was.
  V0678 (the console proof's group A): an address that asks for the board's post form (?post=1: Discovery's hire loop, a firm's bounty door, the agent card's
  and the track record's doors, the desk's own Post a task) is the board at any width, and stays the board for that visit: the form is the board's.
  V0688 88-TD part 3: so is ?network=1 (the desk's Network tab): the board opened on its Network tab, the other networks' open orders and the bid form.
-->
<template>
  <GuildDesk v-if="desk" :narrow="width < DESK_MIN_WIDTH" @off="off = true" />
  <GuildBoard v-else />
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import GuildBoard from './GuildBoard.vue'
import GuildDesk from './GuildDesk.vue'
import { DESK_MIN_WIDTH, deskWanted, isTab, type DeskTab } from '@/services/workDesk/desk'

const route = useRoute()
const width = ref(typeof window === 'undefined' ? DESK_MIN_WIDTH : window.innerWidth)
const off = ref(false)
const tab = computed<DeskTab>(() => (route.name === 'guild-tab' && isTab(route.params.tab) ? route.params.tab : 'board'))
const postAsked = ref(route.query?.post === '1')           // latched: the board may take ?post off the address once its form is open
watch(() => route.query?.post, (v) => { if (v === '1') postAsked.value = true })
// V0688 88-TD part 3: the other networks' open orders (the board's Network tab) have a door on the desk's own tabs, and that address is the board
// at any width, opened on its Network tab. Not latched: the board keeps ?network=1 on the address, and leaving it for the plain address is the desk again.
const networkAsked = computed(() => route.query?.network === '1')
const desk = computed(() => !((off.value || postAsked.value || networkAsked.value) && tab.value === 'board') && deskWanted(width.value, tab.value))

let frame = 0
const onResize = () => {
  if (frame) return
  frame = requestAnimationFrame(() => { frame = 0; width.value = window.innerWidth })
}
onMounted(() => window.addEventListener('resize', onResize, { passive: true }))
onUnmounted(() => { window.removeEventListener('resize', onResize); if (frame) cancelAnimationFrame(frame) })
</script>
