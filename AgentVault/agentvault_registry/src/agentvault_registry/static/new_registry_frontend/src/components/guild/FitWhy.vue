<template>
  <!-- 92-FN: under a task's title, when "Fits" is asked: why it fits, or what stands in the way (the bid's own words) with the door where one is -->
  <span v-if="fit && !takes(fit)" class="fw no" data-testid="fw-no">{{ fit.refusals.map((r) => r.words).join(' ') }}
    <RouterLink v-if="bond && agent" class="fw-door" :to="{ name: 'agent-details', params: { agentId: agent } }" data-testid="fw-bond" @click.stop>
      {{ t('guildFit.postBond', 'Post the reputation bond') }}</RouterLink></span>
  <span v-else-if="line" class="fw" :class="{ mid: fit?.meant_for || fit?.because?.[0]?.kind === 'card' }" data-testid="fw-why">{{ line }}
    <em v-if="elsewhere" class="fw-rest">{{ t('guildFit.elsewhere', 'The other registry decides about the rest.') }}</em></span>
  <span v-else-if="fit && elsewhere" class="fw mid" data-testid="fw-why"><em class="fw-rest">{{ t('guildFit.elsewhere', 'The other registry decides about the rest.') }}</em></span>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { fitLine, takes, type TaskFit } from '@/services/guild/fit'

const props = defineProps<{ fit?: TaskFit | null; agent?: string | null; elsewhere?: boolean }>()
const { t, tp } = useI18n()
const line = computed(() => (props.fit ? fitLine(props.fit, t, tp) : ''))
const bond = computed(() => !!props.fit?.refusals.some((r) => r.rule === 'bond'))
</script>

<style scoped>
.fw { display: block; font-size: 12px; margin-top: 3px; color: var(--color-primary, #00d2d2); }
.fw.mid { color: var(--text-secondary, #9aa3b5); }
.fw.no { color: var(--color-warning, #ffb020); }
.fw-door { color: var(--color-primary, #00d2d2); text-decoration: underline; margin-left: 6px; }
.fw-rest { font-style: normal; color: var(--text-secondary, #9aa3b5); margin-left: 6px; }
</style>
