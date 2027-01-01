<!--
  V0692 92-M4: one proposal: what holds now beside what is proposed, the line it gives as its reason, and the yes or no. The
  answer names the version on the page (and the version of what it replaces): if either changed meanwhile nothing happens and
  the page shows the new text. Why a named agent may not answer comes from the registry, never worked out here.
-->
<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import QuoteLine from '@/components/memory/QuoteLine.vue'
import { useI18n } from '@/composables/useI18n'
import { memoryApi, type MemoryEntry, type Waiting } from '@/services/api/memory'
import { day, dayTime, KIND_WORDS, ownTitle, whoName } from '@/services/memory/words'
import { codeOf, refusalWords } from '@/services/memory/refusals'
import { wordDiff } from '@/services/memory/worddiff'
import '@/components/memory/memory.css'

const { t, tp } = useI18n()
const route = useRoute()
const id = computed(() => String(route.params.id || ''))

const p = ref<Waiting | null>(null)
const failed = ref('')
const gone = ref(false)
const busy = ref(false)
const answered = ref<{ yes: boolean; entry: MemoryEntry } | null>(null)

async function load() {
  try { p.value = await memoryApi.proposal(id.value); gone.value = false }
  catch (e) {
    p.value = null
    if (codeOf(e) === 'no_entry' || codeOf(e) === 'not_waiting') gone.value = true
    else failed.value = refusalWords(e, t)
  }
}
onMounted(load)
watch(id, () => { p.value = null; failed.value = ''; gone.value = false; answered.value = null; load() })

const diff = computed(() => (p.value?.old ? wordDiff(p.value.old.text || '', p.value.text || '') : null))
const binds = computed(() => p.value?.kind === 'rule' || p.value?.kind === 'decision')
const why = computed(() => {
  const x = p.value
  if (!x?.only_you) return ''
  const name = x.named || ''
  const words: Record<string, [string, string]> = {
    own_writing: ['memory.only.ownWriting', '{name} wrote it.'],
    stranger: ['memory.only.stranger', 'It quotes a stranger.'],
    owner_words: ['memory.only.ownerWords', 'It holds your own words.'],
    owner_confirmed: ['memory.only.ownerConfirmed', 'You wrote or confirmed what it would replace.'],
    own_lane: ['memory.only.ownLane', 'It is in {name}\'s own lane.'],
    not_named_here: ['memory.only.notNamed', '{name} is not named for this lane and kind.'],
  }
  const w = words[x.only_you] || words.not_named_here
  return `${tp('memory.only.you', 'Only you can answer this one: {name} may not.', { name })} ${tp(w[0], w[1], { name })}`
})

async function answer(yes: boolean) {
  const x = p.value
  if (!x || busy.value) return
  busy.value = true
  failed.value = ''
  try {
    const entry = await memoryApi.answer(x.id, { seen_version: x.version, answer: yes ? 'yes' : 'no', ...(x.old ? { rule_version: x.old.version } : {}) })
    answered.value = { yes, entry: entry as MemoryEntry }
    p.value = null
  } catch (e) {
    failed.value = refusalWords(e, t)
    await load()
  } finally { busy.value = false }
}
</script>

<template>
  <div class="mm" data-testid="memory-proposal-page">
    <RouterLink class="mm-back" :to="{ name: 'needs-you' }">‹ {{ t('memory.proposal.back', 'Needs you') }}</RouterLink>
    <p v-if="failed" class="mm-warn" role="alert" data-testid="memory-proposal-failed">{{ failed }}</p>
    <p v-if="!p && !answered && !gone && !failed" class="mm-note" data-testid="memory-proposal-loading">{{ t('memory.reading', 'Reading…') }}</p>
    <p v-if="gone" class="mm-note" data-testid="memory-proposal-gone">{{ t('memory.refusal.notWaiting', 'This proposal does not wait any more.') }}</p>

    <div v-if="answered" data-testid="memory-answered">
      <p class="mm-ok" role="status">{{ answered.yes ? t('memory.proposal.yesDone', 'Done: it holds now.') : t('memory.proposal.noDone', 'Declined. What held before still holds.') }}</p>
      <div class="mm-btns">
        <RouterLink class="mm-btn cy" :to="{ name: 'needs-you' }">{{ t('memory.proposal.back', 'Needs you') }}</RouterLink>
        <RouterLink v-if="answered.yes" class="mm-btn" :to="{ name: 'memory-entry', params: { id: answered.entry.id } }">{{ t('memory.read', 'Read') }}</RouterLink>
      </div>
    </div>

    <template v-if="p">
      <h1 class="mm-h">{{ tp('memory.entry.title', '{kind} in {lane}', { kind: t(KIND_WORDS[p.kind][0], KIND_WORDS[p.kind][1]), lane: p.lane }) }}
        <span class="mm-chip warn">{{ t('memory.proposal.waits', 'waits for your yes') }}</span></h1>
      <p class="mm-lead">{{ tp('memory.proposal.lead', '{who} proposes it · {when} · closes {end}', { who: whoName(p.author, t, p.role), when: dayTime(p.updated_at), end: day(p.until) }) }}</p>
      <p v-if="p.plain" class="mm-note" data-testid="memory-plain">{{ t('memory.proposal.plain', 'From a plain model.') }}</p>

      <div class="mm-two">
        <div v-if="p.old && diff" class="mm-ver" data-testid="memory-old"><h3>{{ tp('memory.proposal.now', 'In force now · version {n}', { n: p.old.version }) }}</h3><template
          v-for="(piece, i) in diff.old" :key="i"><del v-if="piece.changed">{{ piece.text }}</del><template v-else>{{ piece.text }}</template></template></div>
        <div class="mm-ver new" data-testid="memory-new"><h3>{{ p.old ? tp('memory.proposal.proposedN', 'Proposed · version {n}', { n: p.old.version + 1 }) : t('memory.proposal.proposed', 'Proposed') }}</h3><template
          v-if="ownTitle(p)">{{ p.title + '\n' }}</template><template v-if="diff"><template
          v-for="(piece, i) in diff.new" :key="i"><ins v-if="piece.changed">{{ piece.text }}</ins><template v-else>{{ piece.text }}</template></template></template><template v-else>{{ p.text }}</template></div>
      </div>

      <template v-if="p.reason">
        <div class="mm-label">{{ t('memory.why', 'Why') }}</div>
        <QuoteLine :line="p.reason" />
      </template>
      <template v-if="p.line">
        <div class="mm-label">{{ t('memory.proposal.stranger', 'Words of a stranger') }}</div>
        <QuoteLine :line="p.line" warn />
      </template>
      <div v-if="p.marked" class="mm-btns">
        <button type="button" class="mm-btn" :disabled="busy" data-testid="memory-unmark" @click="memoryApi.unmark(p!.id).then(load).catch((e: unknown) => (failed = refusalWords(e, t)))">{{ t('memory.entry.unmark', 'Take the mark off') }}</button>
      </div>

      <div class="mm-btns">
        <button type="button" class="mm-btn cy" :disabled="busy || p.marked" data-testid="memory-yes" @click="answer(true)">{{ binds ? t('memory.proposal.yesBinds', 'Yes, this binds') : t('memory.proposal.yesKeep', 'Yes, keep it') }}</button>
        <button type="button" class="mm-btn" :disabled="busy" data-testid="memory-no" @click="answer(false)">{{ t('memory.proposal.no', 'No') }}</button>
      </div>
      <p v-if="p.marked" class="mm-note" data-testid="memory-marked-first">{{ t('memory.proposal.markedFirst', 'To say yes, take the mark off first.') }}</p>
      <p class="mm-note">{{ p.old
        ? tp('memory.proposal.noteReplace', 'Your yes is for version {new} in place of version {old}. If it changes before you answer, nothing happens and this page shows the new text.', { new: p.old.version + 1, old: p.old.version })
        : t('memory.proposal.note', 'Your yes is for the text on this page. If it changes before you answer, nothing happens and the page shows the new text.') }}</p>
      <p v-if="why" class="mm-note" data-testid="memory-only-you">{{ why }}</p>
    </template>
  </div>
</template>
