<!--
  V0691 91-PA: the identity between the two networks, on the Trust tab of the network's own row. It says how our copy of
  their identity stands and, for a federation administrator, connects the two again: give our check code, enter the code
  they gave. The code their address answers is never shown before it matched; the registry compares.
-->
<template>
  <section v-if="shows" class="pib" data-testid="peer-identity">
    <h3 class="pib-h">{{ t('partnerIdentity.title', 'Identity between the two networks') }}</h3>

    <!-- how it stands -->
    <div v-if="top" class="pib-state" :class="`pib-state--${top.tone}`" data-testid="peer-identity-state" role="status">
      <i class="pib-dot" aria-hidden="true"></i>
      <div class="pib-state-words"><b>{{ top.title }}</b><span v-if="top.more">{{ top.more }}</span></div>
    </div>
    <!-- also beside the steps when there is nothing to enter, or when what their address answers changed since the look -->
    <button v-if="admin && !used && !healthy && (!look || look.same || (wrong && wrong.group === null))" type="button" class="pib-btn" :class="{ 'pib-btn--primary': primary }"
            :disabled="busy" data-testid="peer-identity-check" @click="check">
      {{ busy ? t('partnerIdentity.busy', 'Reading their address…') : checkWords }}
    </button>

    <!-- the two steps, after a look found something to put right -->
    <template v-if="look && !used">
      <p v-if="!look.held" class="pib-note" data-testid="peer-identity-no-copy">{{ t('partnerIdentity.step.noCopy', 'This registry holds no copy of this identity.') }}</p>

      <div class="pib-step" data-testid="peer-identity-give">
        <h4><span v-if="!look.same" class="pib-n" aria-hidden="true">1</span>{{ tp('partnerIdentity.step.give', 'Give {name} this code', { name }) }}</h4>
        <div class="pib-code" data-testid="peer-identity-ours"><span v-for="(g, i) in codeGroups(look.ours.code)" :key="i">{{ g }}</span></div>
        <button type="button" class="pib-btn" data-testid="peer-identity-copy" @click="copy(look.ours.code)">{{ copyWords }}</button>
        <p class="pib-hint">{{ t('partnerIdentity.step.byPhone', 'By phone or in a message you trust, not on this connection.') }}</p>
      </div>

      <template v-if="!look.same">
        <p class="pib-line" data-testid="peer-identity-answers">{{ tp('partnerIdentity.step.answers', 'Their address answers with an identity that ends on {date}.', { date: day(look.partner.ends_at) }) }}</p>
        <p v-if="look.never_seen" class="pib-line pib-line--bad" data-testid="peer-identity-never-seen">
          {{ t('partnerIdentity.step.neverSeen', 'This is an identity we have never seen. Ask the other side why before you go on.') }}
        </p>

        <form class="pib-step" data-testid="peer-identity-enter" @submit.prevent="put">
          <h4><span class="pib-n" aria-hidden="true">2</span><label :for="fieldId">{{ tp('partnerIdentity.step.enter', 'Enter the code {name} gave you', { name }) }}</label></h4>
          <textarea :id="fieldId" v-model="typed" class="pib-field" rows="3" spellcheck="false" autocomplete="off" autocapitalize="characters"
                    maxlength="200" data-testid="peer-identity-field"
                    :placeholder="t('partnerIdentity.step.placeholder', 'XXXX XXXX XXXX XXXX … (16 groups of four)')"></textarea>
          <button type="submit" class="pib-btn pib-btn--primary" :disabled="busy || !wholeCode(typed)" data-testid="peer-identity-use">
            {{ t('partnerIdentity.step.use', 'Use this identity') }}
          </button>
          <p class="pib-hint">{{ t('partnerIdentity.step.wakes', 'The button wakes when the field holds a whole code. Spaces and capitals do not matter.') }}</p>
          <div v-if="wrong" class="pib-state pib-state--bad" data-testid="peer-identity-mismatch" role="alert">
            <i class="pib-dot" aria-hidden="true"></i>
            <div class="pib-state-words">
              <b>{{ t('partnerIdentity.answer.mismatch', 'This is not the code the partner\'s address answers now.') }}</b>
              <span>{{ wrong.group
                ? tp('partnerIdentity.answer.group', 'Group {n} is the first that differs.', { n: wrong.group })
                : t('partnerIdentity.answer.changed', 'What their address answers has changed since your check. Check the connection again.') }}</span>
              <span>{{ t('partnerIdentity.answer.mismatchMore', 'Ask for it again and compare again. Nothing was changed.') }}</span>
            </div>
          </div>
          <!-- nothing was decided (no answer, too many tries): the code stays in the field for the next press -->
          <div v-if="unsent" class="pib-state" :class="`pib-state--${unsent.tone}`" data-testid="peer-identity-unsent" role="alert">
            <i class="pib-dot" aria-hidden="true"></i>
            <div class="pib-state-words"><b>{{ unsent.title }}</b><span v-if="unsent.more">{{ unsent.more }}</span></div>
          </div>
        </form>

        <template v-if="look.held">
          <button type="button" class="pib-fold" :aria-expanded="open.held" data-testid="peer-identity-held" @click="open.held = !open.held">
            <Icon :name="open.held ? 'mdi:chevron-down' : 'mdi:chevron-right'" :size="14" aria-hidden="true" />
            {{ t('partnerIdentity.showHeld', 'Show the copy we hold') }}
          </button>
          <div v-if="open.held" class="pib-step pib-step--dim">
            <p class="pib-lbl">{{ tp('partnerIdentity.heldEnds', 'Our copy (ends on {date})', { date: day(look.held.ends_at) }) }}</p>
            <div class="pib-code" data-testid="peer-identity-held-code"><span v-for="(g, i) in codeGroups(look.held.code)" :key="i">{{ g }}</span></div>
          </div>
        </template>
      </template>
    </template>

    <!-- done: what is held now, and ours once more for the other side -->
    <template v-if="used">
      <p v-if="!used.as_compared" class="pib-line pib-line--bad">{{ t('partnerIdentity.notAsCompared', 'The identity server holds another copy than the one you compared. Check the connection again.') }}</p>
      <p v-if="!used.renewal_set_up" class="pib-line pib-line--warn">{{ t('partnerIdentity.noRenewal', 'The automatic renewal could not be set up. Check the connection later.') }}</p>
      <p class="pib-lbl">{{ t('partnerIdentity.heldNow', 'Code held now') }}</p>
      <div class="pib-code" data-testid="peer-identity-now"><span v-for="(g, i) in codeGroups(used.held.code)" :key="i">{{ g }}</span></div>
      <p class="pib-lbl">{{ tp('partnerIdentity.ourCode', 'Our code, for {name}', { name }) }}</p>
      <div class="pib-code" data-testid="peer-identity-ours"><span v-for="(g, i) in codeGroups(used.ours.code)" :key="i">{{ g }}</span></div>
      <button type="button" class="pib-btn" data-testid="peer-identity-copy" @click="copy(used.ours.code)">{{ copyWords }}</button>
    </template>

    <!-- nothing to do here, but the other side may need our code: their copy of ours can be broken while ours of theirs works -->
    <template v-else-if="!look && ourCode">
      <button type="button" class="pib-fold" :aria-expanded="open.ours" data-testid="peer-identity-our-fold" @click="open.ours = !open.ours">
        <Icon :name="open.ours ? 'mdi:chevron-down' : 'mdi:chevron-right'" :size="14" aria-hidden="true" />
        {{ tp('partnerIdentity.ourCode', 'Our code, for {name}', { name }) }}
      </button>
      <div v-if="open.ours" class="pib-step">
        <div class="pib-code" data-testid="peer-identity-ours"><span v-for="(g, i) in codeGroups(ourCode)" :key="i">{{ g }}</span></div>
        <button type="button" class="pib-btn" data-testid="peer-identity-copy" @click="copy(ourCode)">{{ copyWords }}</button>
        <p class="pib-hint">{{ t('partnerIdentity.step.byPhone', 'By phone or in a message you trust, not on this connection.') }}</p>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import { useI18n } from '@/composables/useI18n'
import { hasAdminFlag } from '@/composables/usePermissions'
import { useAuthStore } from '@/stores/auth'
import { appLocale } from '@/services/appLocale'
import { copyText } from '@/utils/copyText'
import { answerOf, lookAtIdentity, putIdentity, type Answer, type Look, type Used } from '@/services/api/partnerIdentity'
import { codeGroups, copyOf, dayWords, firstDifferingGroup, isNetworkRow, plainCode, toneOf, wholeCode, type Tone } from '@/services/federation/partnerIdentity'

const props = defineProps<{ peer: any, peersById?: Map<number, any> }>()
const emit = defineEmits<{ (e: 'changed'): void }>()
const { t, tp } = useI18n()

const name = computed(() => String(props.peer?.display_name || props.peer?.name || ''))
/** the row that stands for a network: kind frame or partner, or another kind only when the network has no such row */
const network = computed(() => {
  const p = props.peer
  if (!p || !p.id || !p.trust_domain) return false
  if (isNetworkRow(p.peer_type)) return true
  if (p.peer_type !== 'direct_peer') return false
  const td = String(p.trust_domain).toLowerCase()
  return ![...(props.peersById?.values() || [])].some((o: any) => isNetworkRow(o.peer_type) && String(o.trust_domain || '').toLowerCase() === td)
})
const admin = computed(() => hasAdminFlag(useAuthStore().user, 'federation'))
const stands = computed(() => copyOf(props.peer?.bundle_freshness, props.peer?.drift_flags || []))
const shows = computed(() => network.value && (admin.value || stands.value.state !== 'none'))

const look = ref<Look | null>(null)
const used = ref<Used | null>(null)
const answer = ref<Answer | null>(null)
const wrong = ref<{ group: number | null } | null>(null)
const unsent = ref<Line | null>(null)
const checkedAt = ref('')
const typed = ref('')
const busy = ref(false)
const copied = ref(false)
const open = reactive({ held: false, ours: false })
const fieldId = `pib-code-${Math.random().toString(36).slice(2, 8)}`
let timer: ReturnType<typeof setTimeout> | undefined

function clear() {
  look.value = null
  used.value = null
  answer.value = null
  wrong.value = null
  unsent.value = null
  typed.value = ''
  open.held = false
  open.ours = false
  copied.value = false
}
watch(() => props.peer?.id, () => { clear(); busy.value = false })
onBeforeUnmount(() => clearTimeout(timer))

const day = (value: string | Date | null) => dayWords(typeof value === 'string' ? new Date(value) : value, appLocale())
function ago(since: Date): string {
  const seconds = Math.max(0, (Date.now() - since.getTime()) / 1000)
  const [n, unit] = seconds < 3600 ? [Math.max(1, Math.round(seconds / 60)), 'minute'] as const
    : seconds < 172800 ? [Math.round(seconds / 3600), 'hour'] as const : [Math.round(seconds / 86400), 'day'] as const
  return new Intl.RelativeTimeFormat(appLocale(), { numeric: 'always' }).format(-n, unit)
}

const healthy = computed(() => answer.value?.reason === 'healthy')
const ourCode = computed(() => answer.value?.ourCode || '')

interface Line { tone: Tone, title: string, more?: string }

function answered(a: Answer): Line {
  switch (a.reason) {
    case 'healthy': return { tone: 'ok', title: t('partnerIdentity.state.healthy', 'Healthy. Renews itself.'), more: tp('partnerIdentity.state.healthyMore', 'Checked {time} UTC. There is nothing to do.', { time: checkedAt.value }) }
    case 'already_right': return { tone: 'warn', title: t('partnerIdentity.answer.alreadyRight', 'This copy is already the right one.'), more: t('partnerIdentity.answer.alreadyRightMore', 'The other side has to read our identity again.') }
    case 'no_answer': return { tone: 'warn', title: tp('partnerIdentity.answer.noAnswer', '{name}\'s address did not answer with an identity.', { name: name.value }), more: t('partnerIdentity.answer.noAnswerMore', 'Is the other network running?') }
    case 'not_renewed': return { tone: 'warn', title: t('partnerIdentity.answer.notRenewed', 'This registry does not renew this partner\'s identity.'), more: t('partnerIdentity.answer.notRenewedMore', 'Pair the two networks again.') }
    case 'ended': return { tone: 'warn', title: t('partnerIdentity.answer.ended', 'Their address answers with an identity that has ended.') }
    case 'operator': return { tone: 'plain', title: t('partnerIdentity.answer.operator', 'An operator has no identity of its own to compare.'), more: t('partnerIdentity.answer.operatorMore', 'Its parent\'s network does this.') }
    case 'not_the_networks_row': return { tone: 'plain', title: t('partnerIdentity.answer.notTheRow', 'This row is not the network\'s own.'), more: t('partnerIdentity.answer.notTheRowMore', 'Do this on the network\'s own row.') }
    case 'not_taken': return { tone: 'bad', title: t('partnerIdentity.answer.notTaken', 'The identity server did not take the new copy.'), more: t('partnerIdentity.answer.lookAgain', 'Check the connection again before you try again.') }
    case 'not_held': return { tone: 'bad', title: t('partnerIdentity.answer.notHeld', 'The identity server holds no copy now.'), more: t('partnerIdentity.answer.lookAgain', 'Check the connection again before you try again.') }
  }
  if (a.status === 429) return { tone: 'warn', title: t('partnerIdentity.answer.tooMany', 'Too many checks within an hour. Try again later.') }
  // the registry's own sentence for what this page has no words of its own for (quarantine, licence, treaty, not allowed, unreadable here)
  if (a.sentence) return { tone: 'warn', title: a.sentence }
  return { tone: 'warn', title: t('partnerIdentity.answer.failed', 'The registry did not answer. Try again.') }
}

/** How our copy stands as far as this page knows before anything is checked: its age and no more, so never green. */
const before = computed<Line | null>(() => {
  const c = stands.value
  switch (c.state) {
    case 'broken': return { tone: toneOf(c.state), title: tp('partnerIdentity.state.broken', 'Broken since {date}.', { date: day(c.endsAt) }), more: t('partnerIdentity.state.brokenMore', 'The two networks cannot check each other any more.') }
    case 'overdue': return { tone: toneOf(c.state), title: tp('partnerIdentity.state.overdue', 'Not renewed since {since}. Ends on {date}.', { since: day(c.since), date: day(c.endsAt) }), more: t('partnerIdentity.state.overdueMore', 'Is the other network running? If it is, check the connection.') }
    case 'ends': return { tone: toneOf(c.state), title: tp('partnerIdentity.state.ends', 'Our copy of their identity ends on {date}.', { date: day(c.endsAt) }), more: c.since ? tp('partnerIdentity.state.renewed', 'Renewed {ago}.', { ago: ago(c.since) }) : '' }
    case 'missing': return { tone: toneOf(c.state), title: t('partnerIdentity.state.missing', 'This registry does not renew their identity.'), more: t('partnerIdentity.state.missingMore', 'Check the connection to see why.') }
    case 'unreadable': return { tone: 'warn', title: t('partnerIdentity.state.unreadable', 'Our copy of their identity cannot be read.') }
    default: return null
  }
})

const top = computed<Line | null>(() => {
  if (used.value) return { tone: 'ok', title: tp('partnerIdentity.state.inPlace', 'The identity of {name} is in place.', { name: name.value }), more: tp('partnerIdentity.state.inPlaceMore', 'It ends on {date}. {name} has to do the same with ours.', { date: day(used.value.held.ends_at), name: name.value }) }
  if (answer.value) return answered(answer.value)
  if (!look.value) return before.value
  if (look.value.same) return answered({ status: 409, reason: 'already_right', sentence: '', ourCode: '' })
  if (stands.value.state === 'broken') return before.value
  return { tone: 'warn', title: t('partnerIdentity.state.stopped', 'Our copy of their identity no longer works.'), more: tp('partnerIdentity.state.stoppedMore', 'Compare codes with {name} to connect again.', { name: name.value }) }
})

const primary = computed(() => stands.value.state === 'broken' || stands.value.state === 'overdue')
const checkWords = computed(() => stands.value.state === 'broken'
  ? t('partnerIdentity.again', 'Connect again')
  : t('partnerIdentity.check', 'Check the connection'))

async function check() {
  const id = props.peer.id
  busy.value = true
  clear()
  try {
    const found = await lookAtIdentity(id)
    if (id === props.peer?.id) look.value = found
  } catch (e) {
    if (id !== props.peer?.id) return
    checkedAt.value = new Date().toISOString().slice(11, 16)
    answer.value = answerOf(e)
  } finally {
    if (id === props.peer?.id) busy.value = false
  }
}

async function put() {
  const id = props.peer.id
  const code = plainCode(typed.value)
  const seen = look.value
  if (!seen || !wholeCode(code) || busy.value) return
  busy.value = true
  wrong.value = null
  unsent.value = null
  try {
    const done = await putIdentity(id, code)
    if (id !== props.peer?.id) return
    used.value = done
    look.value = null
    typed.value = ''
    emit('changed')
  } catch (e) {
    if (id !== props.peer?.id) return
    const a = answerOf(e)
    if (a.reason === 'mismatch') {
      // the group is worked out here from what the look read, so that a typing error is found without showing that code
      wrong.value = { group: firstDifferingGroup(code, seen.partner.code) }
    } else if (!a.reason || a.reason === 'no_answer') {
      unsent.value = answered(a)
    } else {
      checkedAt.value = new Date().toISOString().slice(11, 16)
      look.value = null
      typed.value = ''
      answer.value = a
    }
  } finally {
    if (id === props.peer?.id) busy.value = false
  }
}

watch(typed, () => { wrong.value = null; unsent.value = null })

const copyWords = computed(() => copied.value ? t('partnerIdentity.copied', 'Copied') : t('partnerIdentity.copyOurs', 'Copy our code'))
async function copy(code: string) {
  if (!await copyText(codeGroups(code).join(' '))) return
  copied.value = true
  clearTimeout(timer)
  timer = setTimeout(() => { copied.value = false }, 2000)
}
</script>

<style scoped>
.pib { margin: 0 0 1.5rem; display: flex; flex-direction: column; gap: 10px; }
.pib-h { margin: 0; font-family: 'JetBrains Mono', monospace; font-size: .72rem; letter-spacing: .12em; text-transform: uppercase; color: #7dd3fc; }
.pib-state { display: flex; gap: 10px; align-items: flex-start; padding: 10px 12px; border: 1px solid rgba(148, 163, 184, .25); border-radius: 8px; }
.pib-dot { flex: 0 0 10px; width: 10px; height: 10px; margin-top: 5px; border-radius: 50%; background: #94a3b8; }
.pib-state-words { display: flex; flex-direction: column; gap: 2px; min-width: 0; overflow-wrap: anywhere; }
.pib-state-words b { font-size: .9rem; color: #e8f1fb; }
.pib-state-words span { font-size: .8rem; color: #a9b9cc; }
.pib-state--ok { border-color: rgba(110, 231, 167, .4); }
.pib-state--ok .pib-dot { background: #6ee7a7; }
.pib-state--warn { border-color: rgba(251, 191, 36, .4); }
.pib-state--warn .pib-dot { background: #fbbf24; }
.pib-state--bad { border-color: rgba(253, 164, 175, .5); }
.pib-state--bad .pib-dot { background: #fda4af; }
.pib-btn { align-self: flex-start; min-height: 34px; padding: 6px 14px; border: 1px solid rgba(125, 211, 252, .35); border-radius: 6px; background: transparent; color: #cfe8fb; font: inherit; font-size: .82rem; cursor: pointer; }
.pib-btn--primary { background: rgba(0, 255, 255, .12); border-color: rgba(0, 255, 255, .55); color: #e8fdff; }
.pib-btn:disabled { opacity: .45; cursor: default; }
.pib-btn:focus-visible, .pib-fold:focus-visible, .pib-field:focus-visible { outline: 2px solid #22d3ee; outline-offset: 2px; }
.pib-step { display: flex; flex-direction: column; gap: 8px; }
.pib-step h4 { margin: 4px 0 0; display: flex; align-items: center; gap: 8px; font-size: .86rem; color: #e8f1fb; }
.pib-step--dim { opacity: .7; }
.pib-n { display: inline-flex; align-items: center; justify-content: center; flex: 0 0 20px; width: 20px; height: 20px; border-radius: 50%; border: 1px solid rgba(0, 255, 255, .5); font-size: .72rem; }
.pib-code { display: grid; grid-template-columns: repeat(4, max-content); gap: 6px 14px; padding: 10px 12px; border-radius: 8px; background: rgba(148, 163, 184, .08); font-family: 'JetBrains Mono', monospace; font-size: .9rem; letter-spacing: .06em; user-select: all; }
.pib-field { width: 100%; box-sizing: border-box; padding: 8px 10px; border: 1px solid rgba(125, 211, 252, .35); border-radius: 6px; background: rgba(2, 6, 12, .7); color: #e8f1fb; font-family: 'JetBrains Mono', monospace; font-size: 16px; text-transform: uppercase; resize: vertical; }
.pib-field::placeholder { text-transform: none; color: #6b7f95; font-size: .78rem; }
.pib-hint { margin: 0; font-size: .74rem; color: #8ba0b6; }
.pib-note, .pib-line { margin: 0; font-size: .82rem; color: #c7d6e6; }
.pib-line--bad { color: #fda4af; font-weight: 600; }
.pib-line--warn { color: #fbbf24; }
.pib-lbl { margin: 4px 0 0; font-size: .72rem; text-transform: uppercase; letter-spacing: .1em; color: #8ba0b6; }
.pib-fold { align-self: flex-start; display: inline-flex; align-items: center; gap: 4px; min-height: 34px; padding: 4px 0; border: 0; background: transparent; color: #9fd8f5; font: inherit; font-size: .8rem; cursor: pointer; }
@media (pointer: coarse), (max-width: 600px) {
  .pib-btn, .pib-fold { min-height: 44px; }
  .pib-btn { align-self: stretch; }
  .pib-code { grid-template-columns: repeat(4, 1fr); gap: 6px; font-size: .82rem; }
}
</style>
