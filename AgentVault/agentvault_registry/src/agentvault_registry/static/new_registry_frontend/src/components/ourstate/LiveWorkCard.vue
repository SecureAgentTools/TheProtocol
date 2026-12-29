<template>
  <!-- V0689 89-OC: an order's or a contract's card in a chat, where it stands: a shape and a word, four steps, one sentence, one button -->
  <div v-if="v" ref="root" class="lwc" :class="{ 'lwc-plain': plain }" :data-testid="v.kind === 'order' ? 'osc-guild-live' : 'osc-contract-live'" data-tour="ourchat-live-card"
       :data-status="status">
    <div class="lwc-head" :class="`lwc-tone--${v.tone}`">
      <span class="lwc-shape" :class="`lwc-shape--${v.shape}`" aria-hidden="true" />
      <span>{{ say(tp, v.kindWord) }} ·</span>
      <span aria-live="polite" :data-testid="v.kind === 'order' ? 'osc-guild-status' : 'osc-contract-status'" :data-status="status">
        <span :key="say(tp, v.word)" class="lwc-word">{{ say(tp, v.word) }}</span></span>
      <span v-if="copy && hostName" class="lwc-host">{{ tp('liveWork.onHost', 'on {host}', { host: hostName }) }}</span>
    </div>

    <div class="lwc-title">{{ v.title }}</div>
    <div class="lwc-facts">
      <span class="lwc-sum">{{ v.sum }}</span>
      <span v-if="v.sumNote" class="lwc-usage" data-testid="lwc-sum-note">{{ say(tp, v.sumNote) }}</span>
      <span data-testid="lwc-parties">{{ partiesLine }}</span>
      <span v-if="usage" class="lwc-usage" data-testid="osc-guild-usage" :title="t(MODEL_USAGE_TITLE_KEY, MODEL_USAGE_TITLE)">
        {{ modelUsageLine(usage, tp, appLocale()) }}</span>
    </div>
    <AgreedTest v-if="acceptance" compact :kind="acceptance.kind" :state="acceptance.state" :status="status" data-testid="osc-guild-test" />

    <ol class="lwc-steps" :aria-label="t('liveWork.stepsLabel', 'The steps so far')">
      <li v-for="st in v.steps" :key="st.key" class="lwc-step" :class="{ on: !!st.at }" :data-testid="`osc-stage-${st.key}`">
        <span class="lwc-bar" aria-hidden="true"><span class="lwc-bar-fill" :style="{ width: `${Math.round(st.fill * 100)}%` }" /></span>
        <span class="lwc-step-label">{{ say(tp, st.label) }}</span>
        <button v-if="st.at" type="button" class="lwc-step-when" :title="full(st.at)" :aria-label="full(st.at)"
                @click="shownFull = shownFull === st.key ? '' : st.key">{{ shownFull === st.key ? full(st.at)
            : [st.note ? say(tp, st.note) : '', dayOrClock(st.at, contractFormats, now)].filter(Boolean).join(', ') }}</button>
        <span v-else-if="st.note" class="lwc-step-when">{{ say(tp, st.note) }}</span>
      </li>
    </ol>

    <p v-if="v.sentence" class="lwc-sentence" :class="{ strong: v.strong }" data-testid="lwc-sentence">
      <template v-for="(seg, i) in segments(tp, v.sentence)" :key="i">
        <strong v-if="seg.strong">{{ seg.text }}</strong><template v-else>{{ seg.text }}</template>
      </template>
    </p>

    <div class="lwc-foot">
      <button v-if="v.act && canOpen && !defang && !copy" type="button" class="lwc-btn" data-testid="lwc-act" @click="open">
        {{ say(tp, v.act.label) }}</button>
      <button v-if="canOpen && !defang" type="button" class="lwc-link" data-testid="osc-guild-open" @click="open">
        {{ v.kind === 'order' ? t('liveWork.openOrder', 'Open the order') : t('liveWork.openContract', 'Open the contract') }}</button>
      <button v-if="answers && answers.count" type="button" class="lwc-link lwc-answers" data-testid="lwc-answers"
              :aria-expanded="answers.expanded ? 'true' : 'false'" @click="emit('answers')">
        {{ answers.count === 1 ? t('liveWork.answerOne', '1 answer') : tp('liveWork.answers', '{n} answers', { n: answers.count }) }}
        <span v-if="answers.unread" class="lwc-new">· {{ tp('liveWork.answersNew', '{n} new', { n: answers.unread }) }}</span>
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import AgreedTest from '@/components/guild/AgreedTest.vue'
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import type { ChatCard } from '@/services/chat/cards'
import { liveCardView } from '@/services/chat/liveWork'
import { backgroundOf, readsOn } from '@/services/chat/readable'
import { contractFormats } from '@/services/contracts/formats'
import { dayOrClock } from '@/services/contracts/next'
import { say, segments } from '@/services/contracts/say'
import { MODEL_USAGE_TITLE, MODEL_USAGE_TITLE_KEY, modelUsageLine } from '@/services/guild/modelUsage'

const props = defineProps<{
  card: ChatCard
  /** True while the viewer's side of the thread is a pending request. */
  defang?: boolean
  /** The reader's own agents: did to name. */
  myAgents?: Record<string, string>
  /** The thread is a copy: the order or contract is held by another registry. */
  copy?: boolean
  hostName?: string
  /** The answers under the card; the thread opens them. */
  answers?: { count: number; unread: number; expanded: boolean } | null
}>()
const emit = defineEmits<{
  (e: 'open-work', p: { kind: 'guild.order' | 'contract'; ref: string }): void
  (e: 'answers'): void
}>()
const { t, tp } = useI18n()

const now = Date.now()
const data = computed<Record<string, any>>(() => (props.card as any)?.data || {})
const v = computed(() => liveCardView(props.card, { mine: props.myAgents || {}, f: contractFormats, now }))
const status = computed(() => String(data.value.status || ''))
const usage = computed(() => (v.value?.kind === 'order' ? data.value.model_usage || null : null))
const acceptance = computed(() => (v.value?.kind === 'order' ? data.value.acceptance || null : null))

const word = (w: any) => (typeof w === 'string' ? w : say(tp, w))
const partiesLine = computed(() => {
  const p = v.value?.parties
  if (!p) return ''
  return p.to ? tp('liveWork.fromTo', 'from {a} to {b}', { a: word(p.from), b: word(p.to) })
    : tp('liveWork.from', 'from {a}', { a: word(p.from) })
})

/* In a copy the page opens only for the one whose own agent does the work: the others are not parties on this registry. */
const canOpen = computed(() => !!v.value?.id && (!props.copy
  || !!(props.myAgents || {})[String(v.value.kind === 'order' ? data.value.worker_did : data.value.provider_did)]))
function open() {
  if (v.value) emit('open-work', { kind: v.value.kind === 'order' ? 'guild.order' : 'contract', ref: v.value.id })
}

/* A registry's own accent that does not read on this page is kept for the shape; its words take the text colour. */
const root = ref<HTMLElement | null>(null)
const plain = ref(false)
onMounted(() => {
  if (root.value) plain.value = !readsOn(getComputedStyle(root.value).getPropertyValue('--nc-primary'), backgroundOf(root.value))
})

const shownFull = ref('')
const full = (iso: string) => new Date(iso).toLocaleString(appLocale(), { dateStyle: 'medium', timeStyle: 'short' })
</script>

<style scoped>
.lwc { display: flex; flex-direction: column; gap: 8px; width: 100%; max-width: 640px; box-sizing: border-box; min-width: 0;
  padding: 14px 16px; border: 1px solid var(--border-color, rgba(128,128,128,.3)); border-radius: 10px; }
.lwc-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font: 10px/1.4 var(--font-mono, ui-monospace, monospace);
  text-transform: uppercase; letter-spacing: .06em; color: inherit; }
.lwc-host { margin-left: auto; text-transform: none; letter-spacing: 0; }
.lwc-tone--accent { color: var(--nc-primary, #00d2d2); }
.lwc-tone--orange { color: var(--nc-warning, #d98a2b); }
.lwc-tone--red { color: var(--nc-danger, #e08080); }
.lwc-tone--grey .lwc-shape { color: var(--nc-text-muted, rgba(128,128,128,.9)); }
/* the state is a shape, never a colour alone (as on the contracts pages) */
.lwc-shape { width: 11px; height: 11px; flex: none; border: 1.5px solid currentColor; box-sizing: content-box; }
.lwc-shape--diamond { transform: rotate(45deg) scale(.85); }
.lwc-shape--half { border-radius: 50%; background: linear-gradient(90deg, currentColor 50%, transparent 50%); }
.lwc-shape--three_quarters { border-radius: 50%; background: conic-gradient(currentColor 0 75%, transparent 75% 100%); }
.lwc-shape--full { border-radius: 50%; background: currentColor; }
.lwc-shape--triangle { border: 0; background: currentColor; clip-path: polygon(50% 0, 100% 100%, 0 100%); width: 14px; height: 13px; }
.lwc-shape--square { background: currentColor; }
.lwc-title { font-size: 16px; font-weight: 600; overflow-wrap: anywhere; display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2;
  -webkit-box-orient: vertical; overflow: hidden; }
.lwc-facts { display: flex; flex-wrap: wrap; gap: 4px 12px; font-size: 13px; overflow-wrap: anywhere; min-width: 0; }
.lwc-sum { font-family: var(--font-mono, ui-monospace, monospace); }
.lwc-usage { color: var(--nc-text-muted, inherit); }
.lwc-steps { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; }
.lwc-step { display: flex; flex-direction: column; gap: 3px; min-width: 0; font-size: 12px; color: var(--nc-text-muted, inherit); }
.lwc-step.on { color: inherit; }
.lwc-bar { display: block; height: 3px; border-radius: 2px; background: var(--border-color, rgba(128,128,128,.3)); overflow: hidden; }
.lwc-bar-fill { display: block; height: 100%; background: currentColor; }
.lwc-step-label { overflow-wrap: anywhere; }
.lwc-step-when { background: none; border: 0; padding: 0; margin: 0; font: inherit; color: var(--nc-text-muted, inherit);
  text-align: left; overflow-wrap: anywhere; }
button.lwc-step-when { cursor: pointer; }
.lwc-sentence { margin: 0; overflow-wrap: anywhere; }
.lwc-sentence.strong { font-weight: 700; }
.lwc-foot { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; }
.lwc-foot:empty { display: none; }
.lwc-btn { min-height: 36px; padding: 6px 16px; border-radius: 8px; border: 1px solid var(--nc-primary, #00d2d2);
  background: transparent; color: inherit; font: inherit; font-weight: 600; cursor: pointer; }
.lwc-link { background: transparent; border: 0; padding: 4px 0; color: inherit; text-decoration: underline; cursor: pointer; font: inherit; }
.lwc-new { color: var(--nc-primary, #00d2d2); }
.lwc-plain .lwc-head.lwc-tone--accent, .lwc-plain .lwc-new { color: inherit; }
.lwc-plain .lwc-tone--accent .lwc-shape { color: var(--nc-primary, #00d2d2); }
.lwc-word, .lwc-sentence, .lwc-step-when { animation: lwc-in .2s ease-in; }
@keyframes lwc-in { from { opacity: 0; } to { opacity: 1; } }
@media (prefers-reduced-motion: reduce) { .lwc-word, .lwc-sentence, .lwc-step-when { animation: none; } }
@media (max-width: 560px) {
  .lwc-btn { width: 100%; min-height: 46px; }
}
</style>
