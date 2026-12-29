<template>
  <!-- 90-GW: an agent (or a listed organization) chosen by name, never by its DID -->
  <div class="af" :data-testid="testid">
    <p v-if="modelValue" class="af-chosen">
      <span class="af-name">{{ modelValue.name }}</span>
      <button type="button" class="gw-link" :data-testid="`${testid}-change`" @click="clear">{{ t('guildPost.finder.change', 'Change') }}</button>
    </p>
    <template v-else>
      <input :id="inputId" v-model="q" type="text" class="gw-in" autocomplete="off" :aria-label="label" :placeholder="t('guildPost.finder.placeholder', 'Search by name')"
        :data-testid="`${testid}-input`" @input="later" />
      <ul v-if="listed.length" class="af-list" :data-testid="`${testid}-list`">
        <li v-for="r in listed" :key="r.kind + r.id">
          <button type="button" class="af-pick" :data-testid="`${testid}-pick-${r.id}`" @click="pick(r)">
            <span class="af-name">{{ r.name }}</span>
            <span class="af-what">{{ r.kind === 'firm' ? t('guildPost.finder.firm', 'organization') : t('guildPost.finder.agent', 'agent') }}</span>
          </button>
        </li>
      </ul>
      <p v-else-if="state === 'none'" class="gw-mute" role="status">{{ t('guildPost.finder.none', 'Nobody by that name.') }}</p>
      <p v-else-if="state === 'failed'" class="gw-mute" role="alert">{{ t('guildPost.finder.failed', 'The search did not answer.') }}</p>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { discoveryService } from '@/services/api/discovery'
import { organizationService } from '@/services/api/organizationService'
import type { MeantFor } from '@/services/guild/postTask'

const props = withDefaults(defineProps<{ modelValue: MeantFor | null; label: string; inputId?: string; testid?: string; firms?: boolean;
  /** offered before anything is typed: the caller's own agents */
  suggested?: MeantFor[] }>(), { inputId: undefined, testid: 'agent-finder', firms: false, suggested: () => [] })
const emit = defineEmits<{ (e: 'update:modelValue', v: MeantFor | null): void }>()
const { t } = useI18n()

const q = ref('')
const found = ref<MeantFor[]>([])
const state = ref<'idle' | 'none' | 'failed'>('idle')
const listed = computed(() => (q.value.trim() ? found.value : props.suggested))
let timer: ReturnType<typeof setTimeout> | null = null
let asked = 0

function later() {
  if (timer) clearTimeout(timer)
  timer = setTimeout(() => { void search() }, 250)
}

async function search() {
  const words = q.value.trim()
  const mine = ++asked
  if (words.length < 2) { found.value = []; state.value = 'idle'; return }
  try {
    const [agents, firms] = await Promise.all([
      discoveryService.discover({ q: words, limit: 6 }),
      props.firms ? organizationService.listListedOrganizations().catch(() => ({ organizations: [] as any[] })) : Promise.resolve({ organizations: [] as any[] }),
    ])
    if (mine !== asked) return
    const lower = words.toLowerCase()
    found.value = [
      ...(firms.organizations || []).filter((o: any) => String(o.name || '').toLowerCase().includes(lower)).slice(0, 4)
        .map((o: any) => ({ kind: 'firm' as const, id: String(o.id), name: String(o.name) })),
      ...(agents.results || []).filter((a: any) => a.did && a.name).map((a: any) => ({ kind: 'agent' as const, id: String(a.did), name: String(a.name) })),
    ]
    state.value = found.value.length ? 'idle' : 'none'
  } catch {
    if (mine !== asked) return
    found.value = []; state.value = 'failed'
  }
}

function pick(r: MeantFor) { found.value = []; q.value = ''; state.value = 'idle'; emit('update:modelValue', r) }
function clear() { emit('update:modelValue', null) }
onUnmounted(() => { if (timer) clearTimeout(timer); asked++ })
</script>

<style scoped>
.af { min-width: 0; }
.af-chosen { display: flex; justify-content: space-between; gap: 12px; margin: 0; padding: 9px 12px; border: 1px solid var(--line, rgba(0, 210, 210, .16)); border-radius: 4px; }
.af-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.af-list { list-style: none; margin: 4px 0 0; padding: 0; border: 1px solid var(--line, rgba(0, 210, 210, .16)); border-radius: 4px; }
.af-pick { display: flex; justify-content: space-between; gap: 12px; width: 100%; min-height: 34px; padding: 6px 12px; border: 0; background: none; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.af-pick:hover, .af-pick:focus-visible { background: rgba(var(--nc-primary-rgb, 0, 210, 210), .08); }
.af-what { flex: none; color: var(--nc-text-muted, #8b97a8); font-size: 12px; }
.gw-in { width: 100%; box-sizing: border-box; min-height: 36px; padding: 0 12px; border: 1px solid var(--line, rgba(0, 210, 210, .16)); border-radius: 4px; background: transparent; color: inherit; font: inherit; }
.gw-link { background: none; border: 0; padding: 0; color: var(--nc-primary, #00d2d2); font: inherit; cursor: pointer; }
.gw-mute { margin: 4px 0 0; color: var(--nc-text-muted, #8b97a8); font-size: 13px; }
</style>
