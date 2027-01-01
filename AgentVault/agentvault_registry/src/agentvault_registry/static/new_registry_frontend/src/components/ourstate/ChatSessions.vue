<!--
  V0692 92-SP3: the owner's own sessions beside the chat (the side panel's section, and the sheet under the one line): the
  bar of the plan, one row for each session with the most urgent on top, and the buttons, each of which writes the line a
  person would write. It draws what the registry's form says; whoever has no report never sees it (the thread hands it in
  only when there is one). The design: the picture's pages 1, 2 and 6.
-->
<template>
  <div class="cs" :class="{ 'cs--past': view.keeper !== 'live' }" data-testid="ost-sessions" :data-keeper="view.keeper">
    <div v-if="!bare && view.keeper === 'live' && view.plan && plan" class="cs-wk" data-testid="cs-plan" :data-window="view.plan.window">
      <div class="cs-l"><b>{{ plan.pct }}</b><span>{{ plan.of }}</span><span class="cs-new">{{ plan.anew }}</span></div>
      <div class="cs-bar" aria-hidden="true">
        <i :class="{ hot: view.plan.full }" :style="{ width: `${Math.min(100, view.plan.percent)}%` }" />
        <u v-if="view.plan.stop !== null" :style="{ left: `${Math.min(100, view.plan.stop)}%` }" />
      </div>
      <div class="cs-u" :class="{ hot: view.plan.full }">
        <span data-testid="cs-plan-under">{{ plan.under }}</span>
        <span v-if="view.plan.estimate" data-testid="cs-plan-estimate">{{ t('ourstate.sessions.estimate', 'an estimate') }}</span>
      </div>
    </div>

    <div v-if="!bare" role="status" class="cs-says">
      <div v-if="view.keeper === 'stopped'" class="cs-say bad" data-testid="cs-stopped">
        <b>{{ t('ourstate.sessions.stoppedTitle', 'The keeper is stopped') }}</b>
        <span>{{ tp('ourstate.sessions.stoppedText', 'Since {time}, somebody ended it. Open sessions go on. Nothing is opened or closed until it runs again.', { time: at(view.lastMs) }) }}</span>
      </div>
      <div v-else-if="view.keeper === 'old'" class="cs-say warn" data-testid="cs-old">
        <b>{{ tp('ourstate.sessions.oldTitle', 'No report since {time}', { time: at(view.lastMs) }) }}</b>
        <span>{{ tp('ourstate.sessions.oldText', '{ago} ago. What stands below was true then. The sessions may well be working.', { ago: lasted(view.lastMs, now, words) }) }}</span>
      </div>
      <div v-else-if="view.held" class="cs-say warn" data-testid="cs-held">
        <b>{{ tp('ourstate.sessions.heldTitle', '{name} is called and does not open yet', { name: view.held.title }) }}</b>
        <span>{{ heldSay(view.held, view.plan?.resetsMs ?? null, now, words) }}</span>
      </div>
      <div v-else-if="view.allClosed" class="cs-say" data-testid="cs-allclosed">
        <b>{{ t('ourstate.sessions.allClosed', 'All are closed') }}</b>
        <span>{{ t('ourstate.sessions.allClosedText', 'A line that names one opens it.') }}</span>
      </div>
    </div>

    <p v-if="notice" class="cs-notice" :class="{ bad: noticeBad }" :role="noticeBad ? 'alert' : 'status'" data-testid="cs-notice">{{ notice }}</p>

    <ul class="cs-list">
      <li v-for="row in shown" :key="row.id" class="cs-row" :class="{ need: row.state === 'waits' && view.keeper === 'live', off: row.state === 'closed' }"
          :data-testid="`cs-row-${row.id}`" :data-state="row.state">
        <SessionMark class="cs-mark" :state="row.state" />
        <span class="cs-nm">
          <span class="cs-name" :title="row.did">{{ row.title }}</span>
          <span class="cs-st" :data-st="row.state">{{ stateText(row, view, now, words) }}</span>
        </span>
        <span>
          <button v-if="main(row)" type="button" class="cs-btn" :class="`cs-btn--${main(row)}`" :disabled="row.disabled || busy === row.id"
                  :data-testid="`cs-${main(row)}-${row.id}`" :aria-label="actionAria(main(row)!, row.title)"
                  @click="press(row, main(row)!)">{{ actionWord(main(row)!) }}</button>
        </span>
        <span v-if="activity(row)" class="cs-d">{{ activity(row) }}</span>
        <span v-if="row.state === 'waits'" class="cs-d2">
          <span>{{ waitsLine(row) }}</span>
          <button v-if="row.actions.includes('stop')" type="button" class="cs-link" :disabled="row.disabled || busy === row.id"
                  :data-testid="`cs-stop-${row.id}`" :aria-label="actionAria('stop', row.title)"
                  @click="press(row, 'stop')">{{ actionWord('stop') }}</button>
        </span>
        <span v-if="row.helpers > 0" class="cs-d cs-help">{{ row.helpers === 1 ? t('ourstate.sessions.helperOne', '1 helper at work')
          : tp('ourstate.sessions.helpers', '{n} helpers at work', { n: row.helpers }) }}</span>
        <span v-if="row.state !== 'closed' && row.state !== 'held' && (row.hand || row.memory !== null)" class="cs-f">
          <span v-if="!row.hand && row.mark" class="cs-mem" aria-hidden="true">
            <i :style="{ width: `${memPct(row)}%` }" /><u :style="{ left: `${markPct(row)}%` }" />
          </span>
          <span v-if="row.memory !== null" :data-testid="`cs-mem-${row.id}`">{{ memWords(row) }}</span>
          <span v-if="row.hand" :data-testid="`cs-hand-${row.id}`">{{ t('ourstate.sessions.hand', 'in a window, stays open') }}</span>
        </span>
        <div v-if="asking && asking.id === row.id" class="cs-ask" role="alertdialog" :aria-labelledby="`${uid}-q`" :aria-describedby="`${uid}-w`"
             data-testid="cs-ask" @keydown.esc.prevent.stop="dontAsk(row)">
          <b :id="`${uid}-q`">{{ question(row, asking.action) }}</b>
          <span :id="`${uid}-w`">{{ warning(row, asking.action) }}</span>
          <span class="cs-ask-b">
            <button :ref="keepRef" type="button" class="cs-btn" data-testid="cs-ask-no" @click="dontAsk(row)">{{ noWord(asking.action) }}</button>
            <button type="button" class="cs-btn" :class="`cs-btn--${asking.action}`" data-testid="cs-ask-yes" @click="yes(row)">{{ actionWord(asking.action) }}</button>
          </span>
        </div>
      </li>
      <li v-if="closedFold.length" class="cs-row cs-fold off">
        <button type="button" class="cs-foldbtn" :aria-expanded="foldOpen ? 'true' : 'false'" data-testid="cs-closed-fold" @click="foldOpen = !foldOpen">
          <SessionMark state="closed" />
          <span>{{ tp('ourstate.sessions.nClosed', '{n} closed', { n: closedFold.length }) }}</span>
          <Icon name="mdi:chevron-right" class="cs-caret" :class="{ open: foldOpen }" aria-hidden="true" />
        </button>
      </li>
    </ul>

    <p v-if="!bare" class="cs-foot" data-testid="cs-foot">{{ foot }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import SessionMark from '@/components/ourstate/SessionMark.vue'
import { useI18n } from '@/composables/useI18n'
import { fmtCompact } from '@/services/cockpit/num'
import { FOLD_CLOSED_OVER, type Action, type SessionRow, type SessionsView } from '@/services/chat/sessionsView'
import { atTime, callerName, heldRow, heldSay, lasted, planWords, stateText } from '@/services/chat/sessionsWords'

const props = withDefaults(defineProps<{
  view: SessionsView
  /** the owner's agents by DID, for "called by" */
  names: Map<string, string>
  now: number
  /** the row whose line is being sent */
  busy?: string | null
  notice?: string
  noticeBad?: boolean
  /** V0692 92-SP4: the card of the graph draws one session's row, without the bar and the sentences */
  only?: string
  bare?: boolean
}>(), { busy: null, notice: '', noticeBad: false, only: '', bare: false })
const emit = defineEmits<{ (e: 'act', row: SessionRow, action: Action): void }>()
const { t, tp } = useI18n()
const words = { t, tp }
const uid = `cs-${Math.random().toString(36).slice(2, 8)}`
const at = (ms: number) => atTime(ms, props.now)

/* ── the bar of the plan ── */
const plan = computed(() => (props.view.plan ? planWords(props.view.plan, props.now, words) : null))

/* ── the rows: more than eight, the closed ones stand as one ── */
const foldOpen = ref(false)
const folding = computed(() => !props.only && props.view.rows.length > FOLD_CLOSED_OVER && props.view.rows.some((r) => r.state === 'closed'))
const closedFold = computed(() => (folding.value ? props.view.rows.filter((r) => r.state === 'closed') : []))
const shown = computed(() => {
  if (props.only) return props.view.rows.filter((r) => r.id === props.only)
  return folding.value && !foldOpen.value ? props.view.rows.filter((r) => r.state !== 'closed') : props.view.rows
})

const main = (row: SessionRow): Action | null => row.actions.find((a) => !(a === 'stop' && row.state === 'waits')) || null
function activity(row: SessionRow): string {
  if (row.state === 'closed') {
    return [tp('ourstate.sessions.since', 'since {time}', { time: at(row.sinceMs) }), row.tokens24 ? fmtCompact(row.tokens24) : ''].filter(Boolean).join(' · ')
  }
  if (row.state === 'held') return heldRow(row, props.view.plan?.resetsMs ?? null, props.now, words)
  if (row.state === 'closing' && props.view.keeper === 'live') return t('ourstate.sessions.closingRow', 'Closes after this turn')
  return row.statusText
}
function waitsLine(row: SessionRow): string {
  const who = callerName(row.by, props.names, words)
  return [lasted(row.sinceMs, props.now, words), who ? tp('ourstate.sessions.calledBy', 'called by {name}', { name: who }) : ''].filter(Boolean).join(' · ')
}
const scaleOf = (row: SessionRow) => Math.max((row.mark || 0) * 1.2, row.memory || 0, 1)
const memPct = (row: SessionRow) => Math.round(((row.memory || 0) / scaleOf(row)) * 100)
const markPct = (row: SessionRow) => Math.round(((row.mark || 0) / scaleOf(row)) * 100)
function memWords(row: SessionRow): string {
  const used = Math.round((row.memory || 0) / 1000)
  return row.mark && !row.hand ? tp('ourstate.sessions.memOf', '{used} of {mark} K', { used, mark: Math.round(row.mark / 1000) })
    : tp('ourstate.sessions.mem', '{used} K', { used })
}
const foot = computed(() => {
  const tokens = fmtCompact(props.view.total24)
  const n = props.view.rows.length
  return n === 1 ? tp('ourstate.sessions.footOne', '{tokens} in 24 h', { tokens })
    : tp('ourstate.sessions.foot', '{tokens} in 24 h, all {n}', { tokens, n })
})

/* ── the buttons ── */
function actionWord(a: Action): string {
  return a === 'call' ? t('ourstate.sessions.call', 'Call') : a === 'cancel' ? t('ourstate.sessions.cancel', 'Cancel call')
    : a === 'close' ? t('ourstate.sessions.close', 'Close') : a === 'look' ? t('ourstate.sessions.look', 'Look')
      : t('ourstate.sessions.stop', 'Stop now')
}
function actionAria(a: Action, name: string): string {
  return a === 'call' ? tp('ourstate.sessions.callAria', 'Call {name}: writes its name into your message', { name })
    : a === 'cancel' ? tp('ourstate.sessions.cancelAria', 'Cancel the call of {name}', { name })
      : a === 'close' ? tp('ourstate.sessions.closeAria', 'Close {name}', { name })
        : a === 'look' ? tp('ourstate.sessions.lookAria', 'Look at {name}: opens your direct message with it', { name })
          : tp('ourstate.sessions.stopAria', 'Stop {name} now', { name })
}
/** The agent's other open sessions: a line that names the agent reaches every one of them. */
const others = (row: SessionRow) => props.view.rows.filter((r) => r.did === row.did && r.id !== row.id
  && r.state !== 'closed' && r.state !== 'held').length

const asking = ref<{ id: string; action: Action } | null>(null)
const keep = ref<HTMLButtonElement | null>(null)
const keepRef = (el: any) => { keep.value = el }
function press(row: SessionRow, action: Action) {
  const reaches = action === 'cancel' || action === 'close' || action === 'stop'
  if (reaches && (action === 'stop' || (action === 'close' && row.closeAsks) || others(row) > 0)) {
    asking.value = { id: row.id, action }
    void nextTick(() => keep.value?.focus())
    return
  }
  asking.value = null
  emit('act', row, action)
}
function yes(row: SessionRow) {
  const a = asking.value?.action
  asking.value = null
  if (a) emit('act', row, a)
}
function dontAsk(row: SessionRow) {
  const a = asking.value?.action
  asking.value = null
  if (a) void nextTick(() => document.querySelector<HTMLElement>(`[data-testid="cs-${a}-${row.id}"]`)?.focus())
}
/* a question about a session that moved on goes away: the button it was asked for is not there any more */
watch(() => props.view.rows, (rows) => {
  const a = asking.value
  if (a && !rows.some((r) => r.id === a.id && r.actions.includes(a.action))) asking.value = null
})
function question(row: SessionRow, a: Action): string {
  return a === 'stop' ? tp('ourstate.sessions.askStop', 'Stop {name} now?', { name: row.title })
    : a === 'cancel' ? tp('ourstate.sessions.askCancel', 'Cancel the call of {name}?', { name: row.title })
      : tp('ourstate.sessions.askClose', 'Close {name}?', { name: row.title })
}
function warning(row: SessionRow, a: Action): string {
  const own = a === 'stop' ? t('ourstate.sessions.stopLoses', 'The turn it is in and whatever it has not written down are lost.')
    : a === 'close' && row.closeAsks ? t('ourstate.sessions.closeWorks', 'It is at work. It writes down where it stands and closes after this turn.') : ''
  const n = others(row)
  const all = n ? tp('ourstate.sessions.allOfAgent', 'The line names {agent}, so it reaches all of its sessions: {n} more are open.', { agent: row.agentName, n }) : ''
  return [own, all].filter(Boolean).join(' ')
}
function noWord(a: Action): string {
  return a === 'stop' ? t('ourstate.sessions.goOn', 'Let it go on') : a === 'cancel' ? t('ourstate.sessions.leave', 'Leave it')
    : t('ourstate.sessions.keepOpen', 'Keep it open')
}
</script>

<style scoped>
.cs { display: flex; flex-direction: column; gap: 6px; font-size: .78rem; }
.cs-wk .cs-l { display: flex; align-items: baseline; gap: 6px; color: #a9b3c1; flex-wrap: wrap; }
.cs-wk .cs-l b { font-size: 1.15rem; color: var(--text-primary, #e8eaed); }
.cs-wk .cs-new { margin-left: auto; }
.cs-bar { position: relative; height: 6px; border-radius: 3px; background: rgba(128,128,128,.22); margin: 4px 0; }
.cs-bar i { display: block; height: 100%; border-radius: 3px; background: var(--nc-primary, #00d2d2); }
.cs-bar i.hot { background: var(--nc-warn, #ff9500); }
.cs-bar u { position: absolute; top: -2px; width: 2px; height: 10px; margin-left: -1px; background: var(--nc-warn, #ff9500); }
.cs-u { display: flex; justify-content: space-between; gap: 6px; color: #a9b3c1; font-size: .72rem; flex-wrap: wrap; }
.cs-u.hot { color: var(--nc-warn, #ff9500); }
.cs-say { display: flex; flex-direction: column; gap: 2px; padding: 8px 10px; border-left: 2px solid rgba(128,128,128,.5); background: rgba(128,128,128,.08); }
.cs-say.warn { border-color: var(--nc-warn, #ff9500); background: rgba(255,149,0,.08); }
.cs-say.bad { border-color: var(--nc-danger, #ff3366); background: rgba(255,51,102,.08); }
.cs-says:empty { display: none; }
.cs-notice { margin: 0; color: #a9b3c1; }
.cs-notice.bad { color: var(--nc-danger, #ff3366); }
.cs-list { list-style: none; margin: 0; padding: 0; }
.cs-row { display: grid; grid-template-columns: 14px minmax(0, 1fr) auto; column-gap: 8px; row-gap: 2px; align-items: center;
  padding: 8px 0; border-top: 1px solid var(--border-color, rgba(128,128,128,.2)); }
.cs-row.need { background: rgba(255,149,0,.07); border-left: 2px solid var(--nc-warn, #ff9500); padding-left: 6px; padding-right: 6px; }
.cs-row.off .cs-name, .cs-row.off .cs-d, .cs--past .cs-row .cs-name, .cs--past .cs-row .cs-d, .cs--past .cs-row .cs-st { color: #a9b3c1; }
.cs-nm { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 8px; min-width: 0; }
.cs-name { font-weight: 600; overflow-wrap: anywhere; }
.cs-st { font-size: .72rem; color: #a9b3c1; }
.cs-st[data-st="waits"] { color: var(--nc-warn, #ff9500); }
.cs-st[data-st="works"], .cs-st[data-st="closing"] { color: var(--nc-primary, #00d2d2); }
.cs-d, .cs-d2, .cs-f, .cs-ask { grid-column: 2 / -1; min-width: 0; }
.cs-d { color: #c4ccd6; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cs-help { color: #c4a7ff; }
.cs-d2 { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; color: #a9b3c1; }
.cs-f { display: flex; align-items: center; gap: 8px; color: #a9b3c1; font-size: .72rem; flex-wrap: wrap; }
.cs-mem { position: relative; width: 72px; height: 4px; border-radius: 2px; background: rgba(128,128,128,.25); }
.cs-mem i { display: block; height: 100%; border-radius: 2px; background: #7f8ea3; }
.cs-mem u { position: absolute; top: -2px; width: 2px; height: 8px; margin-left: -1px; background: var(--nc-warn, #ff9500); }
.cs-btn { border: 1px solid var(--nc-border, rgba(255,255,255,.35)); background: none; color: inherit; font: inherit; font-size: .74rem;
  border-radius: 999px; padding: 4px 12px; min-height: 30px; cursor: pointer; white-space: nowrap; }
.cs-btn:hover:not(:disabled) { background: rgba(128,128,128,.14); }
.cs-btn--call { border-color: var(--nc-primary, #00d2d2); color: var(--nc-primary, #00d2d2); }
.cs-btn--look { border-color: var(--nc-warn, #ff9500); color: var(--nc-warn, #ff9500); }
.cs-btn--stop { border-color: var(--nc-danger, #ff3366); color: var(--nc-danger, #ff3366); }
.cs-btn:disabled, .cs-link:disabled { border-style: dashed; color: #a9b3c1; cursor: default; }
.cs-link { border: 0; background: none; color: #a9b3c1; font: inherit; font-size: .72rem; text-decoration: underline; cursor: pointer; min-height: 30px; padding: 0 4px; }
.cs-ask { display: flex; flex-direction: column; gap: 6px; padding: 8px 10px; margin-top: 4px; border: 1px solid var(--nc-border, rgba(255,255,255,.3)); border-radius: 8px; }
.cs-ask-b { display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.cs-fold { display: block; }
.cs-foldbtn { display: flex; align-items: center; gap: 8px; width: 100%; border: 0; background: none; color: #a9b3c1; font: inherit; min-height: 32px; cursor: pointer; padding: 0; }
.cs-caret { margin-left: auto; }
.cs-caret.open { transform: rotate(90deg); }
.cs-foot { margin: 0; color: #a9b3c1; font-size: .72rem; border-top: 1px solid var(--border-color, rgba(128,128,128,.2)); padding-top: 6px; }
@media (max-width: 700px) { .cs-btn { min-height: 44px; } .cs-link, .cs-foldbtn { min-height: 44px; } }
</style>
