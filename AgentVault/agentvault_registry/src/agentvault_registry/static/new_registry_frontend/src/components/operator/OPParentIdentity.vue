<!--
  V0691 91-PA: the operator's own page at its parent. An operator that was off for long holds an identity of its parent
  that has ended; this is the parent's identity of today, with its check code. Certificates only.
-->
<template>
  <div class="opi" data-testid="op-parent-identity">
    <h3 class="opi-title">{{ t('operatorIdentity.title', 'Your parent\'s identity') }}</h3>
    <p class="opi-when">{{ t('operatorIdentity.when', 'You need this file when your operator was off for so long that its agent cannot sign in at your parent any more. Replace spire/trust-bundle.crt in your operator folder with it and restart the agent.') }}</p>
    <ReadFailedNotice v-if="failed" dense :retry="load" data-testid="op-parent-identity-unread" />
    <template v-else-if="file">
      <div v-if="code.length" class="opi-code" data-testid="op-parent-identity-code"><span v-for="(g, i) in code" :key="i">{{ g }}</span></div>
      <p v-if="endsAt" class="opi-ends">{{ tp('operatorIdentity.ends', 'It ends on {date}.', { date: dayWords(endsAt, appLocale()) }) }}</p>
      <button type="button" class="opi-btn" data-testid="op-parent-identity-download" @click="save">
        {{ t('operatorIdentity.download', 'Download trust-bundle.crt') }}
      </button>
    </template>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { apiClient } from '@/services/api/client'
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { codeGroups, dayWords } from '@/services/federation/partnerIdentity'

const { t, tp } = useI18n()
const file = ref('')
const code = ref<string[]>([])
const endsAt = ref<Date | null>(null)
const failed = ref(false)

async function load() {
  failed.value = false
  try {
    const r = await apiClient.get('/operators/my-trust-bundle', { responseType: 'text', expectedStatuses: [403, 404, 503], quietRateLimit: true })
    file.value = String(r.data || '')
    code.value = codeGroups(String(r.headers?.['x-trust-check-code'] || ''))
    const ends = new Date(String(r.headers?.['x-trust-ends-at'] || ''))
    endsAt.value = Number.isNaN(ends.getTime()) ? null : ends
    failed.value = !file.value
  } catch {
    failed.value = true
  }
}

function save() {
  const url = URL.createObjectURL(new Blob([file.value], { type: 'application/x-pem-file' }))
  const a = document.createElement('a')
  a.href = url
  a.download = 'trust-bundle.crt'
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

onMounted(load)
</script>

<style scoped>
.opi { margin-top: 1.5rem; }
.opi h3 { margin: 0 0 0.7rem; font-size: 1rem; font-weight: 600; color: rgba(255, 255, 255, 0.85); }
.opi-btn { padding: 0.55rem 1.2rem; border: 1px solid rgba(var(--nc-primary-rgb), 0.55); border-radius: 2px; background: rgba(var(--nc-primary-rgb), 0.18); color: rgba(var(--nc-primary-rgb), 1); font: 700 0.72rem 'IBM Plex Mono', monospace; letter-spacing: 0.1em; text-transform: uppercase; cursor: pointer; }
.opi-when { margin: 0 0 8px; font-size: .84rem; color: #a9b9cc; }
.opi-code { display: grid; grid-template-columns: repeat(4, max-content); gap: 6px 14px; margin: 0 0 8px; font-family: 'JetBrains Mono', monospace; font-size: .88rem; letter-spacing: .06em; user-select: all; }
.opi-ends { margin: 0 0 8px; font-size: .8rem; color: #8ba0b6; }
@media (pointer: coarse), (max-width: 600px) {
  .opi-btn { min-height: 44px; width: 100%; }
  .opi-code { grid-template-columns: repeat(4, 1fr); font-size: .8rem; }
}
</style>
