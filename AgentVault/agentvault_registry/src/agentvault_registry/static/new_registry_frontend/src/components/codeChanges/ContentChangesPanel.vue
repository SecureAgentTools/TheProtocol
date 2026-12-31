<!--
  V0667 D5 (order gwo_d238dcda72add8e05b6d657b): the fast lane beside a release line's code changes, in the Contributions area. An organization's own CONTENT (a migration kit, a
  proxy spec, a policy value, a console text, its branding) changed after the line's ballot and our checker, applied to its own space with the before and after shown, and undone in one
  step by the deciders. The registry decides every step again (services/content_changes); this panel words its record, offers the vote and the undo, and shows its refusals.
-->
<template>
  <section class="cnt" data-testid="cnt-root" :aria-busy="loading ? 'true' : 'false'">
    <div class="cnt-bar">
      <h3 class="cnt-h">{{ t('contentChanges.title', 'Content changes') }}</h3>
      <RouterLink v-if="canPropose && !paused" :to="{ name: 'content-changes-new', query: { line: lineSlug } }" class="cnt-btn primary" data-testid="cnt-propose">{{ t('contentChanges.propose', 'Propose a content change') }}</RouterLink>
    </div>
    <p class="cnt-note">{{ t('contentChanges.lede', 'The organization’s own content, changed in hours and not in a release: our checker reads it first, the line’s deciders vote, and it is applied to the organization’s space with one step to undo it. Never code, never anything global.') }}</p>
    <p v-if="loading" class="cnt-note" role="status">{{ t('contentChanges.loading', 'Reading the content changes') }}</p>
    <div v-else-if="error" class="cnt-error" role="alert" data-testid="cnt-error"><p>{{ error }}</p><button type="button" class="cnt-btn" @click="load">{{ t('contributions.retry', 'Try again') }}</button></div>
    <p v-else-if="!items.length" class="cnt-note" data-testid="cnt-none">{{ t('contentChanges.none', 'No content change has been proposed to this line yet.') }}</p>
    <ul v-else class="cnt-list" data-testid="cnt-list">
      <ContentChangeCard v-for="c in items" :key="c.id" :c="c" :me="me" :agent-did="agentDid" :line-slug="lineSlug" @changed="replace" />
    </ul>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import ContentChangeCard from './ContentChangeCard.vue'
import { useI18n } from '@/composables/useI18n'
import { refusalWords } from '@/services/api/codeChanges'
import { listContentChanges, type ContentRecord } from '@/services/api/contentChanges'

const props = defineProps<{ lineSlug: string; me: number | null; agentDid: string; canPropose: boolean; paused: boolean }>()
const { t } = useI18n()

const items = ref<ContentRecord[]>([])
const loading = ref(false)
const error = ref('')

async function load() {
  loading.value = true; error.value = ''
  try { items.value = await listContentChanges({ code_distribution: props.lineSlug }) } catch (e) { items.value = []; error.value = refusalWords(e, t('contentChanges.error', 'The content changes could not be read; try again.')) } finally { loading.value = false }
}
function replace(rec: ContentRecord) {
  const i = items.value.findIndex((x) => x.id === rec.id)
  if (i >= 0) items.value[i] = rec
}

onMounted(load)
watch(() => props.lineSlug, load)
</script>

<style scoped>
.cnt { --cyan: var(--nc-primary, #00d2d2); --cyan-rgb: var(--nc-primary-rgb, 0, 210, 210); --muted: #8b97a6; --bright: #e8eaed; --mono: 'IBM Plex Mono', monospace; display: grid; gap: .7rem; }
.cnt-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .8rem; }
.cnt-h { margin: 0; font-size: 1rem; font-weight: 500; color: var(--bright); }
.cnt-note { margin: 0; color: var(--muted); font-size: .86rem; line-height: 1.55; max-width: 52rem; }
.cnt-error { border: 1px solid rgba(248, 113, 113, .35); border-radius: 12px; padding: .8rem 1rem; display: flex; flex-wrap: wrap; align-items: center; gap: .8rem; color: #fca5a5; }
.cnt-error p { margin: 0; }
.cnt-list { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(19rem, 1fr)); gap: .8rem; align-items: start; }
.cnt-btn { display: inline-flex; align-items: center; min-height: 40px; padding: 0 16px; border-radius: 8px; border: 1px solid rgba(var(--cyan-rgb), .35); background: rgba(var(--cyan-rgb), .1); color: var(--cyan); font: inherit; font-size: .84rem; text-decoration: none; cursor: pointer; }
.cnt-btn.primary { background: var(--cyan); color: #04141a; font-weight: 600; border-color: transparent; }
.cnt-btn:disabled { opacity: .5; cursor: not-allowed; }
.cnt-btn:focus-visible { outline: 2px solid rgba(var(--cyan-rgb), .6); outline-offset: 2px; }
</style>
