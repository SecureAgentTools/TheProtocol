<template>
  <!-- 92-FN: the administrator's ruling on an order in dispute, and going on with a split whose payout stopped (moved from the old board, so it
       stands on the order's page at every width). It reads the order it is given and says when something was done. -->
  <section v-if="isAdmin && order.status === 'disputed'" class="ar" data-testid="ar-resolve">
    <h3>{{ t('guild.board.resolveTitle', 'Resolve dispute (admin)') }}</h3>
    <p data-testid="ar-shares">
      <template v-for="(part, i) in splitMarks(tp('guild.board.resolveSplit', '{worker} to worker, {poster} refund to poster.', { worker: mark('worker'), poster: mark('poster') }))" :key="i">
        <strong v-if="part.mark === 'worker'">{{ Math.round(share * 100) }}%</strong><strong v-else-if="part.mark === 'poster'">{{ Math.round((1 - share) * 100) }}%</strong><template v-else>{{ part.text }}</template>
      </template>
    </p>
    <input v-model.number="share" type="range" min="0" max="1" step="0.05" class="ar-slider" data-testid="ar-slider" :aria-label="t('guild.board.resolveTitle', 'Resolve dispute (admin)')" />
    <button type="button" class="ar-go" :disabled="busy" data-testid="ar-go" @click="rule(share)">
      {{ busy ? t('guild.board.resolving', 'Resolving…') : t('guild.board.resolveGo', 'Resolve split') }}</button>
    <p v-if="said" role="alert" data-testid="ar-said">{{ said }}</p>
  </section>
  <!-- V0687 87-SP: a split whose payout stopped stands as it was made. The registry ends it by itself; an administrator can go on with it at once -->
  <section v-else-if="isAdmin && owed !== null" class="ar" data-testid="ar-owed">
    <h3>{{ t('guild.owed.title', 'This split is not finished') }}</h3>
    <p>{{ tp('guild.owed.note', 'The order is split, {worker}% to the worker and {poster}% to the poster, but its payout is not confirmed. The registry finishes it by itself where it can. You can also go on with it now: the ledger is asked first.',
      { worker: Math.round(owed * 100), poster: Math.round((1 - owed) * 100) }) }}</p>
    <button type="button" class="ar-go" :disabled="busy" data-testid="ar-owed-go" @click="rule(owed)">{{ t('guild.owed.go', 'Go on with this split') }}</button>
    <p v-if="said" role="alert" data-testid="ar-said">{{ said }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { guildApi } from '@/services/api/guild'
import { useAuthStore } from '@/stores/auth'
import { useUIStore } from '@/stores/ui'
import { mark, splitMarks } from '@/services/i18nMarks'
import { owedShare } from '@/services/guild/orderView'
import type { OrderEvent } from '@/services/guild/disputeOf'
import { refusalMessage } from '@/services/api/refusal'

const props = defineProps<{ order: { id?: string; status?: string }; events?: OrderEvent[] | null }>()
const emit = defineEmits<{ (e: 'done'): void }>()
const { t, tp } = useI18n()
const auth = useAuthStore() as any
const ui = useUIStore()
const isAdmin = computed(() => !!auth.user?.is_admin || !!auth.isAdmin)
const owed = computed(() => owedShare(props.order, props.events))
const share = ref(0.5)
const busy = ref(false)
const said = ref('')
watch(() => props.order.id, () => { share.value = 0.5; said.value = '' })

async function rule(worker: number): Promise<void> {
  if (busy.value || !props.order.id) return
  busy.value = true; said.value = ''
  try {
    await guildApi.resolve(props.order.id, worker)
    ui.showSuccess(t('guildOrderPage.title', 'The Guild'), t('guild.board.resolved', 'Dispute resolved'))
  } catch (e) {
    said.value = refusalMessage(e, t('guildDesk.readError', 'The work could not be read; try again.'))
  } finally {
    busy.value = false
    emit('done')          // read again either way: a ruling that stopped half way shows as an unfinished split
  }
}
</script>

<style scoped>
.ar { margin-top: 14px; border-top: 1px solid var(--border-default, #2a2f3e); padding-top: 10px; }
.ar-slider { width: 100%; max-width: 420px; display: block; margin: 8px 0; }
.ar-go { background: transparent; border: 1px solid var(--color-warning, #ff9500); border-radius: 8px; color: inherit; padding: 8px 14px; min-height: 40px; cursor: pointer; }
</style>
