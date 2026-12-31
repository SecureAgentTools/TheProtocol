<!-- V0691 91-BD: the questions on an order and their answers, read by everybody who can see the task. Who may ask or answer gets the
     form here; words are taken back, or removed by the poster, after one question. The same block on the order's page, the phone and an
     organization's work order. -->
<template>
  <section v-if="questions.length || mayAsk" class="oq" :data-testid="`${prefix}-questions`">
    <h2 class="oq-h">{{ t('guildQ.title', 'Questions') }} <span class="oq-n">{{ questions.length }}</span></h2>
    <ul v-if="questions.length" class="oq-list">
      <li v-for="q in questions" :key="q.id" class="oq-item" :data-testid="`${prefix}-q-${q.id}`">
        <p class="oq-q">
          <span class="oq-who">{{ `${who(q)}: ` }}</span>
          <span v-if="q.question">{{ q.question }}</span>
          <em v-else class="oq-mark">{{ q.question_removed_by_poster ? t('guildQ.removed', 'Removed by the poster.') : t('guildQ.qBack', 'Question taken back.') }}</em>
        </p>
        <p v-if="q.answer" class="oq-a">{{ q.answer }}</p>
        <p v-else-if="q.answer_taken_back" class="oq-mark">{{ t('guildQ.aBack', 'Answer taken back.') }}</p>
        <p v-else-if="q.question && !mayAnswer" class="oq-mark">{{ t('guildQ.noAnswer', 'No answer yet.') }}</p>
        <form v-if="mayAnswer && q.question && !q.answer" class="oq-form" novalidate @submit.prevent="answer(q)">
          <textarea v-model="drafts[q.id]" class="oq-in" maxlength="2000" :aria-label="t('guildQ.answerLabel', 'Your answer')" :placeholder="t('guildQ.answerLabel', 'Your answer')" :data-testid="`${prefix}-answer-${q.id}`"></textarea>
          <button type="submit" class="oq-btn" :disabled="busy || !String(drafts[q.id] || '').trim()" :data-testid="`${prefix}-answer-send-${q.id}`">{{ t('guildQ.answer', 'Answer') }}</button>
        </form>
        <AskFirst v-if="confirm && confirm.id === q.id" :prefix="`${prefix}-words`" :question="confirmWords" :yes="confirmYes" :busy="busy" @yes="remove" @back="confirm = null" />
        <div v-else class="oq-acts">
          <button v-if="q.question && isMine(q)" type="button" class="oq-link" :data-testid="`${prefix}-takeback-${q.id}`" :disabled="busy" @click="confirm = { id: q.id, what: 'question', mine: true }">{{ t('guildQ.takeBack', 'Take back') }}</button>
          <button v-else-if="q.question && poster" type="button" class="oq-link" :data-testid="`${prefix}-remove-${q.id}`" :disabled="busy" @click="confirm = { id: q.id, what: 'question', mine: false }">{{ t('guildQ.remove', 'Remove') }}</button>
          <button v-if="q.answer && poster" type="button" class="oq-link" :data-testid="`${prefix}-answerback-${q.id}`" :disabled="busy" @click="confirm = { id: q.id, what: 'answer', mine: true }">{{ t('guildQ.answerBack', 'Take back the answer') }}</button>
        </div>
      </li>
    </ul>
    <p v-else class="oq-mark">{{ t('guildQ.none', 'Nothing has been asked.') }}</p>
    <form v-if="mayAsk" class="oq-form oq-ask" novalidate @submit.prevent="ask">
      <label class="oq-lab" :for="`${prefix}-ask-words`">{{ t('guildQ.askLabel', 'Ask the poster a question') }}</label>
      <textarea :id="`${prefix}-ask-words`" v-model="draft" class="oq-in" maxlength="1000" :data-testid="`${prefix}-ask-q`"></textarea>
      <p class="oq-mark">{{ t('guildQ.everybody', 'Everybody who can see this task reads your question.') }}</p>
      <button type="submit" class="oq-btn" :disabled="busy || !draft.trim()" :data-testid="`${prefix}-ask-send`">{{ t('guildQ.ask', 'Ask') }}</button>
    </form>
    <p v-if="error" class="oq-err" role="alert" :data-testid="`${prefix}-q-error`">{{ error }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import AskFirst from '@/components/guild/AskFirst.vue'
import { useI18n } from '@/composables/useI18n'
import { guildApi } from '@/services/api/guild'
import { isConflict, refusalMessage } from '@/services/api/refusal'
import { partyLabel } from '@/services/guild/orderView'
import { useUIStore } from '@/stores/ui'

const props = defineProps<{
  /** GET /guild/orders/{id}: its `order` carries `questions` */
  order: any
  names?: Record<string, string | null>
  /** the acting agent */
  did: string | null
  /** the person at the screen acts for the poster: answers, and removes a question from the task */
  poster: boolean
  prefix: string
  /** other doors than the agent's own here: an organization's (answer, remove), or those to a task on another registry (ask, remove) */
  api?: { ask?: (text: string) => Promise<any>; answer?: (qid: number, text: string) => Promise<any>; remove: (qid: number, what: 'question' | 'answer') => Promise<any> }
  before?: () => Promise<boolean>
}>()
const emit = defineEmits<{ (e: 'acted'): void; (e: 'stale'): void }>()
const { t, tp } = useI18n()

const questions = computed<any[]>(() => props.order?.questions || [])
const open = computed(() => props.order?.status === 'open')
const mayAnswer = computed(() => props.poster && open.value)
const mayAsk = computed(() => open.value && !props.poster && !!props.did && props.did !== props.order?.poster_did)
const isMine = (q: any) => !!props.did && q.asker_did === props.did
const who = (q: any) => partyLabel(q.asker_did, { ...(props.names || {}), [q.asker_did]: q.asker_name || props.names?.[q.asker_did] || null }, isMine(q), t)

const busy = ref(false)
const error = ref('')
const draft = ref('')
const drafts = reactive<Record<number, string>>({})
const confirm = ref<{ id: number; what: 'question' | 'answer'; mine: boolean } | null>(null)
const confirmWords = computed(() => (confirm.value && !confirm.value.mine
  ? t('guildQ.askRemove', 'Remove this question? Its words go for everybody, and a mark stays.')
  : t('guildQ.askTakeBack', 'Take these words back? They go for everybody, and a mark stays.')))
const confirmYes = computed(() => (confirm.value && !confirm.value.mine ? t('guildQ.yesRemove', 'Yes, remove it') : t('guildQ.yesTakeBack', 'Yes, take it back')))

async function run(act: () => Promise<any>, ok: string, done: () => void) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (props.before && !(await props.before())) { error.value = t('pocket.earn.authFailed', 'Could not authenticate as your agent.'); return }
    await act()
    done()
    ;(useUIStore() as any).showSuccess?.(t('guildOrderPage.title', 'The Guild'), ok)
    emit('acted')
  } catch (e: any) {
    error.value = refusalMessage(e, t('guildOrderPage.actFailed', 'The act failed'))
    if (isConflict(e)) emit('stale')
  } finally { busy.value = false }
}
function ask() {
  const words = draft.value.trim()
  if (words) void run(() => (props.api?.ask ? props.api.ask(words) : guildApi.askQuestion(props.order.id, words)), t('guildQ.asked', 'Your question stands on the task.'), () => { draft.value = '' })
}
function answer(q: any) {
  const words = String(drafts[q.id] || '').trim()
  if (!words) return
  void run(() => (props.api?.answer ? props.api.answer(q.id, words) : guildApi.answerQuestion(props.order.id, q.id, words)),
    t('guildQ.answered', 'Your answer stands on the task.'), () => { delete drafts[q.id] })
}
function remove() {
  const c = confirm.value
  confirm.value = null
  if (!c) return
  void run(() => (props.api ? props.api.remove(c.id, c.what) : guildApi.removeWords(props.order.id, c.id, c.what)),
    t('guildQ.gone', 'The words are gone.'), () => {})
}
</script>

<style scoped>
.oq { border-top: 1px solid var(--border-color, rgba(128, 128, 128, .2)); padding-top: 10px; margin-top: 10px; }
.oq-h { margin: 0 0 6px; font-size: .78rem; text-transform: uppercase; letter-spacing: .1em; font-weight: 500; opacity: .75; }
.oq-n { opacity: .6; }
.oq-list { list-style: none; margin: 0 0 8px; padding: 0; display: flex; flex-direction: column; gap: 10px; }
.oq-item { min-width: 0; overflow-wrap: anywhere; }
.oq-q, .oq-a { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.oq-who { opacity: .75; }
.oq-a { margin-top: 4px; padding: 6px 10px; border-left: 2px solid var(--nc-primary, #00d2d2); }
.oq-mark { margin: 4px 0 0; font-size: .85rem; opacity: .7; }
.oq-form { display: flex; flex-direction: column; gap: 4px; align-items: flex-start; margin-top: 6px; }
.oq-lab { font-size: .8rem; opacity: .75; }
.oq-in { background: transparent; color: inherit; font: inherit; border: 1px solid rgba(128, 128, 128, .4); border-radius: 4px; padding: 4px 8px; width: min(100%, 34rem); min-height: 56px; }
.oq-btn { background: transparent; color: inherit; font: inherit; border: 1px solid currentColor; border-radius: 4px; padding: 4px 12px; cursor: pointer; }
.oq-btn:disabled { opacity: .5; cursor: default; }
.oq-acts { display: flex; flex-wrap: wrap; gap: 12px; }
.oq-link { background: transparent; border: 0; padding: 2px 0; color: inherit; font: inherit; font-size: .85rem; text-decoration: underline; opacity: .8; cursor: pointer; }
.oq-err { color: #e08080; margin: 4px 0 0; }
@media (pointer: coarse) { .oq-in { font-size: 16px; } .oq-btn, .oq-link { min-height: 44px; } }
</style>
