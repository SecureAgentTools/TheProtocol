<!--
  91-CA: what an act will do, as its card, the pinned request, a plan's step and the phone's confirmation show it: the lines, then Where,
  Version, Way back and Starts, and below them what the registry holds the use to. A change shows both sets whole, with what differs marked.
-->
<template>
  <div class="actf" :class="{ 'actf--dim': dim }" data-testid="act-facts">
    <p v-if="head" class="actf-head">{{ head }}</p>
    <ul class="actf-does">
      <li v-for="(line, i) in facts.does" :key="i">
        <component :is="marks?.lines.has(i) ? 'mark' : 'span'" :class="{ 'actf-mark': marks?.lines.has(i) }">{{ line }}</component>
      </li>
    </ul>
    <dl class="actf-rows">
      <template v-for="r in rows" :key="r.part">
        <dt>{{ label(r.part) }}</dt>
        <dd :data-testid="`act-${r.part.replace('_', '-')}`">
          <component :is="marks?.parts.has(r.part) ? 'mark' : 'span'" :class="{ 'actf-mark': marks?.parts.has(r.part) }">{{ r.value }}</component>
        </dd>
      </template>
    </dl>
    <p v-if="only" class="actf-only" data-testid="act-only">{{ only }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { factRows, type ActFacts, type ActPart, type ActRowPart } from '@/services/chat/actFacts'

const props = defineProps<{
  facts: ActFacts
  /** the title above the lines; none inside a plan's step */
  head?: string
  /** the sentence below: what a use is held to */
  only?: string
  /** what differs from the other set of a change */
  marks?: { parts: Set<ActPart>; lines: Set<number> } | null
  /** the set approved before, beside the one asked now */
  dim?: boolean
}>()
const { t } = useI18n()

// in a change, a part only the other set has is named on this side too, so the difference is seen on both
const rows = computed(() => factRows(props.facts, props.marks, t('ourstate.act.notStated', 'not stated')))

const label = (part: ActRowPart) => ({
  where: t('ourstate.act.where', 'Where'), version: t('ourstate.act.version', 'Version'),
  way_back: t('ourstate.act.wayBack', 'Way back'), starts: t('ourstate.act.starts', 'Starts'),
})[part]
</script>

<style scoped>
.actf { border-left: 3px solid var(--nc-primary, #00d2d2); background: rgba(0, 210, 210, 0.06); border-radius: 0 8px 8px 0;
  padding: 8px 10px; display: flex; flex-direction: column; gap: 6px; font-size: 0.9rem; text-transform: none; letter-spacing: 0; }
.actf--dim { border-left-color: #8b96a5; background: transparent; }
.actf-head { margin: 0; font-size: 0.75rem; letter-spacing: 0.07em; text-transform: uppercase; font-weight: 600;
  color: var(--nc-primary, #00d2d2); }
.actf-does { margin: 0; padding-left: 18px; list-style: disc; }
.actf-does li { overflow-wrap: anywhere; }
.actf-rows { display: grid; grid-template-columns: max-content 1fr; gap: 3px 10px; margin: 0; }
.actf-rows dt { color: #8b96a5; font-size: 0.85em; }
.actf-rows dd { margin: 0; overflow-wrap: anywhere; }
.actf-only { margin: 0; font-size: 0.75rem; color: #8b96a5; }
.actf-mark { background: rgba(255, 149, 0, 0.22); color: inherit; border-radius: 3px; padding: 0 3px; }
</style>
