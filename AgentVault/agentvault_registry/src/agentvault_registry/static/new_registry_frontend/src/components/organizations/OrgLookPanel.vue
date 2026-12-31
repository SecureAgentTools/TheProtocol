<!--
  V0691 91-OL2 (sessionlogs2026/orders_v0691/DESIGN_91OL.md, "A look for every organization", and DRAWING_91OL2.pdf): the part "Look" of the organization's page, for its members. What the
  page shows now, place by place and since when; the open changes with their votes; the past ones. "Propose a change" opens the proposal form for this organization, without a release
  line: its owners and admins decide, on every registry. A plain member reads every change and proposes. On a phone the open votes come first, then what is shown now, then the past.
-->
<template>
  <section class="olp" :class="{ 'olp--votes': open.length }" data-testid="olp-root" :aria-busy="loading ? 'true' : 'false'">
    <div v-if="open.length" class="olp-box olp-open" data-testid="olp-open">
      <h3 class="olp-h">{{ t('contentChanges.look.open', 'Open') }}</h3>
      <ul class="olp-list">
        <ContentChangeCard v-for="c in open" :key="c.id" :c="c" :me="me" :agent-did="agentDid" @changed="changed" />
      </ul>
    </div>

    <div class="olp-box olp-shown" data-testid="olp-shown">
      <div class="olp-bar">
        <h3 class="olp-h">{{ t('contentChanges.look.shownNow', 'Shown now') }}</h3>
        <RouterLink v-if="canPropose" :to="{ name: 'content-changes-new', query: { org: orgId } }" class="olp-btn" data-testid="olp-propose">{{ t('contentChanges.look.propose', 'Propose a change') }}</RouterLink>
      </div>
      <dl class="olp-places">
        <template v-for="p in LOOK_PLACES" :key="p">
          <dt class="olp-label">{{ lookPlaceWord(p, tr) }}</dt>
          <dd class="olp-value" :data-testid="`olp-place-${p}`">
            <OrgLookMark v-if="p === 'mark' && (logo || look.accentColor)" :logo="logo" :color="look.accentColor" />
            <span v-else-if="valueOf(p)" class="olp-text">{{ valueOf(p) }}</span>
            <em v-else class="olp-none">{{ t('contentChanges.look.nothingYet', 'nothing yet') }}</em>
            <span v-if="sinceOf(p)" class="olp-since" :data-testid="`olp-since-${p}`">{{ sinceOf(p) }}</span>
          </dd>
        </template>
      </dl>
    </div>

    <div class="olp-box olp-past" data-testid="olp-past">
      <h3 class="olp-h">{{ t('contentChanges.look.past', 'Past') }}</h3>
      <p v-if="loading" class="olp-note" role="status">{{ t('contentChanges.loading', 'Reading the content changes') }}</p>
      <div v-else-if="error" class="olp-error" role="alert" data-testid="olp-error"><p>{{ error }}</p><button type="button" class="olp-btn" @click="load">{{ t('contributions.retry', 'Try again') }}</button></div>
      <p v-else-if="!past.length" class="olp-note" data-testid="olp-none">{{ t('contentChanges.look.none', 'No change of the look yet.') }}</p>
      <ul v-else class="olp-list">
        <ContentChangeCard v-for="c in past" :key="c.id" :c="c" :me="me" :agent-did="agentDid" @changed="changed" />
      </ul>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import ContentChangeCard from '@/components/codeChanges/ContentChangeCard.vue'
import OrgLookMark from './OrgLookMark.vue'
import { useI18n } from '@/composables/useI18n'
import { refusalWords } from '@/services/api/codeChanges'
import { listContentChanges, type ContentRecord } from '@/services/api/contentChanges'
import { useTr } from '@/services/codeChanges/tr'
import { LOOK_PLACES, isLookKind, isOpenChange, lookPlaceWord, shownBy, shownLine, type LookPlace } from '@/services/contentChanges/words'
import type { OrgLook } from '@/services/orgLook'
import { formatDate } from '@/i18n'

const props = withDefaults(defineProps<{ orgId: string; look: OrgLook; logo?: string | null; role: string | null; me: number | null; agentDid: string; active?: boolean }>(),
  { logo: null, active: true })
const emit = defineEmits<{ changed: [rec: ContentRecord] }>()
const { t } = useI18n()
const tr = useTr()

const items = ref<ContentRecord[]>([])
const loading = ref(false)
const error = ref('')
let read = ''

// a member proposes (not a guest); the registry decides again
const canPropose = computed(() => ['owner', 'admin', 'member'].includes(props.role || ''))
const looks = computed(() => items.value.filter((c) => isLookKind(c.kind)))
const open = computed(() => looks.value.filter(isOpenChange))
const past = computed(() => looks.value.filter((c) => !isOpenChange(c)))

function valueOf(p: LookPlace): string | null {
  switch (p) {
    case 'tagline': return props.look.tagline
    case 'welcome': return props.look.welcome
    case 'about': return props.look.about
    case 'work_with_us': return props.look.workWithUs
    default: return null
  }
}
function sinceOf(p: LookPlace): string {
  const shows = p === 'mark' ? !!(props.logo || props.look.accentColor) : !!valueOf(p)
  const c = shows ? shownBy(looks.value, p) : null
  return c ? shownLine(c, tr, formatDate) : ''
}

async function load() {
  if (!props.orgId) return
  read = props.orgId
  loading.value = true; error.value = ''
  try { items.value = await listContentChanges({ organization_id: props.orgId }) } catch (e) { items.value = []; error.value = refusalWords(e, t('contentChanges.error', 'The content changes could not be read; try again.')) } finally { loading.value = false }
}
function replace(rec: ContentRecord) {
  const i = items.value.findIndex((x) => x.id === rec.id)
  if (i >= 0) items.value[i] = rec
}
// a vote, an undo or a withdrawal: the page reads the organization again, so "Shown now" and its head show what stands
function changed(rec: ContentRecord) {
  replace(rec)
  emit('changed', rec)
}

// read when the part is first opened, and again for another organization
onMounted(() => { if (props.active) load() })
watch(() => [props.active, props.orgId] as const, ([on, id]) => { if (on && id !== read) load() })
</script>

<style scoped>
.olp { --cyan: var(--nc-primary, #00d2d2); --cyan-rgb: var(--nc-primary-rgb, 0, 210, 210); --muted: #8b97a6; --bright: #e8eaed; --mono: 'IBM Plex Mono', monospace;
  display: grid; gap: 1rem; grid-template-columns: minmax(0, 1fr); grid-template-areas: 'open' 'shown' 'past'; align-items: start; }
.olp-open { grid-area: open; }
.olp-shown { grid-area: shown; }
.olp-past { grid-area: past; }
@media (min-width: 900px) {
  .olp { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); grid-template-areas: 'shown past'; }
  .olp.olp--votes { grid-template-areas: 'shown open' 'shown past'; }
}
.olp-box { display: grid; gap: .7rem; align-content: start; padding: 1rem 1.1rem; border: 1px solid rgba(var(--cyan-rgb), .14); border-radius: 12px; background: rgba(var(--cyan-rgb), .025); min-width: 0; }
.olp-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .6rem; }
.olp-h { margin: 0; font: 700 11px/1.2 var(--mono); letter-spacing: .1em; text-transform: uppercase; color: var(--bright); }
.olp-places { margin: 0; display: grid; grid-template-columns: minmax(7rem, auto) minmax(0, 1fr); gap: .7rem 1rem; }
.olp-label { margin: 0; font: 700 10px/1.6 var(--mono); letter-spacing: .08em; text-transform: uppercase; color: var(--muted); }
.olp-value { margin: 0; display: grid; gap: .25rem; justify-items: start; min-width: 0; }
.olp-text { color: var(--bright); font-size: .88rem; line-height: 1.5; white-space: pre-line; overflow-wrap: anywhere; }
.olp-none { color: var(--muted); font-size: .86rem; }
.olp-since { color: #aab4c0; font-size: .74rem; line-height: 1.45; }
.olp-list { list-style: none; margin: 0; padding: 0; display: grid; gap: .7rem; }
.olp-note { margin: 0; color: var(--muted); font-size: .86rem; }
.olp-error { border: 1px solid rgba(248, 113, 113, .35); border-radius: 12px; padding: .7rem .9rem; display: flex; flex-wrap: wrap; align-items: center; gap: .7rem; color: #fca5a5; }
.olp-error p { margin: 0; }
.olp-btn { display: inline-flex; align-items: center; min-height: 40px; padding: 0 16px; border-radius: 8px; border: 1px solid rgba(var(--cyan-rgb), .35); background: rgba(var(--cyan-rgb), .1); color: var(--cyan); font: inherit; font-size: .84rem; text-decoration: none; cursor: pointer; }
.olp-btn:focus-visible { outline: 2px solid rgba(var(--cyan-rgb), .6); outline-offset: 2px; }
@media (max-width: 480px) { .olp-places { grid-template-columns: minmax(0, 1fr); gap: .25rem; } .olp-label { margin-top: .5rem; } }
</style>
