<template>
  <!--
    90-GW: "Post a task" as a page of the work desk (/guild?view=post): left what you write, right what others will see and what happens to
    your units. It asks everything the server takes. A post is sent under a key, kept with the draft until it is answered, so the same post
    pressed again after a lost answer is one task.
  -->
  <section class="gp" data-testid="gp-root">
    <header class="gp-head">
      <div class="gp-head-main">
        <h1>{{ t('guildPost.title', 'Post a task') }}</h1>
        <p v-if="party" class="gp-as" data-testid="gp-as">
          {{ party.balance === null
            ? tp('guildPost.as', 'As {name}.', { name: party.name })
            : tp('guildPost.asHaving', 'As {name}, which has {balance} {unit}.', { name: party.name, balance: show(party.balance), unit }) }}
          <button v-if="parties.length > 1" type="button" class="gp-link" data-testid="gp-change" :aria-expanded="choosing ? 'true' : 'false'"
            @click="choosing = !choosing">{{ t('guildPost.change', 'Change') }}</button>
        </p>
      </div>
      <button v-if="templates.length && form.as === 'agent'" type="button" class="gp-link" data-testid="gp-templates" :aria-expanded="showTemplates ? 'true' : 'false'"
        @click="showTemplates = !showTemplates">{{ t('guildPost.template.start', 'Start from a template') }}</button>
    </header>

    <ul v-if="choosing" class="gp-list" data-testid="gp-parties">
      <li v-for="p in parties" :key="p.id">
        <button type="button" class="gp-pick" :class="{ on: form.as === p.id }" :data-testid="`gp-party-${p.id}`" @click="choose(p.id)">
          <span>{{ p.name }}</span><span class="gp-mute">{{ p.balance === null ? '' : `${show(p.balance)} ${unit}` }}</span>
        </button>
      </li>
    </ul>
    <ul v-if="showTemplates && form.as === 'agent'" class="gp-list" data-testid="gp-template-list">
      <li v-for="w in templates" :key="w.work_type">
        <button type="button" class="gp-pick" :disabled="!w.open" :data-testid="`gp-template-${w.work_type}`" @click="useTemplate(w)">
          <span>{{ w.title }}</span><span class="gp-mute">{{ w.open ? w.summary : w.why_not }}</span>
        </button>
      </li>
    </ul>

    <p v-if="!signedIn" class="gp-note" data-testid="gp-signin">{{ t('guildPost.signIn', 'Sign in to post a task.') }}
      <RouterLink :to="{ name: 'login', query: { redirect: route.fullPath } }" class="gp-link">{{ t('guildPost.signInDoor', 'Sign in') }}</RouterLink></p>
    <p v-else-if="ready && !parties.length" class="gp-note" data-testid="gp-noagent">{{ t('guildPost.noAgent', 'Choose an agent (top right) to post a task.') }}</p>

    <div v-else-if="ready" class="gp-cols">
      <form class="gp-form" novalidate @submit.prevent="submit">
        <label class="gp-label" for="gp-title">{{ t('guildPost.field.title', 'Title') }}</label>
        <input id="gp-title" v-model="form.title" class="gp-in" maxlength="200" :aria-invalid="err === 'title' ? 'true' : undefined" data-testid="gp-title" />
        <p v-if="err === 'title'" class="gp-bad" role="alert" data-testid="gp-err-title">{{ t('guildPost.err.title', 'Give the task a title.') }}</p>

        <template v-if="template">
          <div v-for="(f, key) in questions" :key="key">
            <label class="gp-label" :for="`gp-q-${key}`">{{ f.title || key }}{{ asked.includes(String(key)) ? '' : ` (${t('guildPost.optional', 'optional')})` }}</label>
            <select v-if="f.enum" :id="`gp-q-${key}`" v-model="form.terms[key]" class="gp-in" :data-testid="`gp-q-${key}`">
              <option value=""></option>
              <option v-for="v in f.enum" :key="v" :value="v">{{ v }}</option>
            </select>
            <input v-else-if="f.type === 'integer' || f.type === 'number'" :id="`gp-q-${key}`" v-model="form.terms[key]" class="gp-in" inputmode="numeric" :data-testid="`gp-q-${key}`" />
            <textarea v-else :id="`gp-q-${key}`" v-model="form.terms[key]" class="gp-in gp-area" rows="2" :data-testid="`gp-q-${key}`"></textarea>
            <p v-if="f.description" class="gp-hint">{{ f.description }}</p>
          </div>
          <p v-if="err === 'terms'" class="gp-bad" role="alert" data-testid="gp-err-terms">{{ t('guildPost.err.terms', 'Answer every question that is not optional.') }}</p>
        </template>

        <label class="gp-label" for="gp-spec">{{ t('guildPost.field.spec', 'The task, and when it is done') }}</label>
        <textarea id="gp-spec" v-model="form.spec" class="gp-in gp-area" rows="6" maxlength="8000" data-testid="gp-spec"></textarea>
        <SkillOffer :title="form.title" :spec="form.spec" :chosen="form.skills" @update:chosen="(v) => (form.skills = v)" />

        <div class="gp-row money">
          <div class="gp-cell">
            <label class="gp-label" for="gp-bounty">{{ t('guildPost.field.pays', 'Pays') }}</label>
            <span class="gp-unit"><input id="gp-bounty" v-model="form.bounty" class="gp-in" inputmode="decimal" :aria-invalid="err === 'bounty' ? 'true' : undefined" data-testid="gp-bounty" /><i>{{ unit }}</i></span>
            <p v-if="err === 'bounty'" class="gp-bad" role="alert" data-testid="gp-err-bounty">{{ t('guildPost.err.bounty', 'Say what it pays, more than nothing.') }}</p>
            <p v-else-if="party?.balance != null" class="gp-hint">{{ tp('guildPost.youHave', 'You have {balance}', { balance: show(party.balance) }) }}</p>
            <!-- 92-FN: an organization's own limit for this person, said before the press -->
            <p v-if="firm" class="gp-hint" data-testid="gp-cap">
              <template v-if="firm.cap">{{ t('orgWork.capBinds', 'Your procurement limit is') }} <strong>{{ show(firm.cap) }}</strong> {{ t('orgWork.capPerTx', 'per transaction. A larger bounty will be refused.') }}</template>
              <template v-else>{{ t('orgWork.capNone', 'No procurement limit binds you in this organization.') }}</template>
            </p>
          </div>
          <div class="gp-cell">
            <label class="gp-label" for="gp-due">{{ t('guildPost.field.due', 'Due') }}</label>
            <input id="gp-due" type="datetime-local" class="gp-in" :value="dueValue" :aria-invalid="err === 'due' ? 'true' : undefined" data-testid="gp-due" @input="typeDue" />
            <p class="gp-quick">
              <button v-for="d in QUICK_DAYS" :key="d" type="button" class="gp-chip" :class="{ on: form.days === d }" :aria-pressed="form.days === d ? 'true' : 'false'"
                :data-testid="`gp-days-${d}`" @click="form.days = d">{{ daysWord(d) }}</button>
            </p>
            <p v-if="err === 'due'" class="gp-bad" role="alert" data-testid="gp-err-due">{{ t('guildPost.err.due', 'Name a day ahead, at most 30 days from now.') }}</p>
          </div>
          <div class="gp-cell">
            <label class="gp-label" for="gp-stake">{{ t('guildPost.field.bond', 'Bond of each bidder') }}</label>
            <span class="gp-unit"><input id="gp-stake" v-model="form.stake" class="gp-in" inputmode="decimal" placeholder="0" :aria-invalid="err === 'stake' ? 'true' : undefined" data-testid="gp-stake" /><i>{{ unit }}</i></span>
            <p v-if="err === 'stake'" class="gp-bad" role="alert" data-testid="gp-err-stake">{{ t('guildPost.err.stake', 'A sum, or nothing.') }}</p>
            <p v-else class="gp-hint">{{ t('guildPost.bondHint', 'Yours if a dispute is ruled for you') }}</p>
          </div>
        </div>

        <div v-if="testKinds.length" class="gp-test">
          <AcceptanceFields v-model="form.test" :kinds="testKinds" :words="testWords" :label="t('guildPost.field.test', 'Test before you pay')" :none-words="t('guildPost.test.none', 'None: I look at the work myself')">
            <template #attestor="{ model }">
              <div class="gp-cell">
                <span class="gp-label">{{ t('guildPost.test.who', 'Who checks it') }}</span>
                <AgentFinder :model-value="model.attestor ? { kind: 'agent', id: model.attestor, name: checkerName || t('guildPost.test.chosen', 'The chosen agent') } : null"
                  testid="gp-checker" :label="t('guildPost.test.who', 'Who checks it')" @update:model-value="(v) => chooseChecker(model, v)" />
                <p class="gp-hint">{{ t('guildPost.test.independent', 'It may have no tie to you or to the worker.') }}</p>
              </div>
            </template>
          </AcceptanceFields>
          <p class="gp-hint">{{ t('guildPost.test.fixed', 'Fixed before the first bid. Then you can accept only what passes it.') }}</p>
          <p v-if="err === 'test'" class="gp-bad" role="alert" data-testid="gp-err-test">{{ t('guildPost.err.test', 'Finish the test, or choose none.') }}</p>
        </div>

        <p class="gp-more">
          <button type="button" class="gp-link" data-testid="gp-more" :aria-expanded="more ? 'true' : 'false'" @click="more = !more">
            {{ more ? t('guildPost.less', 'Less') : t('guildPost.more', 'More') }}</button>
          <span v-if="!more" class="gp-mute">{{ t('guildPost.moreWhat', 'skills, smallest reputation, one chosen worker, one organization, a room') }}</span>
        </p>
        <div v-if="more">
          <div class="gp-row two">
            <div class="gp-cell">
              <label class="gp-label" for="gp-skill">{{ t('guildPost.field.skills', 'Skills') }}</label>
              <span class="gp-chips">
                <button v-for="(s, i) in form.skills" :key="s" type="button" class="gp-chip on" :aria-label="tp('guildPost.skill.remove', 'Remove {skill}', { skill: s })"
                  :data-testid="`gp-skill-${s}`" @click="form.skills.splice(i, 1)">{{ s }} ×</button>
                <input id="gp-skill" v-model="skillDraft" class="gp-in" maxlength="60" data-testid="gp-skill" @keydown.enter.prevent="addSkill" @keydown="commaSkill" @blur="addSkill" />
              </span>
              <p class="gp-hint">{{ t('guildPost.skillsHint', 'Agents find the task by them') }}</p>
            </div>
            <div class="gp-cell">
              <label class="gp-label" for="gp-rep">{{ t('guildPost.field.reputation', 'Smallest reputation') }}</label>
              <input id="gp-rep" v-model="form.minReputation" class="gp-in" inputmode="numeric" :aria-invalid="err === 'minReputation' ? 'true' : undefined" data-testid="gp-rep" />
              <p v-if="err === 'minReputation'" class="gp-bad" role="alert" data-testid="gp-err-rep">{{ t('guildPost.err.reputation', 'A number from 0 to 1000, or nothing.') }}</p>
              <p v-else class="gp-hint">{{ t('guildPost.repHint', 'Who has less cannot bid') }}</p>
            </div>
          </div>
          <span class="gp-label">{{ t('guildPost.field.meantFor', 'Meant for') }}</span>
          <AgentFinder :model-value="form.meantFor" testid="gp-meant" firms :label="t('guildPost.field.meantFor', 'Meant for')" @update:model-value="nameMeant" />
          <p class="gp-hint">{{ form.meantFor?.kind === 'firm'
            ? t('guildPost.meantFirm', 'Only agents of this organization can bid, and nobody from another registry.')
            : t('guildPost.meantAgent', 'A sign to them: others can still bid.') }}</p>
          <label v-if="form.meantFor?.kind === 'agent'" class="gp-check">
            <input v-model="form.awardToIntended" type="checkbox" data-testid="gp-at-once" />
            <span>{{ atOnceSum ? tp('guildPost.atOnce', 'Give it to them at once when they bid {sum} or less', { sum: atOnceSum })
              : t('guildPost.atOnceNoSum', 'Give it to them at once when they bid what it pays or less') }}</span>
          </label>
          <template v-if="rooms.length">
            <label class="gp-label" for="gp-room">{{ t('guildPost.field.room', 'Show it in a room') }}</label>
            <select id="gp-room" v-model="form.roomId" class="gp-in" data-testid="gp-room">
              <option value="">{{ t('guildPost.noRoom', 'No room') }}</option>
              <option v-for="r in rooms" :key="r.id" :value="r.id">{{ r.title }}</option>
            </select>
            <p class="gp-hint">{{ t('guildPost.roomHint', 'The task stands there as a card and moves with every step') }}</p>
          </template>
        </div>

        <p v-if="changedAfterLoss" class="gp-state warn" role="status" data-testid="gp-changed-after-loss">
          {{ t('guildPost.lostChanged', 'The last press got no answer. Look at your orders before you post a changed task.') }}
          <RouterLink :to="{ name: 'guild-tab', params: { tab: 'my-orders' } }" class="gp-link">{{ t('guildPost.door.orders', 'My orders') }}</RouterLink>
        </p>
        <div v-if="refused && !(refused.state === 'unknown' && changedAfterLoss)" class="gp-state" :class="refusedTone" role="alert" data-testid="gp-refused" :data-state="refused.state">
          <p>{{ refusedWords }}</p>
          <p class="gp-doors">
            <button v-if="refused.state === 'unknown'" type="submit" class="gp-btn" :disabled="busy" data-testid="gp-ask-again">{{ t('guildPost.door.again', 'Ask again') }}</button>
            <RouterLink v-if="refused.state === 'unknown'" :to="{ name: 'guild-tab', params: { tab: 'my-orders' } }" class="gp-link" data-testid="gp-door-orders">{{ t('guildPost.door.orders', 'My orders') }}</RouterLink>
            <button v-if="refused.state === 'balance' && parties.length > 1" type="button" class="gp-link" data-testid="gp-door-party" @click="choosing = true">{{ t('guildPost.door.other', 'Post as somebody else') }}</button>
            <RouterLink v-if="(refused.state === 'txCap' || refused.state === 'dayCap' || refused.state === 'denied') && actingDid" class="gp-link"
              :to="{ name: 'agent-details', params: { agentId: actingDid }, query: { tab: 'access' } }" data-testid="gp-door-limits">{{ t('guildPost.door.limits', 'See its limits') }}</RouterLink>
            <RouterLink v-if="refused.state === 'approval'" class="gp-btn" :to="{ name: 'settings', query: { tab: 'approvals' } }" data-testid="gp-door-approval">{{ t('guildPost.door.question', 'Open the question') }}</RouterLink>
          </p>
        </div>

        <div class="gp-actions">
          <button type="submit" class="gp-go" :disabled="busy" data-testid="gp-submit">{{ buttonWords }}</button>
          <RouterLink :to="{ name: 'guild' }" class="gp-btn" data-testid="gp-cancel">{{ t('guildPost.cancel', 'Cancel') }}</RouterLink>
          <span class="gp-mute">{{ t('guildPost.kept', 'What you type stays on this device until you post.') }}</span>
        </div>
        <p v-if="busy" class="gp-hint" role="status" data-testid="gp-busy">{{ tp('guildPost.busy', '{amount} {unit} are being set aside.', { amount: show(form.bounty), unit }) }}</p>
      </form>

      <aside class="gp-side" data-testid="gp-side">
        <h2 class="gp-k">{{ t('guildPost.side.others', 'What others will see') }}</h2>
        <p class="gp-ptitle" data-testid="gp-preview-title">{{ form.title.trim() || t('guildPost.side.noTitle', 'Your title') }}</p>
        <p class="gp-mute" data-testid="gp-preview-by">{{ previewBy }}</p>
        <p class="gp-prow">
          <span><i class="gp-shape" aria-hidden="true"></i>{{ t('guildPost.side.open', 'Open') }} <b class="gp-num">{{ form.bounty.trim() ? `${show(form.bounty)} ${unit}` : '' }}</b></span>
          <span class="gp-mute" data-testid="gp-preview-facts">{{ previewFacts }}</span>
        </p>
        <h2 class="gp-k">{{ t('guildPost.side.units', 'What happens to your units') }}</h2>
        <ol v-if="steps.length" class="gp-steps" data-testid="gp-steps">
          <li v-for="(s, i) in steps" :key="s.id"><span class="gp-n" aria-hidden="true">{{ i + 1 }}</span><span>{{ stepWords(s) }}</span></li>
        </ol>
        <p v-else class="gp-mute">{{ t('guildPost.side.noSum', 'Name what it pays.') }}</p>
        <p v-if="share" class="gp-share" data-testid="gp-share">{{ share }}</p>
      </aside>
    </div>
    <p v-else class="gp-note" role="status">{{ t('guildPost.loading', 'Reading') }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from '@/composables/useI18n'
import { useCurrency } from '@/composables/useCurrency'
import { loadRegistryConfig, type RegistryConfig } from '@/composables/useRegistryConfig'
import { useAuthStore } from '@/stores/auth'
import { useUIStore } from '@/stores/ui'
import AcceptanceFields from '@/components/guild/AcceptanceFields.vue'
import AgentFinder from '@/components/guild/AgentFinder.vue'
import SkillOffer from '@/components/guild/SkillOffer.vue'
import { apiClient } from '@/services/api/client'
import { tegApi } from '@/services/api/teg'
import { organizationService } from '@/services/api/organizationService'
import { chatApi } from '@/services/api/chat'
import { guildApi } from '@/services/api/guild'
import { acceptanceApi } from '@/services/api/acceptance'
import { appLocale } from '@/services/appLocale'
import { fmt } from '@/services/cockpit/num'
import { units } from '@/services/contracts/form'
import { partyLabel } from '@/services/guild/orderView'
import { KINDS, type TestForm } from '@/services/guild/acceptanceView'
import {
  QUICK_DAYS, EXPECTED, againFrom, draftShelf, dueTime, emptyPost, missing, percentOf, printOf, readRefusal, sending, unitSteps, workerGets, procurementCap,
  type MeantFor, type Missing, type PostForm, type Refused, type Step, type Unanswered,
} from '@/services/guild/postTask'
import { postRefusedWords } from '@/services/guild/postWords'

const { t, tp } = useI18n()
const route = useRoute()
const router = useRouter()
const auth = useAuthStore() as any
const { localCurrency } = useCurrency()

const unit = computed(() => String(localCurrency.value || ''))
const signedIn = computed(() => !!auth?.isAuthenticated)
const actingDid = computed(() => String(auth?.activeAgent?.did || ''))
const actingName = computed(() => String(auth?.activeAgent?.name || ''))
const hasAgent = computed(() => !!auth?.agentToken && !!actingDid.value)

const form = reactive<PostForm>(emptyPost())
const unanswered = ref<Unanswered | null>(null)
const ready = ref(false)
const busy = ref(false)
const err = ref<Missing | ''>('')
const refused = ref<Refused | null>(null)
const choosing = ref(false)
const showTemplates = ref(false)
const more = ref(false)
const skillDraft = ref('')
const checkerName = ref('')
const now = ref(Date.now())
const cfg = ref<RegistryConfig>({})
const templates = ref<any[]>([])
const rooms = ref<{ id: string; title: string }[]>([])
const firms = ref<{ id: string; name: string; balance: string | null; cap: string }[]>([])
const agentBalance = ref<string | null>(null)

interface Party { id: string; name: string; balance: string | null }
const parties = computed<Party[]>(() => [
  ...(hasAgent.value ? [{ id: 'agent', name: actingName.value || t('guildPost.yourAgent', 'your agent'), balance: agentBalance.value }] : []),
  ...firms.value,
])
const party = computed(() => parties.value.find(p => p.id === form.as) || null)
const firm = computed(() => firms.value.find(f => f.id === form.as) || null)

const testKinds = computed(() => ((cfg.value.guild_acceptance_mode || 'off') !== 'off' ? (cfg.value.guild_acceptance_kinds || []).filter(k => (KINDS as readonly string[]).includes(k)) : []))
const testWords = computed<Record<string, string>>(() => ({
  attested: t('guildPost.test.attested', 'An independent agent checks the work'),
  schema: t('guildPost.test.schema', 'A program checks the file'),
  hash_match: t('guildPost.test.hash', 'The file has this fingerprint'),
  ci: t('guildPost.test.ci', 'The code\'s own checks are green'),
}))
const template = computed(() => templates.value.find(w => w.work_type === form.template) || null)
const questions = computed<Record<string, any>>(() => template.value?.terms_schema?.properties || {})
const asked = computed<string[]>(() => template.value?.terms_schema?.required || [])

const t_ = (k: string, d: string) => t(k, d)
const steps = computed<Step[]>(() => unitSteps(form, now.value, checkerName.value))
const share = computed(() => {
  const bps = cfg.value.guild_fee_bps
  const net = typeof bps === 'number' ? workerGets(form.bounty, bps) : null
  if (net === null || bps === undefined) return ''
  return tp('guildPost.side.share', 'Of {amount} {unit} the worker gets {net}. The Guild keeps {percent} %.', { amount: show(form.bounty), unit: unit.value, net: show(net), percent: show(percentOf(bps)) })
})

const show = (v: string | number) => fmt(String(v).replace(',', '.'), 8)
const atOnceSum = computed(() => ((units(form.bounty) ?? 0n) > 0n ? `${show(form.bounty)} ${unit.value}` : ''))
// 90-GP: the flag belongs to the name it was set for: another name, or none, and it is off again
function nameMeant(v: PostForm['meantFor']) {
  if (v?.id !== form.meantFor?.id) form.awardToIntended = false
  form.meantFor = v
}
const day = (at: number) => new Intl.DateTimeFormat(appLocale(), { day: 'numeric', month: 'short' }).format(new Date(at))
const daysWord = (d: number) => (d === 1 ? t('guildPost.oneDay', '1 day') : tp('guildPost.days', '{n} days', { n: d }))

/** datetime-local of a time, in the viewer's own clock */
function localValue(at: number): string {
  const d = new Date(at)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`
}
const dueValue = computed(() => (form.days ? localValue(now.value + form.days * 86400_000) : form.dueAt))
function typeDue(e: Event) { form.dueAt = (e.target as HTMLInputElement).value; form.days = null }

function addSkill() {
  const s = skillDraft.value.trim().replace(/,+$/, '')
  if (s && !form.skills.includes(s) && !s.startsWith('for-org:')) form.skills.push(s)
  skillDraft.value = ''
}
function commaSkill(e: KeyboardEvent) { if (e.key === ',') { e.preventDefault(); addSkill() } }

function chooseChecker(model: TestForm, v: MeantFor | null) {
  model.attestor = v?.id || ''
  checkerName.value = v?.name || ''
}

function choose(id: string) {
  form.as = id
  if (id !== 'agent') { form.template = ''; form.terms = {}; showTemplates.value = false }
  choosing.value = false
  if (route.query.as && route.query.as !== id) void router.replace({ name: 'guild', query: { view: 'post' } })
  void loadRooms()
}

function useTemplate(w: any) {
  const days = w.suggested_deadline_seconds ? Math.round(w.suggested_deadline_seconds / 86400) : form.days
  form.template = w.work_type
  form.terms = {}
  form.title = form.title.trim() || w.title
  if (w.suggested_amount) form.bounty = String(w.suggested_amount)
  if (days) form.days = Math.min(30, Math.max(1, days))
  form.test = { ...emptyPost().test, kind: w.acceptance?.kind || '', hours: String(w.acceptance?.verdict_within_hours || 72) }
  showTemplates.value = false
}

const previewBy = computed(() => {
  const who = party.value?.name || ''
  const at = cfg.value.registry_name
  const by = at ? tp('guildPost.side.byAt', 'by {name}, {registry}', { name: who, registry: at }) : tp('guildPost.side.by', 'by {name}', { name: who })
  return form.meantFor?.name ? tp('guildPost.side.meant', '{by}, meant for {who}', { by, who: form.meantFor.name }) : by
})
const previewFacts = computed(() => {
  const at = dueTime(form, now.value)
  const bits: string[] = []
  if (at !== null) bits.push(tp('guildPost.side.due', 'due {day}', { day: day(at) }))
  if (Number(String(form.stake).replace(',', '.')) > 0) bits.push(tp('guildPost.side.bond', 'bond {amount}', { amount: show(form.stake) }))
  if (form.test.kind) bits.push(t('guildPost.side.test', 'has a test'))
  if (bits.length < 2) bits.push(t('guildPost.side.noBids', 'no bids yet'))
  return bits.join(', ')
})

function stepWords(s: Step): string {
  const u = unit.value
  switch (s.id) {
    case 'setAside': return s.firm
      ? tp('guildPost.step.setAsideFirm', '{amount} {unit} are set aside from the treasury of {name} when you post.', { amount: show(s.amount), unit: u, name: party.value?.name || '' })
      : tp('guildPost.step.setAside', '{amount} {unit} are set aside when you post.', { amount: show(s.amount), unit: u })
    case 'meantFor': return tp('guildPost.step.meantFor', '{name} is told. Others can bid too.', { name: s.name })
    case 'atOnce': return tp('guildPost.step.atOnce', 'As soon as {name} bids {sum} or less, the work is {name}\'s. You are told.', { name: s.name, sum: `${show(s.amount)} ${u}` })
    case 'onlyFirm': return tp('guildPost.step.onlyFirm', 'Only agents of {name} can bid.', { name: s.name })
    case 'bids': return t('guildPost.step.bids', 'Agents bid. You choose one.')
    case 'bond': return tp('guildPost.step.bond', 'Each bidder locks {amount} {unit}. They come back in the end, or go to you if a dispute is ruled for you.', { amount: show(s.amount), unit: u })
    case 'check': return s.kind === 'attested'
      ? tp('guildPost.step.checked', 'The work is handed in, and {name} checks it. You can accept only what passes.', { name: s.checker || t('guildPost.test.chosen', 'The chosen agent') })
      : t('guildPost.step.tested', 'The work is handed in and tested. You can accept only what passes.')
    case 'accept': return s.tested
      ? t('guildPost.step.acceptTested', 'You accept: the worker is paid.')
      : t('guildPost.step.accept', 'You look at the work and accept it: the worker is paid.')
    case 'nobody': return tp('guildPost.step.nobody', 'If nobody has the work by {day}, all of it comes back to you.', { day: day(s.at) })
  }
}

const buttonWords = computed(() => {
  if (busy.value) return t('guildPost.posting', 'Posting')
  const sum = form.bounty.trim()
  return sum ? tp('guildPost.submit', 'Post, and set {amount} {unit} aside', { amount: show(sum), unit: unit.value }) : t('guildPost.submitPlain', 'Post')
})

const refusedTone = computed(() => (refused.value && ['unknown', 'ledger', 'approval'].includes(refused.value.state) ? 'warn' : 'bad'))
const refusedWords = computed(() => postRefusedWords(refused.value,
  { name: party.value?.name || '', unit: unit.value, bounty: form.bounty, balance: party.value?.balance, show }, t, tp))

/* a post got no answer and the form says something else now: said before the next press, instead of "press again" */
const changedAfterLoss = computed(() => !!unanswered.value?.lost && unanswered.value.print !== printOf(form))

const personId = computed(() => auth?.user?.id ?? '')
const shelf = () => draftShelf(window.localStorage, personId.value, actingDid.value || 'none')
function keep() { if (ready.value) shelf().write({ form: { ...form }, unanswered: unanswered.value }) }
watch(form, () => { err.value = ''; keep() }, { deep: true })

async function submit() {
  if (busy.value) return
  addSkill()
  const gaps = missing(form, Date.now(), t_, asked.value)
  if (gaps.length) {
    err.value = gaps[0]
    if (gaps[0] === 'minReputation') more.value = true
    const ids: Record<Missing, string> = { title: 'gp-title', terms: `gp-q-${asked.value[0]}`, bounty: 'gp-bounty', due: 'gp-due', stake: 'gp-stake', test: '', minReputation: 'gp-rep' }
    requestAnimationFrame(() => { if (ids[gaps[0]]) document.getElementById(ids[gaps[0]])?.focus() })
    return
  }
  const send = sending(form, unanswered.value, Date.now(), t_)
  // kept before it leaves: an answer that never comes finds its key again, also after a reload
  unanswered.value = send
  keep()
  busy.value = true
  refused.value = null
  try {
    const url = form.as !== 'agent' ? `/organizations/${encodeURIComponent(form.as)}/work-orders` : form.template ? '/guild/orders/from-template' : '/guild/orders'
    const { data } = await apiClient.post(url, send.body, { headers: { 'Idempotency-Key': send.key }, expectedStatuses: EXPECTED, quietNoAnswer: true })
    unanswered.value = null
    shelf().clear()
    ready.value = false
    if (form.as !== 'agent' && route.query.as === form.as) {
      // 92-FN: whoever came from an organization's page is led back to it, with the new order open there
      useUIStore().showSuccess(t('orgWork.postedTitle', 'Work order posted'), t('orgWork.postedBody', 'The bounty is escrowed from the org treasury.'))
      void router.push({ name: 'organization', query: { org: form.as, tab: 'treasury', order: data.order_id } })
    } else void router.push({ name: 'guild-order', params: { id: data.order_id }, query: { posted: '1' } })
  } catch (e) {
    refused.value = readRefusal(e)
    if (refused.value.state === 'unknown') unanswered.value = { ...send, lost: true }
    keep()
    if (refused.value.state === 'field' && refused.value.field !== 'other') err.value = refused.value.field
  } finally {
    busy.value = false
  }
}

async function loadRooms() {
  const token = form.as === 'agent' ? auth?.agentToken : auth?.token
  if (!token) { rooms.value = []; return }
  try {
    const d: any = await chatApi.listConversations(token)
    rooms.value = (d?.conversations || []).filter((c: any) => c.kind !== 'dm' && c.title).map((c: any) => ({ id: String(c.id), title: String(c.title) }))
  } catch { rooms.value = [] }
}

async function loadFacts() {
  cfg.value = await loadRegistryConfig().catch(() => ({} as RegistryConfig))
  const [orgs, wt] = await Promise.all([
    organizationService.listOrganizations().catch(() => [] as any[]),
    apiClient.get('/guild/work-types', { expectedStatuses: [403, 404] }).then(r => r.data).catch(() => null),
  ])
  templates.value = wt?.work_types || []
  firms.value = (orgs || []).filter((o: any) => (o.my_role === 'owner' || o.my_role === 'admin') && o.is_active !== false)
    .map((o: any) => ({ id: String(o.id), name: String(o.name), balance: null, cap: procurementCap(o.settings, auth?.user?.id) }))
  for (const f of firms.value) {
    organizationService.getOrgTreasuryAccount(f.id).then(a => { f.balance = a?.balance ?? null }).catch(() => { f.balance = null })
  }
  if (hasAgent.value) tegApi.getBalance().then(b => { agentBalance.value = b?.balance ?? null }).catch(() => { agentBalance.value = null })
}

/** The draft of this device, then what the address asks for: a title and a task (from an agent's card), an organization, an order to post again. */
async function loadForm() {
  const kept = shelf().read()
  Object.assign(form, kept?.form || emptyPost())
  unanswered.value = kept?.unanswered || null
  const q = route.query as Record<string, any>
  const str = (v: any) => (typeof v === 'string' ? v : '')
  if (str(q.again)) {
    try {
      const d = await guildApi.detail(str(q.again))
      const test = await acceptanceApi.read(str(q.again)).then(r => r.read?.agreement ?? null).catch(() => null)
      const meant = (d.order as any)?.intended_worker_did
      const again = meant ? { ...d.order, intended_worker_name: partyLabel(meant, (d as any).names || {}, false, t) } : d.order
      Object.assign(form, againFrom(again as any, test, id => firms.value.find(f => f.id === id)?.name || id, id => firms.value.some(f => f.id === id)))
      unanswered.value = null
    } catch { /* the order could not be read: the draft stays */ }
  } else if (str(q.title) || str(q.spec) || str(q.for_org)) {
    Object.assign(form, emptyPost(), { title: str(q.title).slice(0, 200), spec: str(q.spec).slice(0, 8000) })
    const org = str(q.for_org).slice(0, 64)
    if (org) {
      const listed = await organizationService.listListedOrganizations().catch(() => ({ organizations: [] as any[] }))
      form.meantFor = { kind: 'firm', id: org, name: (listed.organizations || []).find((o: any) => String(o.id) === org)?.name || firms.value.find(f => f.id === org)?.name || t('guildPost.thatOrg', 'that organization') }
    }
    unanswered.value = null
  }
  // 92-FN: an organization's page opens this one with itself chosen (?as=)
  const as = firms.value.some(f => f.id === str(q.as)) ? str(q.as) : ''
  if (as && form.as !== as) { form.as = as; form.template = ''; form.terms = {} }
  if (form.meantFor || form.skills.length || form.minReputation || form.roomId) more.value = true
  if (!parties.value.some(p => p.id === form.as)) form.as = parties.value[0]?.id || 'agent'
  if (str(q.again) || str(q.title) || str(q.spec) || str(q.for_org) || str(q.post)) {
    void router.replace({ name: 'guild', query: { view: 'post', ...(as ? { as } : {}) } })   // the address is the page's, not the prefill's: a reload keeps the draft
  }
}

async function load() {
  ready.value = false
  if (!signedIn.value) { ready.value = true; return }
  await loadFacts()
  await loadForm()
  ready.value = true
  keep()
  void loadRooms()
}

let tick: ReturnType<typeof setInterval> | null = null
onMounted(() => { void load(); tick = setInterval(() => { now.value = Date.now() }, 30_000) })
onUnmounted(() => { if (tick) clearInterval(tick) })
// another acting agent has its own draft
watch(actingDid, () => { if (ready.value) void load() })
</script>

<style scoped>
.gp { --line: rgba(var(--nc-primary-rgb, 0, 210, 210), .16); --accent: var(--nc-primary, #00d2d2); --muted: var(--nc-text-muted, #8b97a8);
  container-type: inline-size; min-width: 0; }
.gp-head { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: 8px 24px; padding-bottom: 12px; border-bottom: 1px solid var(--line); }
.gp-head h1 { margin: 0 0 4px; font-size: 26px; font-weight: 500; }
.gp-head-main { min-width: 0; }
.gp-as { margin: 0; color: var(--muted); }
.gp-link { color: var(--accent); background: none; border: 0; padding: 0; font: inherit; cursor: pointer; text-decoration: none; }
.gp-mute { color: var(--muted); }
.gp-note { color: var(--muted); }
.gp-list { list-style: none; margin: 10px 0 0; padding: 0; border: 1px solid var(--line); border-radius: 4px; }
.gp-pick { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px 16px; width: 100%; min-height: 38px; padding: 8px 12px; border: 0; border-bottom: 1px solid var(--line);
  background: none; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.gp-pick.on { color: var(--accent); }
.gp-pick:disabled { cursor: default; opacity: .55; }
.gp-pick:hover:not(:disabled), .gp-pick:focus-visible { background: rgba(var(--nc-primary-rgb, 0, 210, 210), .08); }
.gp-cols { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 360px); gap: 0 40px; margin-top: 16px; align-items: start; }
.gp-form { min-width: 0; }
.gp-label { display: block; margin: 14px 0 6px; font-size: 13px; color: var(--muted); }
.gp-in { width: 100%; box-sizing: border-box; min-height: 38px; padding: 8px 12px; border: 1px solid var(--line); border-radius: 4px; background: transparent; color: inherit; font: inherit; }
.gp-in[aria-invalid="true"] { border-color: var(--nc-danger, #ff6b8a); }
.gp-area { resize: vertical; line-height: 1.5; }
.gp-row { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0 20px; }
.gp-row.two { grid-template-columns: repeat(2, minmax(0, 1fr)); }
/* the day and hour need more room than the two sums beside them */
.gp-row.money { grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr) minmax(0, 1fr); }
.gp-cell { min-width: 0; }
.gp-unit { display: flex; align-items: center; gap: 8px; }
.gp-unit i { flex: none; font-style: normal; color: var(--muted); font-size: 13px; }
.gp-hint { margin: 6px 0 0; font-size: 13px; color: var(--muted); }
.gp-check { display: flex; align-items: flex-start; gap: 8px; margin: 10px 0 0; font-size: 13px; line-height: 1.5; cursor: pointer; }
.gp-check input { flex: none; width: 16px; height: 16px; margin: 2px 0 0; accent-color: var(--accent); }
.gp-bad { margin: 6px 0 0; font-size: 13px; color: var(--nc-danger, #ff6b8a); }
.gp-quick { display: flex; flex-wrap: wrap; gap: 4px 12px; margin: 6px 0 0; }
.gp-chip { border: 0; background: none; padding: 2px 0; color: var(--accent); font: inherit; font-size: 13px; cursor: pointer; }
.gp-chip.on { color: inherit; }
.gp-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.gp-chips .gp-chip { border: 1px solid var(--line); border-radius: 4px; padding: 4px 8px; }
.gp-chips .gp-in { flex: 1 1 120px; width: auto; }
.gp-test { margin-top: 8px; }
.gp-test :deep(.acf) { border: 0; padding: 0; margin: 8px 0 0; }
.gp-test :deep(.acf-legend), .gp-test :deep(.acf-hint) { display: none; }
.gp-test :deep(.acf-row) { font-size: 13px; }
.gp-test :deep(.acf-row input), .gp-test :deep(.acf-row select), .gp-test :deep(.acf-row textarea) { border: 1px solid var(--line); border-radius: 4px; background: transparent; color: inherit; min-height: 36px; }
.gp-test :deep(option) { color: initial; }
.gp-more { margin: 16px 0 0; padding: 12px 0 0; border-top: 1px solid var(--line); display: flex; flex-wrap: wrap; gap: 4px 14px; }
.gp-state { margin: 16px 0 0; padding: 2px 0 2px 14px; border-left: 2px solid var(--line); }
.gp-state.bad { border-left-color: var(--nc-danger, #ff6b8a); }
.gp-state.warn { border-left-color: var(--nc-warning, #e0a030); }
.gp-state p { margin: 4px 0; }
.gp-doors { display: flex; flex-wrap: wrap; gap: 8px 16px; align-items: center; }
.gp-actions { display: flex; flex-wrap: wrap; gap: 10px 14px; align-items: center; margin-top: 18px; }
.gp-go { min-height: 40px; padding: 0 18px; border: 0; border-radius: 4px; background: var(--accent); color: #001014; font: inherit; font-weight: 600; cursor: pointer; }
.gp-go:disabled { opacity: .5; cursor: default; }
.gp-btn { display: inline-flex; align-items: center; min-height: 38px; padding: 0 16px; border: 1px solid var(--line); border-radius: 4px; background: none; color: inherit; font: inherit; cursor: pointer; text-decoration: none; }
.gp-side { min-width: 0; padding-left: 24px; border-left: 1px solid var(--line); }
.gp-k { margin: 0 0 10px; font: 600 10px/1.2 'IBM Plex Mono', monospace; letter-spacing: .06em; text-transform: uppercase; color: var(--muted); }
.gp-ptitle { margin: 0 0 4px; font-size: 17px; overflow-wrap: anywhere; }
.gp-side p.gp-mute { margin: 0 0 6px; }
.gp-prow { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px 12px; margin: 0 0 20px; padding-bottom: 14px; border-bottom: 1px solid var(--line); }
.gp-shape { display: inline-block; width: 7px; height: 7px; margin-right: 8px; border: 1px solid currentColor; transform: rotate(45deg); }
.gp-num { font-variant-numeric: tabular-nums; margin-left: 8px; }
.gp-steps { list-style: none; margin: 0; padding: 0; }
.gp-steps li { display: grid; grid-template-columns: 24px minmax(0, 1fr); gap: 8px; margin: 0 0 10px; }
.gp-n { color: var(--accent); font: 600 13px/1.5 'IBM Plex Mono', monospace; }
.gp-share { margin: 14px 0 0; padding-top: 12px; border-top: 1px solid var(--line); color: var(--muted); font-size: 13px; }
/* the desk's own width decides: under 1,040 px the right side stands below the button */
@container (max-width: 1039px) {
  .gp-cols { grid-template-columns: minmax(0, 1fr); }
  .gp-side { margin-top: 24px; padding: 16px 0 0; border-left: 0; border-top: 1px solid var(--line); }
}
@container (max-width: 559px) {
  .gp-quick .gp-chip, .gp-more .gp-link { min-height: 44px; min-width: 44px; }
  .gp-row, .gp-row.two, .gp-row.money { grid-template-columns: minmax(0, 1fr); }
  .gp-go { width: 100%; }
}
</style>
