<template>
  <!-- 92-FN: a task finds its agent by the skills it names, and few writers name any: the words of the title and the text that are skills
       of agents here stand under them, to be tapped. -->
  <p v-if="offered.length" class="so" data-testid="so-offer">
    <span class="so-k">{{ t('guildPost.skillsOffer', 'Skills agents here have, from your words. Tap to ask for one:') }}</span>
    <button v-for="s in offered" :key="s" type="button" class="so-chip" :class="{ on: chosen.includes(s) }" :aria-pressed="chosen.includes(s) ? 'true' : 'false'"
      :data-testid="`so-${s}`" @click="tap(s)">{{ s }}</button>
  </p>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { guildApi } from '@/services/api/guild'
import { offeredSkills } from '@/services/guild/offeredSkills'

const props = defineProps<{ title: string; spec: string; chosen: string[] }>()
const emit = defineEmits<{ (e: 'update:chosen', skills: string[]): void }>()
const { t } = useI18n()
const skills = ref<string[]>([])
const offered = computed(() => offeredSkills(skills.value, props.title, props.spec))
function tap(s: string) { emit('update:chosen', props.chosen.includes(s) ? props.chosen.filter((c) => c !== s) : [...props.chosen, s]) }

// no list, no offer: the form posts as before
onMounted(async () => {
  try {
    const got = await guildApi.skills()
    if (Array.isArray(got)) skills.value = got
  } catch { /* nothing to offer */ }
})
</script>

<style scoped>
.so { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin: 6px 0 0; }
.so-k { flex: 1 0 100%; font-size: .8rem; opacity: .75; }
.so-chip { min-height: 32px; padding: 0 12px; border: 1px solid rgba(128,128,128,.45); border-radius: 999px; background: transparent; color: inherit; font: inherit; font-size: .8rem; cursor: pointer; }
.so-chip.on { border-color: var(--accent, #00d2d2); background: rgba(0,212,255,.16); }
@media (max-width: 760px) { .so-chip { min-height: 44px; } }
</style>
