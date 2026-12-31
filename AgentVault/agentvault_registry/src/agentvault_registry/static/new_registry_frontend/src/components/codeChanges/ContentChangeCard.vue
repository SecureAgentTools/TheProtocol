<!--
  One content change, as its organization's members read it: its kind and state, our checker's verdict, the ballot, where it is shown, what the registry took back, the before and
  after, and the steps this reader may take (vote, undo, withdraw, the signed record). Moved out of ContentChangesPanel for V0691 91-OL2 (DESIGN_91OL.md, "A look for every
  organization"): the part "Look" of the organization's page draws the same card. Without a line (`lineSlug` empty) there is no signed record: it is the line's.
-->
<template>
  <li class="cnt-card" :data-testid="`cnt-${c.id}`">
    <p class="cnt-top"><span class="cnt-tag">{{ kindWord(String(c.kind), tr) }}</span> <span class="cnt-tag" :data-state="c.state">{{ stateWord(String(c.state), tr) }}</span></p>
    <p class="cnt-title">{{ c.title }}</p>
    <p class="cnt-small" data-testid="cnt-summary">{{ contentSummary(c, tr) }}</p>
    <p v-if="c.kind === 'compliance_pack'" class="cnt-small" data-testid="cnt-pack-note">{{ t('contentChanges.packNote', 'A pack records the organization’s own policy values: stored, voted on and carried in the signed report. No rail enforces it in this release.') }}</p>
    <p class="cnt-small" data-testid="cnt-checker">{{ checkerLine(c, tr) }}</p>
    <p v-if="ballotLine(c, tr)" class="cnt-small" data-testid="cnt-ballot">{{ ballotLine(c, tr) }}</p>
    <p v-if="shownLine(c, tr, formatDate)" class="cnt-small" data-testid="cnt-shown">{{ shownLine(c, tr, formatDate) }}</p>
    <p v-for="(line, i) in takenBackLines(c, tr, formatDate)" :key="i" class="cnt-small cnt-taken" data-testid="cnt-taken-back">{{ line }}</p>
    <div v-if="diff" class="cnt-diff" data-testid="cnt-diff">
      <p class="cnt-small"><span class="cnt-label">{{ t('contentChanges.before', 'Before') }}</span> <code>{{ diff.before || '-' }}</code></p>
      <p class="cnt-small"><span class="cnt-label">{{ t('contentChanges.after', 'After') }}</span> <code>{{ diff.after || '-' }}</code></p>
    </div>
    <p v-if="c.apply_error" class="cnt-refusal" role="alert">{{ takenBackLine(c.refused_by, tr, formatDate) || c.apply_error }}</p>

    <div v-if="c.ballot?.can_vote" class="cnt-act" data-testid="cnt-vote">
      <template v-if="confirming?.kind === 'vote'">
        <p class="cnt-small">{{ confirming?.vote ? t('contentChanges.confirmFor', 'Vote for this change? A vote is never changed.') : t('contentChanges.confirmAgainst', 'Vote against this change? A vote is never changed.') }}</p>
        <div class="cnt-row">
          <button type="button" class="cnt-btn primary" :disabled="acting" data-testid="cnt-vote-confirm" @click="vote(!!confirming?.vote)">{{ t('contentChanges.cast', 'Cast the vote') }}</button>
          <button type="button" class="cnt-btn" :disabled="acting" @click="confirming = null">{{ t('contributions.form.cancel', 'Cancel') }}</button>
        </div>
      </template>
      <p v-else-if="!agentDid" class="cnt-small" data-testid="cnt-vote-agent">{{ t('contributions.vote.needAgent', 'Choose one of your agents first: the vote goes through an agent, as on the main line.') }}</p>
      <div v-else class="cnt-row">
        <button type="button" class="cnt-btn" data-testid="cnt-vote-for" @click="confirming = { kind: 'vote', vote: true }">{{ t('contributions.vote.for', 'Vote for') }}</button>
        <button type="button" class="cnt-btn" data-testid="cnt-vote-against" @click="confirming = { kind: 'vote', vote: false }">{{ t('contributions.vote.against', 'Vote against') }}</button>
      </div>
    </div>
    <p v-else-if="c.ballot?.my_vote" class="cnt-small cnt-ok" data-testid="cnt-voted">{{ t('contentChanges.voted', 'Your vote is in. A vote is never changed.') }}</p>
    <!-- 91-OL2: a plain member of an organization without a line reads every change and proposes; its owners and admins vote -->
    <p v-else-if="!lineSlug && c.state === 'balloting'" class="cnt-small" data-testid="cnt-who-votes">{{ t('contentChanges.look.whoVotes', 'The owners and admins vote. You read every change, and you can propose one.') }}</p>

    <div v-if="c.can_undo" class="cnt-act" data-testid="cnt-undo-box">
      <template v-if="confirming?.kind === 'undo'">
        <p class="cnt-small">{{ t('contentChanges.undoConfirm', 'Put back exactly what this change replaced? It is refused if something else changed the content since.') }}</p>
        <div class="cnt-row">
          <button type="button" class="cnt-btn danger" :disabled="acting" data-testid="cnt-undo-confirm" @click="undo">{{ t('contentChanges.undoNow', 'Undo it') }}</button>
          <button type="button" class="cnt-btn" :disabled="acting" @click="confirming = null">{{ t('contributions.form.cancel', 'Cancel') }}</button>
        </div>
      </template>
      <button v-else type="button" class="cnt-btn" data-testid="cnt-undo" @click="confirming = { kind: 'undo' }">{{ t('contentChanges.undo', 'Undo this change') }}</button>
    </div>
    <button v-if="c.state === 'balloting' && me !== null && c.proposer_developer_id === me" type="button" class="cnt-btn" :disabled="acting" data-testid="cnt-withdraw" @click="withdraw">{{ t('contentChanges.withdraw', 'Withdraw it') }}</button>
    <button v-if="lineSlug" type="button" class="cnt-btn" :disabled="acting" data-testid="cnt-record" @click="record">{{ t('contentChanges.record', 'Download the signed record') }}</button>
    <p v-if="refusal" class="cnt-refusal" role="alert" :data-testid="`cnt-refusal-${c.id}`">{{ refusal }}</p>
  </li>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { refusalWords } from '@/services/api/codeChanges'
import { getRecord } from '@/services/api/distributionReports'
import { downloadSigned } from '@/services/contentChanges/download'
import { undoContentChange, voteContentChange, withdrawContentChange, type ContentRecord } from '@/services/api/contentChanges'
import { useTr } from '@/services/codeChanges/tr'
import { appliedDiff, ballotLine, checkerLine, contentSummary, kindWord, shownLine, stateWord, takenBackLine, takenBackLines } from '@/services/contentChanges/words'
import { formatDate } from '@/i18n'

const props = withDefaults(defineProps<{ c: ContentRecord; me: number | null; agentDid: string; lineSlug?: string }>(), { lineSlug: '' })
const emit = defineEmits<{ (e: 'changed', rec: ContentRecord): void }>()
const { t } = useI18n()
const tr = useTr()

const acting = ref(false)
const refusal = ref('')
const confirming = ref<{ kind: 'vote' | 'undo'; vote?: boolean } | null>(null)
const diff = computed(() => appliedDiff(props.c))

async function run(step: () => Promise<ContentRecord>) {
  acting.value = true; refusal.value = ''
  try { emit('changed', await step()); confirming.value = null } catch (e) { refusal.value = refusalWords(e, t('codeChanges.failed', 'The registry did not take it.')) } finally { acting.value = false }
}
async function record() {
  acting.value = true; refusal.value = ''
  try { downloadSigned(await getRecord(props.lineSlug, String(props.c.id))) } catch (e) { refusal.value = refusalWords(e, t('codeChanges.failed', 'The registry did not take it.')) } finally { acting.value = false }
}
const vote = (v: boolean) => run(() => voteContentChange(String(props.c.id), v))
const undo = () => run(() => undoContentChange(String(props.c.id), ''))
const withdraw = () => run(() => withdrawContentChange(String(props.c.id), ''))
</script>

<style scoped>
.cnt-card { --cyan: var(--nc-primary, #00d2d2); --cyan-rgb: var(--nc-primary-rgb, 0, 210, 210); --muted: #8b97a6; --bright: #e8eaed; --mono: 'IBM Plex Mono', monospace; display: grid; gap: .45rem; padding: .85rem .95rem; background: rgba(var(--cyan-rgb), .035); border: 1px solid rgba(var(--cyan-rgb), .16); border-radius: 12px; min-width: 0; list-style: none; }
.cnt-top { margin: 0; display: flex; flex-wrap: wrap; gap: .4rem; }
.cnt-tag { font: 700 10px/1 var(--mono); letter-spacing: .06em; text-transform: uppercase; border-radius: 999px; padding: 4px 8px; border: 1px solid rgba(var(--cyan-rgb), .3); color: var(--cyan); }
.cnt-tag[data-state='applied'] { color: #34d399; border-color: rgba(16, 185, 129, .4); }
.cnt-tag[data-state='failed'], .cnt-tag[data-state='apply_failed'] { color: #fca5a5; border-color: rgba(248, 113, 113, .4); }
.cnt-tag[data-state='undone'], .cnt-tag[data-state='withdrawn'] { color: var(--muted); border-color: rgba(255, 255, 255, .15); }
.cnt-title { margin: 0; font-size: .92rem; font-weight: 500; color: var(--bright); overflow-wrap: anywhere; }
.cnt-small { margin: 0; font-size: .78rem; line-height: 1.5; color: #aab4c0; overflow-wrap: anywhere; }
.cnt-small code { font: .74rem var(--mono); color: var(--cyan); }
.cnt-label { font: 700 10px/1.2 var(--mono); letter-spacing: .08em; text-transform: uppercase; color: var(--muted); margin-right: .4rem; }
.cnt-diff { display: grid; gap: .2rem; border-top: 1px solid rgba(255, 255, 255, .06); padding-top: .4rem; }
.cnt-ok { color: #86efac; }
.cnt-taken { color: #fcd34d; }
.cnt-refusal { margin: 0; font-size: .8rem; color: #fca5a5; overflow-wrap: anywhere; }
.cnt-act { display: grid; gap: .45rem; border-top: 1px solid rgba(255, 255, 255, .06); padding-top: .5rem; }
.cnt-row { display: flex; flex-wrap: wrap; gap: .5rem; }
.cnt-btn { display: inline-flex; align-items: center; min-height: 40px; padding: 0 16px; border-radius: 8px; border: 1px solid rgba(var(--cyan-rgb), .35); background: rgba(var(--cyan-rgb), .1); color: var(--cyan); font: inherit; font-size: .84rem; text-decoration: none; cursor: pointer; }
.cnt-btn.primary { background: var(--cyan); color: #04141a; font-weight: 600; border-color: transparent; }
.cnt-btn.danger { color: #fca5a5; border-color: rgba(248, 113, 113, .45); background: rgba(248, 113, 113, .08); }
.cnt-btn:disabled { opacity: .5; cursor: not-allowed; }
.cnt-btn:focus-visible { outline: 2px solid rgba(var(--cyan-rgb), .6); outline-offset: 2px; }
</style>
