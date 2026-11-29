<!--
  V0677 77-B3: propose a backlog item (POST /backlog, part B1's rail), from the design's template: what is wrong, what proves it done, the paths it would touch, its
  kind and size, a suggested bounty as a plain number (nothing is held until a decider schedules it) and, where a work type has one, the template version that tests
  it. For the protocol, or for one of the person's organizations (one of its release lines where it has several). The registry checks it all again; a refusal is
  its sentence, and the form keeps what was typed.
-->
<template>
  <form class="bp" data-testid="bp-root" novalidate @submit.prevent="submit">
    <h3>{{ t('backlog.propose.title', 'Propose an item') }}</h3>

    <fieldset class="bp-scope">
      <legend>{{ t('backlog.propose.scope', 'For') }}</legend>
      <label><input v-model="f.scope" type="radio" value="protocol" data-testid="bp-scope-protocol" /> {{ t('backlog.scope.protocol', 'The protocol') }}</label>
      <label v-if="organizations.length"><input v-model="f.scope" type="radio" value="organization" data-testid="bp-scope-organization" /> {{ t('backlog.propose.anOrg', 'An organization') }}</label>
      <select v-if="f.scope === 'organization'" v-model="f.organization_id" data-testid="bp-org" :aria-label="t('backlog.propose.org', 'Organization')">
        <option v-for="o in organizations" :key="o.id" :value="o.id">{{ o.name || o.id }}</option>
      </select>
      <input v-if="f.scope === 'organization'" v-model.trim="f.code_distribution" type="text" maxlength="40" spellcheck="false" data-testid="bp-line"
        :placeholder="t('backlog.propose.lineHint', 'release line (where it has several)')" :aria-label="t('backlog.propose.line', 'Release line')" />
    </fieldset>

    <label class="bp-field"><span>{{ t('backlog.propose.titleLabel', 'Title') }}</span>
      <input v-model="f.title" type="text" maxlength="200" data-testid="bp-title" :aria-invalid="bad === 'title' ? 'true' : 'false'"
        :placeholder="t('backlog.propose.titleHint', 'Show who is paid on the order page')" /></label>
    <label class="bp-field"><span>{{ t('backlog.propose.problem', 'What is wrong') }}</span>
      <textarea v-model="f.problem" rows="3" maxlength="4000" data-testid="bp-problem" :aria-invalid="bad === 'problem' ? 'true' : 'false'"
        :placeholder="t('backlog.propose.problemHint', 'The order page does not say which agent is paid when a firm bids.')"></textarea></label>
    <label class="bp-field"><span>{{ t('backlog.propose.proof', 'What proves it done') }}</span>
      <textarea v-model="f.proof" rows="2" maxlength="2000" data-testid="bp-proof" :aria-invalid="bad === 'proof' ? 'true' : 'false'"
        :placeholder="t('backlog.propose.proofHint', 'A test reads the payee beside the price on the order page.')"></textarea></label>
    <label class="bp-field"><span>{{ t('backlog.propose.paths', 'The paths it would touch (one per line)') }}</span>
      <textarea v-model="f.paths" rows="2" spellcheck="false" data-testid="bp-paths" placeholder="views/GuildBoard.vue"></textarea></label>

    <div class="bp-row">
      <label class="bp-field"><span>{{ t('backlog.filters.kind', 'Kind') }}</span>
        <select v-model="f.kind" data-testid="bp-kind"><option v-for="k in KINDS" :key="k" :value="k">{{ kindWord(k) }}</option></select></label>
      <label class="bp-field"><span>{{ t('backlog.filters.size', 'Size') }}</span>
        <select v-model="f.size" data-testid="bp-size"><option v-for="s in SIZES" :key="s" :value="s">{{ sizeWord(s) }}</option></select></label>
      <label class="bp-field"><span>{{ t('backlog.suggested', 'Suggested bounty') }}</span>
        <input v-model="f.suggested_bounty" type="text" inputmode="decimal" maxlength="16" data-testid="bp-bounty" :aria-invalid="bad === 'suggested_bounty' ? 'true' : 'false'" /></label>
    </div>
    <p class="bp-hint">{{ t('backlog.propose.bountyHint', 'A plain number: nothing is held until a decider schedules the item.') }}</p>

    <label class="bp-field"><span>{{ t('backlog.propose.template', 'Work type template version (optional)') }}</span>
      <input v-model.trim="f.template_version_id" type="text" maxlength="48" spellcheck="false" data-testid="bp-template" placeholder="ctpv_..."
        :aria-invalid="bad === 'template_version_id' ? 'true' : 'false'" /></label>
    <label class="bp-check"><input v-model="f.security_sensitive" type="checkbox" data-testid="bp-sensitive" />
      {{ t('backlog.propose.sensitive', 'Security-sensitive: only its deciders see it until its fix ships') }}</label>

    <p v-if="bad" class="bp-error" role="alert" data-testid="bp-bad">{{ badWords }}</p>
    <p v-if="error" class="bp-error" role="alert" data-testid="bp-error">{{ error }}</p>
    <div class="bp-acts">
      <button type="submit" class="bp-btn primary" :disabled="sending" data-testid="bp-submit">{{ t('backlog.propose.submit', 'Propose') }}</button>
      <button type="button" class="bp-btn" data-testid="bp-cancel" @click="emit('cancel')">{{ t('backlog.propose.cancel', 'Cancel') }}</button>
    </div>
  </form>
</template>

<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { proposeItem, refusalOf, type BacklogItem } from '@/services/api/backlog'
import { KINDS, SIZES, proposalBody, type ProposeForm } from '@/services/backlog/view'
import { useBacklogWords } from '@/services/backlog/words'

const props = defineProps<{ organizations: Array<{ id: string; name: string | null }> }>()
const emit = defineEmits<{ (e: 'done', item: BacklogItem): void; (e: 'cancel'): void }>()
const { t } = useI18n()
const { kindWord, sizeWord } = useBacklogWords()

const f = reactive<ProposeForm>({ scope: 'protocol', organization_id: props.organizations[0]?.id || '', code_distribution: '', title: '', problem: '', proof: '',
  paths: '', kind: 'code', size: 'S', suggested_bounty: '', security_sensitive: false, template_version_id: '' })
const bad = ref<keyof ProposeForm | ''>('')
const error = ref('')
const sending = ref(false)
const badWords = computed(() => ({
  title: t('backlog.propose.needTitle', 'Give it a title.'),
  problem: t('backlog.propose.needProblem', 'Say what is wrong.'),
  proof: t('backlog.propose.needProof', 'Say what proves it done.'),
  organization_id: t('backlog.propose.needOrg', 'Choose the organization.'),
  suggested_bounty: t('backlog.propose.badBounty', 'The suggested bounty is a plain number, zero or more.'),
  template_version_id: t('backlog.propose.badTemplate', 'A template version id reads ctpv_ followed by its letters.'),
} as Record<string, string>)[bad.value] || '')

async function submit() {
  error.value = ''
  const c = proposalBody(f)
  if (!c.ok) { bad.value = c.field; return }
  bad.value = ''
  sending.value = true
  try {
    emit('done', await proposeItem(c.body))
  } catch (e) {
    error.value = refusalOf(e).sentence || t('backlog.actError', 'That did not go through; try again.')
  } finally {
    sending.value = false
  }
}
</script>

<style scoped>
.bp { display: grid; gap: 10px; margin: 0 0 16px; padding: 14px 16px; border: 1px solid rgba(var(--nc-primary-rgb, 0, 210, 210), .22); border-radius: 10px; background: rgba(255, 255, 255, .02); }
.bp h3 { margin: 0; font-size: 16px; }
.bp-scope { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin: 0; padding: 0; border: 0; }
.bp-scope legend { float: left; margin-right: 6px; color: #8b97a8; font-size: 13px; }
.bp-field { display: grid; gap: 4px; font-size: 13px; color: #8b97a8; }
.bp-field input, .bp-field textarea, .bp-field select, .bp-scope select, .bp-scope input[type="text"] { min-height: 34px; padding: 6px 10px; border-radius: 6px;
  border: 1px solid rgba(var(--nc-primary-rgb, 0, 210, 210), .22); background: rgba(0, 0, 0, .25); color: #e8eaed; font: inherit; }
.bp-field [aria-invalid="true"] { border-color: #ff9b8a; }
.bp-row { display: grid; gap: 10px; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); }
.bp-hint { margin: -4px 0 0; color: #8b97a8; font-size: 12px; }
.bp-check { display: flex; gap: 8px; align-items: center; font-size: 13px; }
.bp-error { margin: 0; color: #ff9b8a; }
.bp-acts { display: flex; gap: 10px; }
.bp-btn { min-height: 34px; padding: 0 14px; border-radius: 6px; border: 1px solid rgba(var(--nc-primary-rgb, 0, 210, 210), .35); background: none;
  color: var(--nc-primary, #00d2d2); font: inherit; font-weight: 600; cursor: pointer; }
.bp-btn.primary { background: var(--nc-primary, #00d2d2); color: #04141a; border-color: transparent; }
.bp-btn:disabled { opacity: .5; cursor: default; }
</style>
