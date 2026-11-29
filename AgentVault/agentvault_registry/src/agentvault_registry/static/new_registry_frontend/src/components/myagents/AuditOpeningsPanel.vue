<template>
  <!-- V0674 74-RF2: the openings auditors asked of the selected agent. Drop-in for MyAgents.vue, the collapsible header of its sibling panels. -->
  <div class="aop-section" data-testid="audit-openings-panel">
    <div class="aop-header" data-testid="aop-header" @click="toggle">
      <span class="aop-glyph">⏻</span>
      {{ t('auditOpenings.title', 'Audit openings') }}
      <span v-if="read === 'ok' && rows.length" class="aop-count" data-testid="aop-count">{{ rows.length }}</span>
      <span class="aop-flex"></span>
      <span class="aop-toggle">{{ expanded ? '▾' : '▸' }}</span>
    </div>

    <div v-if="expanded" class="aop-body">
      <p v-if="!agentDid" class="aop-note" data-testid="aop-no-agent">{{ t('auditOpenings.noAgent', 'Select an agent above to see the openings auditors asked of it.') }}</p>
      <p v-else-if="!hasAgentToken" class="aop-note" data-testid="aop-no-token">
        {{ t('auditOpenings.noToken', 'This list is read with the agent\'s own credentials. Unlock the agent above, then open this panel again.') }}
      </p>
      <template v-else>
        <p class="aop-sub">
          {{ t('auditOpenings.sub', 'An auditor with an audit grant over your account or organization can ask to see what one of this agent\'s attested commitments holds. Each ask is listed here with the grant that made it and the key an opening is sealed to.') }}
        </p>
        <ReadFailedNotice v-if="read === 'failed'" dense :retry="load" />
        <p v-else-if="read === 'loading'" class="aop-note">{{ t('auditOpenings.loading', 'Reading…') }}</p>
        <p v-else-if="read === 'off'" class="aop-note" data-testid="aop-off">
          {{ t('auditOpenings.off', 'Audit grants are not switched on in this registry (AUDIT_GRANTS_MODE is off): nobody can ask an opening here.') }}
        </p>
        <p v-else-if="!rows.length" class="aop-note" data-testid="aop-empty">{{ t('auditOpenings.none', 'No opening has been asked of this agent.') }}</p>
        <ul v-else class="aop-list">
          <li v-for="o in rows" :key="o.id" class="aop-row" data-testid="aop-row">
            <div class="aop-line">
              <span class="aop-mono">{{ o.id }}</span>
              <span class="aop-state">{{ o.state }}</span>
              <span class="aop-dim">{{ t('auditOpenings.askedAt', 'asked') }} {{ when(o.requested_at) }}</span>
            </div>
            <div class="aop-line"><label>{{ t('auditOpenings.byGrant', 'By grant') }}</label><span class="aop-mono">{{ o.grant_id }}</span></div>
            <div class="aop-line"><label>{{ t('auditOpenings.attestation', 'Attestation') }}</label><span class="aop-mono">{{ o.attestation_id }}</span></div>
            <div class="aop-line"><label>{{ t('auditOpenings.suite', 'Seal with') }}</label><span class="aop-mono">{{ o.alg }}</span></div>
            <div class="aop-line"><label>{{ t('auditOpenings.sealTo', 'Seal to') }}</label><span class="aop-mono aop-key">{{ o.seal_to }}</span></div>
          </li>
        </ul>
        <div class="aop-actions">
          <button class="aop-btn" :disabled="read === 'loading'" data-testid="aop-refresh" @click="load">↻ {{ t('auditOpenings.refresh', 'Refresh') }}</button>
        </div>
        <p class="aop-note" data-testid="aop-deliver-note">
          {{ t('auditOpenings.deliverNote', 'Delivering an opening stays the agent\'s own act, through the API: the agent seals what the commitment holds to the key above (the SDK does it) and sends it. Nothing on this page delivers one.') }}
        </p>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import { auditGrantsApi, type AgentOpening } from '@/services/api/auditGrants'

const props = defineProps<{ agentDid: string | null; hasAgentToken: boolean }>()
const { t } = useI18n()

const expanded = ref(false)
const read = ref<'idle' | 'loading' | 'ok' | 'off' | 'failed'>('idle')
const rows = ref<AgentOpening[]>([])
let seq = 0

function when(iso: string | null | undefined): string {
  if (!iso) return '—'
  try { return new Date(iso).toLocaleString(appLocale()) } catch { return String(iso) }
}

async function load() {
  if (!props.agentDid || !props.hasAgentToken) return
  const mine = ++seq
  read.value = 'loading'
  try {
    const r = await auditGrantsApi.openingsForAgent()
    if (mine !== seq) return                 // a newer read (another agent, a refresh) is the answer now
    rows.value = r.openings
    read.value = r.available ? 'ok' : 'off'
  } catch {
    if (mine !== seq) return
    read.value = 'failed'
  }
}

function toggle() {
  expanded.value = !expanded.value
  if (expanded.value && read.value === 'idle') void load()
}

// another agent: the first one's rows are not shown under the second, and an open panel reads the second now
watch(() => props.agentDid, () => {
  seq += 1
  rows.value = []
  read.value = 'idle'
  if (expanded.value) void load()
})
</script>

<style scoped>
.aop-section { border: 1px solid var(--border-color, rgba(120, 160, 200, .18)); border-radius: 12px; background: var(--bg-elevated, rgba(10, 18, 30, .55)); margin: 14px 0; }
.aop-header { display: flex; align-items: center; gap: 10px; padding: 12px 16px; cursor: pointer; font-size: 12px; letter-spacing: 1.4px; text-transform: uppercase; color: var(--text-secondary, #9ab); }
.aop-glyph { color: var(--brand-primary, #00e5ff); }
.aop-count { padding: 1px 8px; border-radius: 999px; border: 1px solid var(--border-color, rgba(120, 160, 200, .35)); font-size: 10.5px; }
.aop-flex { flex: 1; }
.aop-toggle { color: var(--text-secondary, #9ab); }
.aop-body { padding: 4px 16px 14px; display: flex; flex-direction: column; gap: 10px; }
.aop-sub, .aop-note { margin: 0; font-size: 12.5px; line-height: 1.5; color: var(--text-secondary, #9ab); }
.aop-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; }
.aop-row { padding: 10px 12px; border: 1px solid rgba(120, 160, 200, .15); border-radius: 8px; display: grid; gap: 4px; }
.aop-line { display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap; font-size: 12.5px; }
.aop-line label { flex: 0 0 90px; font-size: 11px; color: var(--text-secondary, #9ab); }
.aop-state { font-size: 10.5px; letter-spacing: .8px; text-transform: uppercase; padding: 1px 8px; border-radius: 999px; border: 1px solid rgba(240, 180, 41, .55); color: #f0c95c; }
.aop-dim { color: var(--text-secondary, #9ab); font-size: 11.5px; }
.aop-mono { font-family: var(--font-mono, monospace); font-size: 11.5px; }
.aop-key { word-break: break-all; }
.aop-actions { display: flex; }
.aop-btn { border: 1px solid var(--border-color, rgba(120, 160, 200, .35)); background: transparent; color: var(--text-secondary, #9ab); border-radius: 8px; padding: 5px 12px; font-size: 12px; cursor: pointer; }
.aop-btn:disabled { opacity: .4; cursor: default; }
@media (max-width: 720px) { .aop-line label { flex: none; width: 100%; } }
</style>
