<!--
  V0677 77-B3: the roadmap page's read-only list of the protocol's backlog, for everyone (design 4, decision 3, with session-lead's addition: a security-sensitive item
  is never there, even for its deciders reading the roadmap). No act; each item links its page. On a registry whose backlog is off, or that cannot be read, nothing is
  shown at all: a public page says nothing rather than an error.
-->
<template>
  <section v-if="items.length" class="rb" data-testid="rb-root" aria-labelledby="rb-title">
    <h2 id="rb-title" class="rb-h2">{{ t('backlog.roadmap.title', 'The backlog: what is wanted next') }}</h2>
    <p class="rb-lede">{{ t('backlog.roadmap.lede', 'Proposed by contributors and decided in the open. An item becomes paid work once it is scheduled.') }}</p>
    <ul class="rb-list">
      <li v-for="it in items" :key="it.id" class="rb-item" :data-testid="`rb-item-${it.id}`">
        <RouterLink :to="{ name: 'code-changes-backlog-item', params: { itemId: it.id } }" class="rb-title">{{ it.title }}</RouterLink>
        <span class="rb-chip" :data-state="it.state" :data-order="orderWord(it) || undefined">{{ orderChip(it, t) || stateWord(it.state) }}</span>
        <span class="rb-kind">{{ kindWord(it.kind) }} · {{ sizeWord(it.size) }}</span>
        <!-- V0679 79-LOF: public: the order's state in one line, nothing else of it (no link to it, never an offer to schedule again) -->
        <p v-if="orderLine(it, t, tp, fmtDateTime)" class="rb-order-line" :data-testid="`rb-order-line-${it.id}`">{{ orderLine(it, t, tp, fmtDateTime) }}</p>
      </li>
    </ul>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { listBacklog, type BacklogItem } from '@/services/api/backlog'
import { roadmapItems } from '@/services/backlog/view'
import { useBacklogWords } from '@/services/backlog/words'
import { orderChip, orderLine, orderWord } from '@/services/backlog/orderLine'   // V0679 79-LOF
import { fmtDateTime } from '@/services/cockpit/num'

const { t, tp } = useI18n()
const { stateWord, kindWord, sizeWord } = useBacklogWords()
const items = ref<BacklogItem[]>([])

onMounted(async () => {
  try {
    const page = await listBacklog({ scope: 'protocol', limit: 50 })
    items.value = roadmapItems(page.items || [])
  } catch {
    items.value = []
  }
})
</script>

<style scoped>
.rb { display: grid; gap: 12px; }
.rb-h2 { margin: 0; }
.rb-lede { margin: 0; color: #8b97a8; line-height: 1.55; }
.rb-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; }
.rb-item { display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px; padding: 8px 0; border-bottom: 1px solid rgba(255, 255, 255, .06); }
.rb-title { color: inherit; font-weight: 600; text-decoration: none; }
.rb-title:hover, .rb-title:focus-visible { color: var(--nc-primary, #00d2d2); }
.rb-chip { padding: 2px 8px; border-radius: 999px; font: 600 11px/1.2 'IBM Plex Mono', monospace; background: rgba(var(--nc-primary-rgb, 0, 210, 210), .12); color: var(--nc-primary, #00d2d2); }
.rb-kind { color: #8b97a8; font-size: 12px; }
.rb-order-line { width: 100%; margin: 0; font-size: 13px; color: #8b97a8; }   /* V0679 79-LOF */
</style>
