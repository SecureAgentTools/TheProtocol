<template>
  <!-- V0689 89-CP: what comes next for one contract, with its buttons. A button that needs a question turns this box into the question:
       no window over the page. The sentences and buttons are services/contracts/next.ts's, the questions services/contracts/act.ts's. -->
  <div class="cn" :class="'cn--' + next.tone" data-testid="contract-next">
    <p v-if="done" class="cn-done" role="status" data-testid="cn-done">{{ done }}</p>
    <p v-if="problem && !asked" class="cn-err" role="alert" data-testid="cn-problem">{{ problem }}</p>

    <template v-if="!asked">
      <p v-for="(line, i) in next.lines" :key="line.key + i" class="cn-line" data-testid="cn-line">
        <template v-for="(s, j) in segments(tp, line)" :key="j"><strong v-if="s.strong">{{ s.text }}</strong><template v-else>{{ s.text }}</template></template>
      </p>
      <p v-if="next.quote" class="cn-words" data-testid="cn-quote">{{ next.quote }}</p>
      <div v-if="next.buttons.length" class="cn-buttons">
        <button v-for="b in next.buttons" :key="b.act + (b.seq ?? '')" type="button" class="cn-btn" :class="'cn-btn--' + b.style"
                :data-testid="'cn-' + b.act" :data-act="b.act" :disabled="off" @click="press(b, $event)">{{ say(tp, b) }}</button>
      </div>
      <div v-if="next.links.length" class="cn-links">
        <button v-for="b in next.links" :key="b.act" type="button" class="cn-link" :data-testid="'cn-' + b.act" @click="press(b, $event)">{{ say(tp, b) }}</button>
      </div>
      <p v-if="next.note" class="cn-note" data-testid="cn-note">{{ say(tp, next.note) }}</p>
    </template>

    <form v-else ref="box" class="cn-ask" tabindex="-1" data-testid="cn-ask" @submit.prevent="confirm" @keydown.esc="back">
      <p v-for="(line, i) in asked.question.lines" :key="line.key + i" class="cn-line" data-testid="cn-question">
        <template v-for="(s, j) in segments(tp, line)" :key="j"><strong v-if="s.strong">{{ s.text }}</strong><template v-else>{{ s.text }}</template></template>
      </p>

      <template v-if="asked.question.field === 'changes' || asked.question.field === 'until'">
        <label v-if="asked.question.field === 'changes'" class="cn-field">
          <span>{{ say(tp, asked.question.fieldLabel!) }}</span>
          <textarea v-model="words" rows="3" :maxlength="WORDS_MAX" data-testid="cn-words" :disabled="busy" />
        </label>
        <label class="cn-field">
          <span>{{ asked.question.field === 'changes' ? t('contracts.ask.handInBy', 'Hand it in again by') : say(tp, asked.question.fieldLabel!) }}</span>
          <input v-model="until" type="datetime-local" data-testid="cn-until" :disabled="busy" />
        </label>
      </template>
      <label v-else-if="asked.question.field === 'reason'" class="cn-field">
        <span>{{ say(tp, asked.question.fieldLabel!) }}</span>
        <textarea v-model="reason" rows="3" :maxlength="REASON_MAX" data-testid="cn-reason" :disabled="busy" />
      </label>
      <template v-else-if="asked.question.field === 'delivery'">
        <label class="cn-field">
          <span>{{ say(tp, asked.question.fieldLabel!) }}</span>
          <textarea v-model="work.text" rows="3" data-testid="cn-work-text" :disabled="busy" />
        </label>
        <label class="cn-field">
          <span>{{ t('contracts.ask.link', 'Link') }}</span>
          <input v-model="work.uri" type="url" data-testid="cn-work-uri" :disabled="busy" />
        </label>
        <button v-if="!code" type="button" class="cn-link" data-testid="cn-work-code" @click="code = true">{{ t('contracts.ask.addCode', 'Add where the code is') }}</button>
        <div v-else class="cn-code">
          <label class="cn-field"><span>{{ t('contracts.ask.repo', 'Repository') }}</span><input v-model="work.repo" data-testid="cn-work-repo" :disabled="busy" /></label>
          <label class="cn-field"><span>{{ t('contracts.ask.branch', 'Branch') }}</span><input v-model="work.branch" data-testid="cn-work-branch" :disabled="busy" /></label>
          <label class="cn-field"><span>{{ t('contracts.ask.commit', 'Commit') }}</span><input v-model="work.commit" data-testid="cn-work-commit" :disabled="busy" /></label>
        </div>
      </template>

      <fieldset v-if="asked.question.stars" class="cn-stars" data-testid="cn-stars">
        <legend>{{ t('contracts.ask.stars', 'How was the work? You may leave it open.') }}</legend>
        <button v-for="n in 5" :key="n" type="button" class="cn-star" :class="{ on: stars >= n }" :data-testid="'cn-star-' + n"
                :aria-pressed="stars === n" :aria-label="tp('contracts.ask.starN', '{n} of 5 stars', { n })" :disabled="busy"
                @click="stars = stars === n ? 0 : n">{{ stars >= n ? '★' : '☆' }}</button>
      </fieldset>

      <p v-if="asked.question.note" class="cn-note">{{ say(tp, asked.question.note) }}</p>
      <p v-if="problem" class="cn-err" role="alert" data-testid="cn-problem">{{ problem }}</p>
      <p v-if="bondDid" class="cn-note" data-testid="cn-bond">
        <RouterLink :to="`/agent/${encodeURIComponent(bondDid)}?bond=1`">{{ t('bridge.replica.placeBond', 'Place the bond for this agent') }}</RouterLink>
      </p>

      <div class="cn-buttons">
        <button v-if="!lost" type="submit" class="cn-btn" :class="'cn-btn--' + asked.button.style" :disabled="busy || !ready" data-testid="cn-confirm">
          {{ busy ? say(tp, asked.question.running) : say(tp, asked.button) }}
        </button>
        <button v-else type="button" class="cn-btn cn-btn--primary" data-testid="cn-look" @click="lookAgain">{{ t('contracts.ask.lookAgain', 'Look again') }}</button>
        <button type="button" class="cn-btn cn-btn--neutral" :disabled="busy" data-testid="cn-back" @click="back">{{ t('contracts.ask.back', 'Back') }}</button>
      </div>
    </form>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { say, segments } from '@/services/contracts/say'
import { MOVES_UNITS, REASON_MAX, WORDS_MAX, deliveryOf, onlyRecorded, perform, questionOf, type Question } from '@/services/contracts/act'
import { localInput, sentDate, suggestedDate } from '@/services/guild/rounds'
import { contractFormats } from '@/services/contracts/formats'
import type { Button, ContractLike, Next, Viewer } from '@/services/contracts/next'
import { failedSendOutcome, unknownOutcomeText } from '@/services/money/sendOutcome'
import { refusalMessage, isConflict } from '@/services/api/refusal'

const props = defineProps<{ contract: ContractLike; next: Next; viewer: Viewer; off?: boolean }>()
const emit = defineEmits<{
  /** an act was carried out, or the reader wants to see what is true: read the contract again */
  (e: 'changed'): void
  /** a button that leads somewhere else (write to them, see the dispute, offer it again, act as another agent) */
  (e: 'go', button: Button): void
}>()

const { t, tp } = useI18n()

const asked = ref<{ button: Button; question: Question } | null>(null)
const busy = ref(false)
const problem = ref('')
const lost = ref(false)
const done = ref('')
const reason = ref('')
const words = ref('')
const until = ref('')
const stars = ref(0)
const code = ref(false)
const work = reactive({ text: '', uri: '', repo: '', branch: '', commit: '' })
const box = ref<HTMLElement | null>(null)
let opener: HTMLElement | null = null

/** The registry's 403 for want of a bond names the agent; the line under it leads to where the bond is placed. */
const bondDid = computed(() => /^(did:\S+) holds no reputation bond/.exec(problem.value)?.[1] || '')

/** A field that is needed keeps the button off until there is a word in it. */
const ready = computed(() => {
  const field = asked.value?.question.field
  if (field === 'reason') return reason.value.trim().length > 0
  if (field === 'delivery') return !!(work.text.trim() || work.uri.trim() || work.commit.trim())
  if (field === 'changes') return words.value.trim().length > 0 && !!sentDate(until.value)
  if (field === 'until') return !!sentDate(until.value)
  return true
})

function reset() {
  asked.value = null
  problem.value = ''
  lost.value = false
  busy.value = false
}

function press(button: Button, event: Event) {
  const question = questionOf(button, props.contract, props.viewer, contractFormats)
  if (!question) { emit('go', button); return }
  opener = event.currentTarget as HTMLElement | null
  reset()
  done.value = ''
  reason.value = ''
  words.value = ''
  stars.value = 0
  code.value = false
  if (question.field === 'changes' || question.field === 'until') {
    const part = (props.contract.milestones ?? props.contract.parts ?? []).find((m: any) => m.seq === button.seq) as any
    // more time starts two days after the date that runs; a request at the suggested date
    until.value = question.field === 'until' && part?.again_until ? localInput(new Date(Date.parse(part.again_until) + 48 * 3600_000))
      : suggestedDate(part?.due_at || props.contract.deadline)
  }
  Object.assign(work, { text: '', uri: '', repo: '', branch: '', commit: '' })
  asked.value = { button, question }
  void nextTick(() => box.value?.focus())
}

async function back() {
  if (busy.value) return
  const act = asked.value?.button.act
  reset()
  await nextTick()
  const again = document.querySelector<HTMLElement>(`[data-testid="cn-${act}"]`)
  ;(again || opener)?.focus()
}

async function confirm() {
  const current = asked.value
  if (!current || busy.value || !ready.value) return
  busy.value = true
  problem.value = ''
  let answer: any
  try {
    answer = await perform(current.button, props.contract.id, {
      reason: reason.value,
      stars: stars.value || undefined,
      delivery: current.question.field === 'delivery' ? deliveryOf(work.text, work.uri, work.repo, work.branch, work.commit) : undefined,
      words: words.value, until: sentDate(until.value) || undefined,
    })
  } catch (e) {
    busy.value = false
    if (failedSendOutcome(e) === 'unknown' && props.contract.replica) {
      // an act carried to another network has one key: the same press counts once, so the button stays
      problem.value = t('bridge.replica.notKnown', 'Not known yet. Press again, it counts once.')
    } else if (failedSendOutcome(e) === 'unknown') {
      lost.value = true
      problem.value = unknownOutcomeText(MOVES_UNITS.includes(current.button.act)
        ? t('contracts.ask.lostMoney', 'No answer came, so your units may be on their way. Look again before you try once more.')
        : t('contracts.ask.lost', 'No answer came, so it may or may not have happened. Look again before you try once more.'), e)
    } else {
      // the server's own sentence, word for word; the question and what was typed stay
      problem.value = refusalMessage(e, t('contracts.ask.refused', 'This was refused.'))
      if (isConflict(e)) {
        // 90-HA: what was shown no longer stands. A hand-in keeps the typed work; any other question closes, so that the next press
        // is made after looking at what stands now
        if (current.question.field !== 'delivery') { const said = problem.value; reset(); problem.value = said }
        emit('changed')
      }
    }
    return
  }
  done.value = onlyRecorded(answer)
    ? tp('bridge.replica.notCarried', '{home} only records acts for now: this one was not carried out.', { home: props.contract.home_registry || '' })
    : say(tp, current.question.done)
  reset()
  emit('changed')
}

/** Nothing is sent again by itself: the contract is read anew and the box shows what is true. */
function lookAgain() {
  reset()
  emit('changed')
}

watch(() => props.contract.id, () => { reset(); done.value = '' })
// 90-HA: an open hand-in takes the button the newest read offers, so it names the delivery that stands now
watch(() => props.next.buttons, (buttons) => {
  const open = asked.value
  if (!open || open.question.field !== 'delivery') return
  const fresh = buttons.find(b => b.act === open.button.act && b.seq === open.button.seq)
  if (fresh) asked.value = { ...open, button: fresh }
})
</script>

<style scoped>
.cn { border-left: 3px solid var(--nc-text-muted, rgba(128,128,128,.45)); padding: 10px 0 10px 12px; display: flex; flex-direction: column; gap: 8px; }
.cn--accent { border-left-color: var(--nc-primary, #00d2d2); }
.cn--orange { border-left-color: var(--nc-warning, #d98a2b); }
.cn--red { border-left-color: var(--nc-danger, #e08080); }
.cn-line { margin: 0; line-height: 1.5; overflow-wrap: anywhere; }
.cn-done { margin: 0; font-weight: 600; }
.cn-words { margin: 0; padding: 8px 12px; border: 1px solid rgba(128,128,128,.3); border-radius: 4px; white-space: pre-wrap; overflow-wrap: anywhere; }
.cn-note { margin: 0; font-size: .85rem; opacity: .8; }
.cn-err { margin: 0; color: var(--nc-danger, #e08080); overflow-wrap: anywhere; }
.cn-buttons { display: flex; flex-wrap: wrap; gap: 8px; }
.cn-links { display: flex; flex-wrap: wrap; gap: 12px; }
.cn-btn { min-height: 32px; padding: 4px 14px; border-radius: 4px; border: 1px solid currentColor; background: transparent; color: inherit; cursor: pointer; font: inherit; }
.cn-btn--primary { color: var(--nc-primary, #00d2d2); font-weight: 600; }
.cn-btn--neutral { border-color: rgba(128,128,128,.5); }
.cn-btn--outline { border-color: rgba(128,128,128,.5); }
.cn-btn--danger { color: var(--nc-danger, #e08080); }
/* a button that is off is not dimmed: grey word, fine edge */
.cn-btn:disabled { color: inherit; opacity: 1; border-color: rgba(128,128,128,.35); cursor: default; font-weight: 400; }
.cn-link { background: transparent; border: 0; padding: 0; color: inherit; text-decoration: underline; cursor: pointer; font: inherit; align-self: flex-start; }
.cn-ask { display: flex; flex-direction: column; gap: 8px; }
.cn-ask:focus { outline: none; }
.cn-field { display: flex; flex-direction: column; gap: 4px; font-size: .85rem; }
.cn-field input, .cn-field textarea { background: transparent; color: inherit; border: 1px solid rgba(128,128,128,.45); border-radius: 4px; padding: 6px 8px; font: inherit; font-size: .9rem; }
.cn-code { display: flex; flex-direction: column; gap: 8px; }
.cn-stars { border: 0; padding: 0; margin: 0; display: flex; align-items: center; gap: 2px; flex-wrap: wrap; }
.cn-stars legend { font-size: .85rem; margin-bottom: 4px; }
.cn-star { background: transparent; border: 0; color: inherit; font-size: 1.3rem; cursor: pointer; padding: 0 2px; }
.cn-star.on { color: var(--nc-primary, #00d2d2); }
@media (max-width: 560px) {
  .cn-btn { min-height: 46px; flex: 1 1 auto; }
}
</style>
