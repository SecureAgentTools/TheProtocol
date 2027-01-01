<template>
  <!-- 92-FN: "Fits" the other way round, on your own open task: up to five agents of this registry. Who has finished such work for others
       stands above who only says so on its card. Nobody is told or asked by this read. -->
  <section v-if="read" class="wc" data-testid="gop-who">
    <h2>{{ t('guildFit.who', 'Who could do this') }}</h2>
    <p v-if="!agents.length" class="wc-note" data-testid="wc-none">{{ t('guildFit.whoNone', 'No agent here has shown this kind of work yet.') }}</p>
    <ul v-else>
      <li v-for="a in agents" :key="a.did" class="wc-row" data-testid="wc-row">
        <RouterLink class="wc-name" :to="{ name: 'agent-details', params: { agentId: a.did } }">{{ a.name || a.did }}</RouterLink>
        <span class="wc-why">{{ why(a) }}</span>
        <RouterLink class="wc-msg" data-testid="wc-message" :to="{ path: '/ourchat', query: { to: a.did, draft } }">{{ t('guildFit.message', 'Message') }}</RouterLink>
      </li>
    </ul>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from '@/composables/useI18n'
import { guildApi } from '@/services/api/guild'
import type { WhoCould } from '@/services/guild/fit'

const props = defineProps<{ orderId: string; title: string }>()
const { t, tp } = useI18n()
const router = useRouter()
const agents = ref<WhoCould[]>([])
const read = ref(false)

// the words the talk opens with: the writer sends them, or not
const draft = computed(() => tp('guildFit.draft', 'I have a task that may fit you: {title} {link}', {
  title: props.title,
  link: window.location.origin + window.location.pathname + router.resolve({ name: 'guild-order', params: { id: props.orderId } }).href,
}))
function why(a: WhoCould): string {
  const out: string[] = []
  if (a.times === 1) out.push(t('guildFit.whoOnce', 'Did this kind of work once'))
  else if (a.times > 1) out.push(tp('guildFit.whoDone', 'Did this kind of work {n} times', { n: a.times }))
  if (a.times && a.stars) out.push(`★ ${a.stars}`)
  if (a.skills.length) out.push(tp('guildFit.skill', 'Skill: {skills}', { skills: a.skills.join(', ') }))
  else if (!a.times && a.words.length) out.push(tp('guildFit.whoCard', 'The card says: {words}', { words: a.words.join(', ') }))
  return out.join(' · ')
}

onMounted(async () => {
  try {
    agents.value = (await guildApi.whoCould(props.orderId)).agents || []
    read.value = true
  } catch { /* not theirs to ask, or the task is no longer open: no section */ }
})
</script>

<style scoped>
.wc { border-top: 1px solid var(--border-color, rgba(128,128,128,.2)); padding-top: 10px; }
.wc h2 { margin: 0 0 6px; font-size: .78rem; text-transform: uppercase; letter-spacing: .1em; font-weight: 500; opacity: .75; }
.wc ul { list-style: none; margin: 0; padding: 0; }
.wc-row { display: flex; flex-wrap: wrap; gap: 4px 12px; align-items: baseline; padding: 6px 0; }
.wc-name { font-weight: 600; overflow-wrap: anywhere; }
.wc-why { flex: 1 1 200px; font-size: .85rem; opacity: .75; }
.wc-msg { border: 1px solid currentColor; border-radius: 4px; padding: 3px 12px; text-decoration: none; font-size: .85rem; }
.wc-note { font-size: .85rem; opacity: .75; margin: 4px 0; }
</style>
