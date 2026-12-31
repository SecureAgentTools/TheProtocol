<script setup lang="ts">
/**
 * The recovery keys an account is given, shown once, with copy and download (V0691 90-KY: one component for registration and
 * for every new password).
 */
import { onBeforeUnmount, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'

const props = defineProps<{ keys: string[]; email?: string }>()
const { t } = useI18n()

const copied = ref(false)
let back: ReturnType<typeof setTimeout> | undefined
onBeforeUnmount(() => clearTimeout(back))

function numbered(): string {
  return props.keys.map((k, i) => `${i + 1}. ${k}`).join('\n')
}

async function copy() {
  const text = numbered()
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    // Clipboard API blocked in some contexts: fall back to a textarea trick.
    const ta = document.createElement('textarea')
    ta.value = text
    document.body.appendChild(ta)
    ta.select()
    try { document.execCommand('copy') } catch { /* nothing else to do */ }
    document.body.removeChild(ta)
  }
  copied.value = true
  clearTimeout(back)
  back = setTimeout(() => { copied.value = false }, 2500)
}

function download() {
  const text =
    `TheProtocol recovery keys${props.email ? ` for ${props.email}` : ''}\n` +
    `Generated: ${new Date().toISOString()}\n` +
    `These keys can recover your account if you lose access. Store offline.\n\n` +
    numbered() + '\n'
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }))
  const a = document.createElement('a')
  a.href = url
  a.download = `${(props.email || 'theprotocol').replace(/[^a-z0-9._-]/gi, '_')}-recovery-keys.txt`
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}
</script>

<template>
  <div class="nc-recovery-block">
    <div class="nc-recovery-header">
      <NeuralIcon name="shield" :size="14" />
      <span>{{ t('registerView.recoveryKeysHeader', 'RECOVERY KEYS: SAVE THESE NOW') }}</span>
    </div>
    <p class="nc-recovery-warn">{{ t('registerView.recoveryKeysWarn', 'These are shown ONCE and cannot be recovered. Store them offline.') }}</p>
    <div class="nc-recovery-keys">
      <div v-for="(key, i) in keys" :key="i" class="nc-recovery-key">
        <span class="nc-recovery-index">{{ i + 1 }}</span>
        <span class="nc-recovery-value">{{ key }}</span>
      </div>
    </div>
    <div class="nc-recovery-actions">
      <button type="button" class="nc-recovery-btn" data-testid="recovery-copy" @click="copy">
        {{ copied ? '✓ ' + t('registerView.copied', 'COPIED') : '⧉ ' + t('registerView.copyAll', 'COPY ALL') }}
      </button>
      <button type="button" class="nc-recovery-btn" @click="download">
        ⬇ {{ t('registerView.downloadTxt', 'DOWNLOAD .TXT') }}
      </button>
    </div>
  </div>
</template>

<style scoped>
.nc-recovery-block {
  width: 100%; text-align: left; border-radius: 10px;
  border: 1px solid rgba(255, 149, 0, 0.35); background: rgba(255, 149, 0, 0.05);
  padding: 1rem; display: flex; flex-direction: column; gap: 0.75rem;
}
.nc-recovery-header {
  display: flex; align-items: center; gap: 0.5rem;
  font-size: 0.7rem; font-weight: 700; letter-spacing: 0.1em; text-transform: uppercase; color: var(--nc-warning);
}
.nc-recovery-warn { font-size: 0.74rem; color: var(--nc-text-muted); margin: 0; line-height: 1.5; }
.nc-recovery-keys { display: flex; flex-direction: column; gap: 0.4rem; }
.nc-recovery-key {
  display: flex; align-items: center; gap: 0.75rem;
  background: rgba(5, 7, 14, 0.8); border: 1px solid var(--nc-border); border-radius: 7px;
  padding: 0.45rem 0.75rem; font-family: var(--nc-font-mono, monospace); font-size: 0.74rem;
}
.nc-recovery-index { color: var(--nc-text-muted); min-width: 1rem; }
.nc-recovery-value { color: rgba(var(--nc-primary-rgb), 0.95); word-break: break-all; flex: 1; }
.nc-recovery-actions { display: flex; gap: 0.5rem; margin-top: 0.5rem; }
.nc-recovery-btn {
  flex: 1; padding: 0.55rem 0.75rem; border-radius: 7px;
  background: rgba(var(--nc-primary-rgb), 0.08); border: 1px solid rgba(var(--nc-primary-rgb), 0.3);
  color: rgba(var(--nc-primary-rgb), 0.95); font-family: var(--nc-font-mono, monospace);
  font-size: 0.7rem; letter-spacing: 0.06em; cursor: pointer; transition: all var(--nc-duration-fast);
}
.nc-recovery-btn:hover { background: rgba(var(--nc-primary-rgb), 0.16); border-color: rgba(var(--nc-primary-rgb), 0.5); }
</style>
