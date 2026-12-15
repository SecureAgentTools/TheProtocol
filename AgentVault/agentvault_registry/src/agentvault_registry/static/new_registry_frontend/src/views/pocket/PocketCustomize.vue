<!--
  POCKET · Customize the menu (V0685 85-PM, design section 6): START FROM a preset, YOUR TAB BAR (the preview changes while editing), YOUR
  TWO PLACES (order, remove), ALSO AVAILABLE (add), Reset to Basic and Save. Home, Needs you and Menu never move. The choice is saved to
  the account; when the account cannot take it, this phone keeps it and says so.
-->
<template>
  <div class="pc-wrap" data-testid="pocket-customize">
    <router-link to="/pocket/menu" class="pc-back" data-testid="pc-back"><Icon name="mdi:chevron-left" />{{ t('pocket.tabs.menu', 'Menu') }}</router-link>
    <h1 class="pc-title">{{ t('pocket.menu.customizeTitle', 'Customize menu') }}</h1>

    <p class="pc-sect">{{ t('pocket.menu.startFrom', 'Start from') }}</p>
    <div class="pc-presets" role="group" :aria-label="t('pocket.menu.startFrom', 'Start from')">
      <button v-for="id in PRESET_IDS" :key="id" type="button" class="pc-preset" :class="{ on: preset === id }" :aria-pressed="preset === id"
              :data-testid="'pc-preset-' + id" @click="pick(id)">
        {{ t(PRESETS[id].labelKey, PRESETS[id].label) }}
        <small>{{ t(PRESETS[id].forKey, PRESETS[id].for) }}</small>
      </button>
    </div>

    <p class="pc-sect">{{ t('pocket.menu.yourBar', 'Your tab bar') }}</p>
    <div class="pc-bar" data-testid="pc-bar" aria-hidden="true">
      <span v-for="m in barPreview" :key="m.id" class="pc-tab" :class="{ 'pc-fixed': !m.place }"><Icon :name="m.icon" />{{ t(m.labelKey, m.label) }}</span>
    </div>
    <p class="pc-note">{{ t('pocket.menu.fixedNote', 'Home, Needs you and Menu always stay. Two places are yours.') }}</p>

    <p class="pc-sect">{{ t('pocket.menu.yourPlaces', 'Your two places') }}</p>
    <ol class="pc-places" data-testid="pc-places">
      <li v-for="i in [0, 1]" :key="i" class="pc-place" :data-testid="'pc-place-' + (i + 1)">
        <span class="pc-num">{{ i + 1 }}</span>
        <template v-if="draft.places[i]">
          <span class="pc-name">{{ placeName(draft.places[i]!) }}</span>
          <button type="button" class="pc-btn" :disabled="i === 0 || !draft.places[0] || !draft.places[1]" :aria-label="t('pocket.menu.moveUp', 'Move up')" :data-testid="'pc-up-' + (i + 1)" @click="swap"><Icon name="mdi:arrow-up" /></button>
          <button type="button" class="pc-btn" :disabled="i === 1 || !draft.places[0] || !draft.places[1]" :aria-label="t('pocket.menu.moveDown', 'Move down')" :data-testid="'pc-down-' + (i + 1)" @click="swap"><Icon name="mdi:arrow-down" /></button>
          <button type="button" class="pc-btn" :aria-label="t('pocket.menu.remove', 'Remove')" :data-testid="'pc-remove-' + (i + 1)" @click="remove(i as 0 | 1)"><Icon name="mdi:close" /></button>
        </template>
        <span v-else class="pc-empty">{{ t('pocket.menu.emptyPlace', 'Empty') }}</span>
      </li>
    </ol>

    <p class="pc-sect">{{ full ? t('pocket.menu.alsoFull', 'Also available (both places taken)') : t('pocket.menu.also', 'Also available') }}</p>
    <div class="pc-add" data-testid="pc-add">
      <button v-for="m in addable" :key="m.id" type="button" class="pc-add-btn" :disabled="full" :data-testid="'pc-add-' + m.id" @click="add(m.id as PlaceId)">
        <Icon name="mdi:plus" />{{ placeName(m.id as PlaceId) }}
      </button>
    </div>

    <div class="pc-actions">
      <button type="button" class="pc-reset" data-testid="pc-reset" @click="doReset">{{ t('pocket.menu.reset', 'Reset to Basic') }}</button>
      <button type="button" class="pc-save" data-testid="pc-save" :disabled="busy || !changed" @click="doSave">{{ t('pocket.menu.save', 'Save') }}</button>
    </div>
    <p class="pc-status" data-testid="pc-status" role="status">{{ status || t('pocket.menu.savedNote', 'Saved to your account. If it cannot be saved there, this phone keeps it and says so.') }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import { useI18n } from '@/composables/useI18n'
import { usePocketMenu } from '@/composables/usePocketMenu'
import {
  BASIC_CHOICE, PRESETS, PRESET_IDS, addPlace, addableOf, barOf, choiceOfPreset, isFull, moduleOf, presetOf, removePlace, sameChoice, swapPlaces,
  type MenuChoice, type PlaceId, type PresetId,
} from '@/services/pocket/pocketMenu'

const { t } = useI18n()
const menu = usePocketMenu()

// the draft is edited freely; nothing is saved until Save (Reset to Basic saves at once: one tap)
const draft = ref<MenuChoice>(menu.choice.value)
watch(() => menu.choice.value, (c) => { draft.value = c })
const busy = ref(false)
const status = ref('')

const preset = computed<PresetId | null>(() => presetOf(draft.value.places))
const barPreview = computed(() => barOf(draft.value, menu.offered.value))
const addable = computed(() => addableOf(draft.value, menu.offered.value))
const full = computed(() => isFull(draft.value))
const changed = computed(() => !sameChoice(draft.value, menu.choice.value))

function placeName(id: PlaceId): string {
  const m = moduleOf(id)!
  return t(m.menuLabelKey || m.labelKey, m.menuLabel || m.label)
}
function pick(id: PresetId) { draft.value = choiceOfPreset(id); status.value = '' }
function add(id: PlaceId) { draft.value = addPlace(draft.value, id, menu.offered.value); status.value = '' }
function remove(i: 0 | 1) { draft.value = removePlace(draft.value, i); status.value = '' }
function swap() { draft.value = swapPlaces(draft.value); status.value = '' }

function said(ok: boolean): string {
  return ok ? t('pocket.menu.savedAccount', 'Saved to your account.') : t('pocket.menu.savedDevice', 'Saved on this phone only.')
}
async function doSave() {
  if (busy.value) return
  busy.value = true
  try { status.value = said(await menu.save(draft.value)) } finally { busy.value = false }
}
async function doReset() {
  if (busy.value) return
  busy.value = true
  try { draft.value = BASIC_CHOICE; status.value = said(await menu.reset()) } finally { busy.value = false }
}

onMounted(() => { void menu.load() })
</script>

<style scoped>
.pc-wrap { max-width: 560px; margin: 0 auto; padding: 1rem; box-sizing: border-box; display: flex; flex-direction: column; gap: 0.7rem; }
.pc-back { display: inline-flex; align-items: center; gap: 0.2rem; min-height: 44px; align-self: flex-start; color: var(--nc-primary, #00d4ff); font-size: 0.84rem; font-weight: 600; text-decoration: none; }
.pc-back :deep(svg) { width: 1rem; height: 1rem; }
.pc-title { font-size: 1.15rem; margin: 0; }
.pc-sect { margin: 0.5rem 0 -0.2rem 0.3rem; font-size: 0.66rem; font-weight: 800; letter-spacing: 0.08em; text-transform: uppercase; opacity: 0.6; }
.pc-presets { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0.4rem; }
.pc-preset { min-height: 44px; display: inline-flex; flex-direction: column; align-items: flex-start; justify-content: center; padding: 0.35rem 0.8rem; border-radius: 12px; cursor: pointer;
  background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.12); color: inherit; font-size: 0.82rem; font-weight: 700; text-align: left; }
.pc-preset small { font-weight: 400; font-size: 0.64rem; opacity: 0.6; }
.pc-preset.on { border-color: rgba(0,212,255,0.55); background: rgba(0,212,255,0.1); color: var(--nc-primary, #00d4ff); }
.pc-bar { display: flex; gap: 0.25rem; padding: 0.4rem; border-radius: 14px; background: rgba(9,12,17,0.92); border: 1px solid rgba(255,255,255,0.08); }
.pc-tab { flex: 1 1 0; min-width: 0; display: flex; flex-direction: column; align-items: center; gap: 0.15rem; padding: 0.4rem 0.1rem; font-size: 0.58rem; opacity: 0.85; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pc-tab :deep(svg) { width: 1.2rem; height: 1.2rem; color: var(--nc-primary, #00d4ff); }
/* named pc-fixed, never `fixed`: that word is the console's utility class for position: fixed, which threw the three tabs out of the bar */
.pc-tab.pc-fixed { opacity: 0.5; }
.pc-note { margin: 0; font-size: 0.72rem; opacity: 0.65; }
.pc-places { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 0.4rem; }
.pc-place { display: flex; align-items: center; gap: 0.5rem; min-height: 52px; padding: 0.3rem 0.6rem; border-radius: 12px; background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); }
.pc-num { width: 1.4rem; height: 1.4rem; border-radius: 50%; display: grid; place-items: center; font-size: 0.7rem; font-weight: 800; background: rgba(0,212,255,0.12); color: var(--nc-primary, #00d4ff); flex: 0 0 auto; }
.pc-name { flex: 1 1 auto; font-size: 0.9rem; font-weight: 600; }
.pc-empty { flex: 1 1 auto; font-size: 0.82rem; opacity: 0.5; }
.pc-btn { min-width: 44px; min-height: 44px; display: grid; place-items: center; background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.1); border-radius: 10px; color: inherit; cursor: pointer; }
.pc-btn:disabled { opacity: 0.3; cursor: default; }
.pc-btn :deep(svg) { width: 1rem; height: 1rem; }
.pc-add { display: flex; flex-wrap: wrap; gap: 0.4rem; }
.pc-add-btn { min-height: 44px; display: inline-flex; align-items: center; gap: 0.3rem; padding: 0 0.8rem; border-radius: 12px; background: rgba(255,255,255,0.04); border: 1px dashed rgba(255,255,255,0.22); color: inherit; font-size: 0.82rem; cursor: pointer; }
.pc-add-btn:disabled { opacity: 0.4; cursor: default; }
.pc-add-btn :deep(svg) { width: 0.9rem; height: 0.9rem; }
.pc-actions { display: flex; gap: 0.6rem; margin-top: 0.4rem; }
.pc-reset, .pc-save { flex: 1 1 0; min-height: 48px; border-radius: 12px; font-size: 0.88rem; font-weight: 700; cursor: pointer; }
.pc-reset { background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.15); color: inherit; }
.pc-save { background: var(--primary-color, #4fd8c4); border: none; color: #06211d; }
.pc-save:disabled { opacity: 0.45; cursor: default; }
.pc-status { margin: 0; font-size: 0.72rem; opacity: 0.75; min-height: 1.2em; }
</style>
