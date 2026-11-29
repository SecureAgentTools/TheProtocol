<!--
  V0677 77-B3: an organization's backlog on its own page (design 4, decision 2: its members find it there too). The page reads it (GET /backlog?organization_id=, its
  members alone) and shows this tab only when the read answers. Read here; proposed and decided in the Backlog tab of Code changes (a linked code host account).
-->
<template>
  <div class="ob" data-testid="ob-root">
    <div class="tab-header"><h2 class="tab-title">BACKLOG</h2></div>
    <p class="ob-lede">{{ t('backlog.org.lede', 'What this organization wants done. Its owners, admins and line leads accept, drop and schedule; members propose and raise a hand in the Backlog tab of Code changes.') }}
      <RouterLink :to="{ name: 'code-changes-backlog' }" class="ob-link" data-testid="ob-tab">{{ t('backlog.org.open', 'Open the Backlog tab') }}</RouterLink></p>
    <p v-if="!page.items.length" class="ob-none" data-testid="ob-none">{{ t('backlog.org.none', 'No item yet.') }}</p>
    <ul v-else class="ob-list">
      <li v-for="it in page.items" :key="it.id" class="ob-item" :data-testid="`ob-item-${it.id}`">
        <RouterLink :to="{ name: 'code-changes-backlog-item', params: { itemId: it.id } }" class="ob-title">{{ it.title }}</RouterLink>
        <span class="ob-chip" :data-state="it.state" :data-order="orderWord(it) || undefined">{{ orderChip(it, t) || stateWord(it.state) }}</span>
        <span class="ob-kind">{{ kindWord(it.kind) }} · {{ sizeWord(it.size) }}<template v-if="it.line?.slug"> · {{ it.line.slug }}</template></span>
        <span class="ob-hands">{{ tp('backlog.org.hands', '{n} hands', { n: it.hands }) }}</span>
        <!-- V0679 79-LOF: an order not live, in one line with its end time (services/backlog/orderLine) -->
        <p v-if="orderLine(it, t, tp, fmtDateTime)" class="ob-order-line" :data-testid="`ob-order-line-${it.id}`">{{ orderLine(it, t, tp, fmtDateTime) }}</p>
      </li>
    </ul>
    <p v-if="page.items.length < page.total" class="ob-none">{{ tp('backlog.org.more', '{n} more in the Backlog tab', { n: page.total - page.items.length }) }}</p>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from '@/composables/useI18n'
import type { BacklogPage } from '@/services/api/backlog'
import { useBacklogWords } from '@/services/backlog/words'
import { orderChip, orderLine, orderWord } from '@/services/backlog/orderLine'   // V0679 79-LOF
import { fmtDateTime } from '@/services/cockpit/num'

defineProps<{ page: BacklogPage }>()
const { t, tp } = useI18n()
const { stateWord, kindWord, sizeWord } = useBacklogWords()
</script>

<style scoped>
.ob { display: grid; gap: 10px; }
.ob-lede { margin: 0; color: #8b97a8; line-height: 1.55; }
.ob-link { margin-left: 8px; color: var(--nc-primary, #00d2d2); font-weight: 600; }
.ob-none { margin: 0; color: #8b97a8; }
.ob-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
.ob-item { display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px; padding: 8px 0; border-bottom: 1px solid rgba(255, 255, 255, .06); }
.ob-title { color: inherit; font-weight: 600; text-decoration: none; }
.ob-title:hover, .ob-title:focus-visible { color: var(--nc-primary, #00d2d2); }
.ob-chip { padding: 2px 8px; border-radius: 999px; font: 600 11px/1.2 'IBM Plex Mono', monospace; background: rgba(var(--nc-primary-rgb, 0, 210, 210), .12); color: var(--nc-primary, #00d2d2); }
.ob-kind, .ob-hands { color: #8b97a8; font-size: 12px; }
.ob-order-line { width: 100%; margin: 0; font-size: 13px; color: #8b97a8; }   /* V0679 79-LOF */
</style>
