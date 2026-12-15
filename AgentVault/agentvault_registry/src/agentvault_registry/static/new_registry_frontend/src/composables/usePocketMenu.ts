// V0685 85-PM: the person's tab bar choice, one state for the shell, the Menu and the editor.
//
// The bar shows at once and offline: the device's own copy is read first, the account's value when it answers (the account wins,
// the way the watchlist does). A choice is saved to the account; when the account cannot take it the phone keeps it and says "saved on
// this phone only". A saved choice the app cannot use falls back to Basic, place by place, and the app says so once.
import { computed, ref, watch } from 'vue'
import { getPref, putPref, readCachedPref } from '@/services/api/pocketPrefs'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import {
  BASIC_CHOICE, MENU_PREF_KEY, barOf, goToOf, readChoice, sameChoice, toSaved, isBasic,
  type MenuChoice, type Offered, type ReadVerdict,
} from '@/services/pocket/pocketMenu'

const SAID_KEY = 'pk_menu_repair_said'
/** set when a save did not reach the account, cleared when one does: only then does the phone's copy outrank an account that holds nothing
 *  (a copy left by someone else who used this phone is not a choice of the person signed in now) */
const DEVICE_ONLY_KEY = 'pk_menu_device_only'

/** the choice every caller reads; Basic until a saved one answers */
const choice = ref<MenuChoice>(BASIC_CHOICE)
/** 'saved' = the account has it, 'device' = only this phone does, '' = nothing was saved yet */
const savedOn = ref<'' | 'saved' | 'device'>('')
/** set once per unusable saved value: the app says so, then clears it */
const repairNote = ref<'' | 'format' | 'place'>('')
let started = false
let desk = false

function said(raw: unknown): boolean {
  try { return localStorage.getItem(SAID_KEY) === JSON.stringify(raw ?? null) } catch { return false }
}
function markSaid(raw: unknown): void {
  try { localStorage.setItem(SAID_KEY, JSON.stringify(raw ?? null)) } catch { /* private mode: it may say it twice */ }
}

function deviceOnly(): boolean {
  try { return localStorage.getItem(DEVICE_ONLY_KEY) === '1' } catch { return false }
}
function markDeviceOnly(on: boolean): void {
  try { if (on) localStorage.setItem(DEVICE_ONLY_KEY, '1'); else localStorage.removeItem(DEVICE_ONLY_KEY) } catch { /* private mode: the account copy is the durable one */ }
}

function take(raw: unknown, offered: Offered): void {
  const v: ReadVerdict = readChoice(raw, offered)
  if (v.kind === 'basic') { choice.value = BASIC_CHOICE; return }
  choice.value = v.choice
  if (v.kind === 'repaired' && !said(raw)) { repairNote.value = v.what; markSaid(raw) }
}

export function _resetPocketMenu(): void { choice.value = BASIC_CHOICE; savedOn.value = ''; repairNote.value = ''; started = false; desk = false }

export function usePocketMenu() {
  const { cockpitDeskEnabled } = useRegistryConfig()
  const offered = computed<Offered>(() => ({ desk: !!cockpitDeskEnabled.value }))

  /** One start for every caller: the device's copy now, the account's value when it answers. `force` asks the account again. */
  async function load(force = false): Promise<void> {
    if (!started) {
      started = true
      take(readCachedPref<unknown>(MENU_PREF_KEY), offered.value)
      desk = offered.value.desk
    } else if (!force) return
    const r = await getPref<unknown>(MENU_PREF_KEY)
    if (r.fromCache) return
    // an account with nothing saved, and a phone that holds a choice the account could not take when it was made: the phone's copy
    // stands (it is not Basic reset by an absence). A copy nobody marked so is not this account's choice.
    if (r.value === null && deviceOnly() && readCachedPref<unknown>(MENU_PREF_KEY) !== null) { savedOn.value = 'device'; return }
    take(r.value, offered.value)
    savedOn.value = r.value === null ? '' : 'saved'
  }

  // the registry's desk answer can arrive after the first read: read the saved choice again against what is now offered
  watch(() => offered.value.desk, (now) => {
    if (!started || now === desk) return
    desk = now
    take(readCachedPref<unknown>(MENU_PREF_KEY), offered.value)
  })

  /** Save a choice: the screen follows at once; false = the account did not take it (this phone keeps it). */
  async function save(next: MenuChoice): Promise<boolean> {
    choice.value = next
    const ok = await putPref(MENU_PREF_KEY, toSaved(next))
    markDeviceOnly(!ok)
    savedOn.value = ok ? 'saved' : 'device'
    return ok
  }

  async function reset(): Promise<boolean> { return save(BASIC_CHOICE) }

  return {
    choice, savedOn, repairNote,
    offered,
    bar: computed(() => barOf(choice.value, offered.value)),
    goTo: computed(() => goToOf(choice.value, offered.value)),
    isBasic: computed(() => isBasic(choice.value)),
    same: (a: MenuChoice, b: MenuChoice) => sameChoice(a, b),
    load, save, reset,
    clearRepairNote: () => { repairNote.value = '' },
  }
}
