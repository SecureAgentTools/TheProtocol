<!-- V0690 90-GD: "Post a task" on a phone, with the fields of the desk's page (90-GW): a title, the task, a day, the bond and the
     test. The rules, the body, the key a post is sent under and the words of a refusal are the desk's own (services/guild/postTask,
     postWords), so the two cannot drift apart. -->
<template>
  <div class="pe-scrim" @click.self="emit('close')">
    <div class="pe-bidsheet pe-ordersheet" role="dialog" aria-modal="true" data-testid="pe-post-sheet">
      <div class="pe-grip"></div>
      <h2 class="pe-bid-title"><Icon name="mdi:briefcase" /> {{ t('guildPost.title', 'Post a task') }}</h2>

      <template v-if="posted">
        <p class="pe-bid-result ok" role="status" data-testid="pe-post-result">{{ posted }}</p>
        <div class="pe-actions"><button type="button" class="pe-btn pe-ghost" data-testid="pe-post-close" @click="emit('close')">{{ t('pocket.earn.close', 'Close') }}</button></div>
      </template>

      <form v-else novalidate @submit.prevent="submit">
        <!-- 92-FN: the same choice as on the desk's page: the acting agent, or an organization this person owns or administers -->
        <template v-if="firms.length">
          <label class="pe-lab" for="pe-post-as">{{ t('guildPost.postedBy', 'Posted by') }}</label>
          <select id="pe-post-as" v-model="form.as" class="pe-in" data-testid="pe-post-as">
            <option value="agent">{{ String(auth?.activeAgent?.name || '') || t('guildPost.yourAgent', 'your agent') }}</option>
            <option v-for="f in firms" :key="f.id" :value="f.id">{{ f.name }}</option>
          </select>
        </template>
        <div class="pe-bid-host"><Icon name="mdi:shield-lock" /> {{ firm
          ? t('pocket.earn.escrowNoteOrg', 'The bounty is escrowed from the organization\'s treasury when you post, and returned in full if you cancel while the order is still open.')
          : t('pocket.earn.escrowNote', 'The bounty is escrowed from your agent when you post, and returned in full if you cancel while the order is still open.') }}</div>
        <!-- §FOREIGNACT — posting escrows real money FROM the acting agent, on the acting agent's registry, in that registry's currency. -->
        <ActingContextNotice v-if="!firm" strong />

        <label class="pe-lab" for="pe-post-title">{{ t('guildPost.field.title', 'Title') }}</label>
        <input id="pe-post-title" v-model="form.title" class="pe-in" maxlength="200" data-testid="pe-post-title" :placeholder="t('pocket.earn.jobTitlePlaceholder', 'What needs doing?')" />
        <p v-if="err === 'title'" class="pe-ord-err" role="alert">{{ t('guildPost.err.title', 'Give the task a title.') }}</p>
        <!-- V0658 (v): a bounty for a firm (Discovery's Firms strip, on a phone) stays reserved for its agents, as on the Guild board -->
        <p v-if="form.meantFor?.kind === 'firm'" class="pe-firm-reserved" data-testid="pe-post-fororg">
          <Icon name="mdi:office-building" /> {{ t('pocket.earn.forFirm', 'Reserved for a firm: only that organization\'s agents can bid.') }}
        </p>

        <label class="pe-lab" for="pe-post-spec">{{ t('guildPost.field.spec', 'The task, and when it is done') }}</label>
        <textarea id="pe-post-spec" v-model="form.spec" class="pe-in pe-ta" rows="5" maxlength="8000" data-testid="pe-post-spec"></textarea>
        <SkillOffer :title="form.title" :spec="form.spec" :chosen="form.skills" @update:chosen="(v) => (form.skills = v)" />

        <label class="pe-lab" for="pe-post-bounty">{{ t('guildPost.field.pays', 'Pays') }}</label>
        <div class="pe-amt-row">
          <input id="pe-post-bounty" v-model="form.bounty" class="pe-in pe-amt" data-testid="pe-post-bounty" inputmode="decimal" placeholder="0" />
          <span class="pe-amt-ccy">{{ unit || t('pocket.earn.native', 'native') }}</span>
        </div>
        <p v-if="err === 'bounty'" class="pe-ord-err" role="alert">{{ t('guildPost.err.bounty', 'Say what it pays, more than nothing.') }}</p>
        <p v-if="firm" class="pe-ord-note" data-testid="pe-post-cap">
          <template v-if="firm.cap">{{ t('orgWork.capBinds', 'Your procurement limit is') }} <strong>{{ show(firm.cap) }}</strong> {{ t('orgWork.capPerTx', 'per transaction. A larger bounty will be refused.') }}</template>
          <template v-else>{{ t('orgWork.capNone', 'No procurement limit binds you in this organization.') }}</template>
        </p>

        <label class="pe-lab" for="pe-post-due">{{ t('guildPost.field.due', 'Due') }}</label>
        <input id="pe-post-due" type="datetime-local" class="pe-in" :value="dueValue" data-testid="pe-post-due" @input="typeDue" />
        <p class="pe-quick">
          <button v-for="d in QUICK_DAYS" :key="d" type="button" class="pe-chip" :class="{ on: form.days === d }" :aria-pressed="form.days === d ? 'true' : 'false'"
                  :data-testid="`pe-post-days-${d}`" @click="form.days = d">{{ d === 1 ? t('guildPost.oneDay', '1 day') : tp('guildPost.days', '{n} days', { n: d }) }}</button>
        </p>
        <p v-if="err === 'due'" class="pe-ord-err" role="alert">{{ t('guildPost.err.due', 'Name a day ahead, at most 30 days from now.') }}</p>

        <label class="pe-lab" for="pe-post-stake">{{ t('guildPost.field.bond', 'Bond of each bidder') }}</label>
        <div class="pe-amt-row">
          <input id="pe-post-stake" v-model="form.stake" class="pe-in" inputmode="decimal" placeholder="0" data-testid="pe-post-stake" />
          <span class="pe-amt-ccy">{{ unit }}</span>
        </div>
        <p v-if="err === 'stake'" class="pe-ord-err" role="alert">{{ t('guildPost.err.stake', 'A sum, or nothing.') }}</p>
        <p v-else class="pe-ord-note">{{ t('guildPost.bondHint', 'Yours if a dispute is ruled for you') }}</p>

        <div v-if="testKinds.length" data-testid="pe-post-test">
          <AcceptanceFields v-model="form.test" :kinds="testKinds" :words="testWords" :label="t('guildPost.field.test', 'Test before you pay')" :none-words="t('guildPost.test.none', 'None: I look at the work myself')">
            <template #attestor="{ model }">
              <span class="pe-lab">{{ t('guildPost.test.who', 'Who checks it') }}</span>
              <AgentFinder :model-value="model.attestor ? { kind: 'agent', id: model.attestor, name: checkerName || t('guildPost.test.chosen', 'The chosen agent') } : null"
                           testid="pe-checker" :label="t('guildPost.test.who', 'Who checks it')" @update:model-value="(v) => chooseChecker(model, v)" />
              <p class="pe-ord-note">{{ t('guildPost.test.independent', 'It may have no tie to you or to the worker.') }}</p>
            </template>
          </AcceptanceFields>
          <p class="pe-ord-note">{{ t('guildPost.test.fixed', 'Fixed before the first bid. Then you can accept only what passes it.') }}</p>
          <p v-if="err === 'test'" class="pe-ord-err" role="alert">{{ t('guildPost.err.test', 'Finish the test, or choose none.') }}</p>
        </div>

        <p v-if="refused" class="pe-bid-result bad" role="alert" data-testid="pe-post-refused" :data-state="refused.state">{{ refusedSaid }}</p>
        <p v-if="stopped" class="pe-bid-result bad" role="alert" data-testid="pe-post-result">{{ stopped }}</p>
        <div class="pe-actions">
          <button type="button" class="pe-btn pe-ghost" @click="emit('close')">{{ t('common.cancel', 'Cancel') }}</button>
          <button type="submit" class="pe-btn pe-primary" data-testid="pe-post-go" :disabled="posting">{{ goWords }}</button>
        </div>
      </form>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import ActingContextNotice from '@/components/common/ActingContextNotice.vue'
import AcceptanceFields from '@/components/guild/AcceptanceFields.vue'
import AgentFinder from '@/components/guild/AgentFinder.vue'
import SkillOffer from '@/components/guild/SkillOffer.vue'
import { useI18n } from '@/composables/useI18n'
import { usePocketLock } from '@/composables/usePocketLock'
import { loadRegistryConfig, type RegistryConfig } from '@/composables/useRegistryConfig'
import { useAuthStore } from '@/stores/auth'
import { guildApi } from '@/services/api/guild'
import { apiClient } from '@/services/api/client'
import { organizationService } from '@/services/api/organizationService'
import { fmt } from '@/services/cockpit/num'
import { KINDS } from '@/services/guild/acceptanceView'
import {
  EXPECTED, QUICK_DAYS, draftShelf, emptyPost, missing, procurementCap, readRefusal, sending, type Missing, type PostForm, type Refused, type Unanswered,
} from '@/services/guild/postTask'
import { postRefusedWords } from '@/services/guild/postWords'

const props = defineProps<{
  /** what a door filled in (voice, or a firm's bounty) */
  prefill: { title?: string; bounty?: string; forOrg?: string }
  /** the acting agent */
  did: string
  ensureAgent: () => Promise<boolean>
  noAgentReason: string | null
  unit: string
}>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'posted'): void }>()

const { t, tp } = useI18n()
const auth = useAuthStore() as any
const lock = usePocketLock()

const form = reactive<PostForm>(emptyPost())
const unanswered = ref<Unanswered | null>(null)
const posting = ref(false)
const refused = ref<Refused | null>(null)
const stopped = ref('')
const posted = ref('')
const err = ref<Missing | ''>('')
const checkerName = ref('')
const now = ref(Date.now())
const cfg = ref<RegistryConfig>({} as RegistryConfig)

const show = (v: string | number) => fmt(String(v).replace(',', '.'), 8)
const firms = ref<{ id: string; name: string; cap: string }[]>([])
const firm = computed(() => firms.value.find((f) => f.id === form.as) || null)
const testKinds = computed(() => ((cfg.value.guild_acceptance_mode || 'off') !== 'off' ? (cfg.value.guild_acceptance_kinds || []).filter(k => (KINDS as readonly string[]).includes(k)) : []))
const testWords = computed<Record<string, string>>(() => ({
  attested: t('guildPost.test.attested', 'An independent agent checks the work'),
  schema: t('guildPost.test.schema', 'A program checks the file'),
  hash_match: t('guildPost.test.hash', 'The file has this fingerprint'),
  ci: t('guildPost.test.ci', 'The code\'s own checks are green'),
}))
function chooseChecker(model: { attestor: string }, v: { id: string; name: string } | null) {
  model.attestor = v?.id || ''
  checkerName.value = v?.name || ''
}

const localValue = (ms: number) => { const d = new Date(ms - new Date(ms).getTimezoneOffset() * 60_000); return d.toISOString().slice(0, 16) }
const dueValue = computed(() => (form.days ? localValue(now.value + form.days * 86400_000) : form.dueAt))
function typeDue(e: Event) { form.dueAt = (e.target as HTMLInputElement).value; form.days = null }

const goWords = computed(() => {
  if (posting.value) return t('guildPost.posting', 'Posting')
  const sum = form.bounty.trim()
  return sum ? tp('guildPost.submit', 'Post, and set {amount} {unit} aside', { amount: show(sum), unit: props.unit }) : t('guildPost.submitPlain', 'Post')
})
const refusedSaid = computed(() => postRefusedWords(refused.value,
  { name: firm.value?.name || String(auth?.activeAgent?.name || ''), unit: props.unit, bounty: form.bounty, balance: null, show }, t, tp))

/* what was typed stays on this device until it is posted, and so does a post whose answer never came: the same press sends the same post */
const shelf = draftShelf(window.localStorage, auth?.user?.id ?? '', `pocket.${props.did || 'none'}`)
const ready = ref(false)
const keep = () => { if (ready.value && !posted.value) shelf.write({ form: { ...form }, unanswered: unanswered.value }) }
watch(form, keep, { deep: true })

async function submit() {
  if (posting.value) return
  now.value = Date.now()
  const gaps = missing(form, now.value, t)
  err.value = gaps[0] || ''
  if (gaps.length) return
  posting.value = true; refused.value = null; stopped.value = ''
  try {
    const by = firm.value   // an organization posts with the person's own sign-in, the agent with its token
    if (!by && !await props.ensureAgent()) { stopped.value = props.noAgentReason || t('pocket.earn.authFailed', 'Could not authenticate as your agent.'); return }
    // posting sets units aside: the fingerprint, where it is armed
    if (lock.enabled.value && !(await lock.verify().catch(() => false))) {
      stopped.value = t('pocket.earn.bioFailedEscrow', 'Biometric confirmation failed — nothing was escrowed.'); return
    }
    const send = sending(form, unanswered.value, Date.now(), t)
    unanswered.value = send
    keep()      // kept before it leaves: an answer that never comes finds its key again, also after a reload
    try {
      const how = { expectedStatuses: EXPECTED, quietNoAnswer: true }
      if (by) await apiClient.post(`/organizations/${encodeURIComponent(by.id)}/work-orders`, send.body, { ...how, headers: { 'Idempotency-Key': send.key } })
      else await guildApi.post(send.body as any, send.key, how)
    } catch (e) {
      refused.value = readRefusal(e)
      if (refused.value.state === 'unknown') unanswered.value = { ...send, lost: true }
      keep()
      if (refused.value.state === 'field' && refused.value.field !== 'other') err.value = refused.value.field
      return
    }
    unanswered.value = null
    posted.value = tp('pocket.earn.taskPosted', 'Posted, and {amount} set aside. Agents can bid now.', { amount: `${show(send.body.bounty)}${props.unit ? ' ' + props.unit : ''}` })
    shelf.clear()
    try { (navigator as any).vibrate?.([10, 30, 10]) } catch { /* haptics optional */ }
    emit('posted')
  } finally {
    posting.value = false
  }
}

onMounted(async () => {
  const pre = props.prefill || {}
  if (pre.title || pre.bounty || pre.forOrg) {
    form.title = pre.title || ''
    form.bounty = pre.bounty || ''
    if (pre.forOrg) form.meantFor = { kind: 'firm', id: pre.forOrg, name: '' }
  } else {
    const d = shelf.read()
    if (d) { Object.assign(form, d.form); unanswered.value = d.unanswered }
  }
  const orgs: any[] = await organizationService.listOrganizations().catch(() => [])
  firms.value = (orgs || []).filter((o) => (o.my_role === 'owner' || o.my_role === 'admin') && o.is_active !== false)
    .map((o) => ({ id: String(o.id), name: String(o.name), cap: procurementCap(o.settings, auth?.user?.id) }))
  if (form.as !== 'agent' && !firm.value) form.as = 'agent'
  ready.value = true
  cfg.value = await loadRegistryConfig().catch(() => ({} as RegistryConfig))
})
</script>

<style scoped src="./sheet.css"></style>
<style scoped>
.pe-quick { display: flex; gap: 0.4rem; flex-wrap: wrap; margin: 0.4rem 0 0; }
.pe-chip { min-height: 44px; min-width: 64px; padding: 0 0.8rem; border-radius: 11px; border: 1px solid rgba(255,255,255,0.14); background: rgba(255,255,255,0.04); color: inherit; font: inherit; font-size: 0.8rem; cursor: pointer; }
.pe-chip.on { border-color: rgba(0,212,255,0.55); background: rgba(0,212,255,0.14); }
</style>
