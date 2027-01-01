<!--
  V0692 92-SP3: the one line under the title where the side has no room (a phone, Pocket, a narrow window): a mark for
  each session and one sentence. Pressed, the sessions open from below (the thread's sheet). The picture's page 7.
-->
<template>
  <button type="button" class="csl" data-testid="ost-sessions-line" :data-tone="tone"
          :aria-label="tp('ourstate.sessions.lineAria', 'Sessions: {text}. Show them.', { text })" @click="emit('open')">
    <span class="csl-dots" aria-hidden="true">
      <SessionMark v-if="view.keeper !== 'live'" :state="view.keeper" />
      <template v-else>
        <SessionMark v-for="r in dots" :key="r.id" :state="r.state" />
        <span v-if="more" class="csl-more">+{{ more }}</span>
      </template>
    </span>
    <span class="csl-text">{{ text }}</span>
    <Icon name="mdi:chevron-right" class="csl-go" aria-hidden="true" />
  </button>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import Icon from '@/components/Icon.vue'
import SessionMark from '@/components/ourstate/SessionMark.vue'
import { useI18n } from '@/composables/useI18n'
import type { SessionsView } from '@/services/chat/sessionsView'
import { lineText } from '@/services/chat/sessionsWords'

const DOTS = 8
const props = defineProps<{ view: SessionsView; now: number }>()
const emit = defineEmits<{ (e: 'open'): void }>()
const { t, tp } = useI18n()
const text = computed(() => lineText(props.view, props.now, { t, tp }))
const dots = computed(() => props.view.rows.slice(0, DOTS))
const more = computed(() => Math.max(0, props.view.rows.length - DOTS))
const tone = computed(() => (props.view.keeper === 'stopped' ? 'bad' : props.view.keeper === 'old' ? 'warn'
  : props.view.rows.some((r) => r.state === 'waits') || props.view.held ? 'warn' : ''))
</script>

<style scoped>
.csl { display: flex; align-items: center; gap: 8px; width: 100%; min-height: 44px; padding: 0 12px; border: 0; border-bottom: 1px solid var(--border-color, rgba(128,128,128,.2));
  background: none; color: inherit; font: inherit; font-size: .78rem; cursor: pointer; text-align: left; flex: none; }
.csl:hover { background: rgba(128,128,128,.08); }
.csl-dots { display: flex; align-items: center; gap: 4px; flex: none; }
.csl-more { color: #a9b3c1; font-size: .7rem; }
.csl-text { min-width: 0; flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.csl[data-tone="warn"] .csl-text { color: var(--nc-warn, #ff9500); }
.csl[data-tone="bad"] .csl-text { color: var(--nc-danger, #ff3366); }
.csl-go { flex: none; color: #a9b3c1; }
</style>
