<!--
  V0674 74-RF1: the regulator's signed list of the certificates it withdrew. The page verifies the list's signature with the published key before it believes a row of it
  (services/regulator/certificate.readWithdrawalList): a list that does not verify is shown as unverified and its rows are not shown as facts.
-->
<template>
  <section class="rgw" data-testid="rg-list" data-tour="regulator-list" :data-state="list ? list.state : 'unavailable'">
    <p v-if="!list || list.state === 'unavailable'" class="rgw-note" data-testid="rg-list-unavailable">
      {{ t('regulator.list.unavailable', 'The withdrawal list could not be read or checked here, so this page cannot say which certificates are withdrawn.') }}
    </p>
    <p v-else-if="list.state === 'invalid'" class="rgw-bad" role="alert" data-testid="rg-list-invalid">
      {{ t('regulator.list.invalid', 'The withdrawal list does not verify against the regulator\'s key. Nothing on it is believed.') }}
    </p>
    <template v-else>
      <p class="rgw-ok" data-testid="rg-list-ok">
        <Icon name="mdi:check-circle" :size="14" />
        {{ list.withdrawn.length === 1
          ? t('regulator.list.one', '1 certificate withdrawn. The list is signed by the regulator\'s key and verifies.')
          : list.withdrawn.length
            ? tp('regulator.list.some', '{n} certificates withdrawn. The list is signed by the regulator\'s key and verifies.', { n: list.withdrawn.length })
            : t('regulator.list.none', 'No certificate is withdrawn. The list is signed by the regulator\'s key and verifies.') }}
      </p>
      <ul v-if="list.withdrawn.length" class="rgw-rows" data-testid="rg-list-rows">
        <li v-for="w in list.withdrawn" :key="w.hash" class="rgw-row">
          <code class="rgw-hash" :title="w.hash">{{ short(w.hash) }}</code>
          <span class="rgw-subject">{{ w.subject }}</span>
          <span class="rgw-at">{{ day(w.at) }}</span>
        </li>
      </ul>
    </template>
  </section>
</template>

<script setup lang="ts">
import Icon from '@/components/Icon.vue'
import { appLocale } from '@/services/appLocale'
import { useI18n } from '@/composables/useI18n'
import type { WithdrawalList } from '@/services/regulator/certificate'

defineProps<{ list: WithdrawalList | null }>()
const { t, tp } = useI18n()

const short = (h: string): string => (h.length > 16 ? `${h.slice(0, 8)}…${h.slice(-6)}` : h)
function day(iso: string): string {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(appLocale(), { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}
</script>

<style scoped>
.rgw { display: flex; flex-direction: column; gap: 8px; }
.rgw-note, .rgw-ok, .rgw-bad { margin: 0; font-size: 0.92em; }
.rgw-note { opacity: 0.8; color: #e0a24a; }
.rgw-ok { display: flex; align-items: center; gap: 6px; color: #7fc58a; }
.rgw-bad { color: #e07a6a; padding: 8px 10px; border: 1px solid #e07a6a; border-radius: 8px; }
.rgw-rows { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
.rgw-row { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 12px; padding: 6px 0; border-bottom: 1px solid var(--nc-border, rgba(255, 255, 255, 0.1)); }
.rgw-hash { font: 0.82em var(--nc-mono, ui-monospace, monospace); opacity: 0.85; }
.rgw-subject { overflow-wrap: anywhere; }
.rgw-at { margin-left: auto; opacity: 0.7; font-size: 0.9em; }
</style>
