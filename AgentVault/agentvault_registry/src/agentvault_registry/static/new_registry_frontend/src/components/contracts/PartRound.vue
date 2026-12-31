<!-- V0691 91-CH: the round of changes on one delivered part, where the client answers it beside release and reject (the desk's pane). -->
<template>
  <div class="pr" data-testid="part-round">
    <p v-if="line" class="pr-line" :data-testid="`${prefix}-round-line`">
      <template v-for="(s, i) in segments(tp, line)" :key="i"><strong v-if="s.strong">{{ s.text }}</strong><template v-else>{{ s.text }}</template></template>
    </p>
    <RoundForm v-if="form" :prefix="prefix" :which="form" :worker="name" :round="dates" :busy="busy"
               :rule="t('contracts.ask.changesRule', partRule)" @ask="ask" @more-time="moreTime" @back="form = null" />
    <template v-else>
      <button v-if="asked" type="button" class="pr-btn" :disabled="busy" :data-testid="`${prefix}-more-time`" @click="form = 'time'">
        {{ t('contracts.act.moreTime', 'Give more time') }}</button>
      <template v-else-if="part.may_ask">
        <button type="button" class="pr-btn" :disabled="busy" :data-testid="`${prefix}-ask`" @click="form = 'ask'">{{ t('contracts.act.ask', 'Ask for changes') }}</button>
        <p class="pr-hint">{{ say(tp, leftPhrase(part.may_ask)) }}</p>
      </template>
      <p v-if="asked" class="pr-hint">{{ t('contracts.next.noReject', 'Rejecting waits for their answer or for the date.') }}</p>
    </template>
    <RoundList v-if="part.changes?.length" :rows="part.changes" />
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import RoundForm from '@/components/guild/RoundForm.vue'
import RoundList from '@/components/guild/RoundList.vue'
import { useI18n } from '@/composables/useI18n'
import type { MilestoneV2 } from '@/services/api/contractsV2'
import { contractFormats } from '@/services/contracts/formats'
import { leftPhrase, payerRoundPhrase } from '@/services/contracts/next'
import { say, segments } from '@/services/contracts/say'

const partRule = "At least 24 hours from now, at most 30 days after the part's date. This becomes the part's date; later parts move by the same days."

const props = defineProps<{ prefix: string; part: MilestoneV2; name: string; currency?: string; deadline?: string | null; busy?: boolean }>()
const emit = defineEmits<{ (e: 'ask', words: string, until: string): void; (e: 'more-time', until: string): void }>()
const { t, tp } = useI18n()

const form = ref<'ask' | 'time' | null>(null)
const asked = computed(() => props.part.again_by === 'payer' && !!props.part.again_until && Date.parse(props.part.again_until) > Date.now())
const line = computed(() => payerRoundPhrase(props.part, props.name, contractFormats.sum(props.part.amount, props.currency || ''), contractFormats))
const dates = computed(() => ({ date: props.part.due_at || props.deadline || null, until: props.part.again_until ?? null }))
function ask(words: string, until: string) { emit('ask', words, until) }
function moreTime(until: string) { emit('more-time', until) }
// the read after an act brings the new state: the form closes on it, and stays where an act was refused
watch(() => [props.part.again_until, props.part.delivery, props.part.changes?.length], () => { form.value = null })
</script>

<style scoped>
.pr { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; margin-top: 6px; }
.pr-line { margin: 0; line-height: 1.5; overflow-wrap: anywhere; }
.pr-hint { margin: 0; color: var(--nc-text-muted, #8b97a8); font-size: 13px; }
.pr-btn { min-height: 32px; padding: 4px 14px; border: 1px solid var(--line, rgba(0, 210, 210, .25)); border-radius: 4px; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.pr-btn:disabled { opacity: .5; cursor: default; }
</style>
