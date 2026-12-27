/**
 * V0689 89-CP: one contract, read and kept current, for the pane and for the page.
 *
 * The first read shows "Reading"; a later one never blanks what is shown. A later read that fails keeps the last contract and
 * says so with its time. It re-reads every 15 seconds while the page is on screen, and when the window comes back.
 */
import { computed, onMounted, onUnmounted, ref, watch, type Ref } from 'vue'
import { contractsV2Api } from '@/services/api/contractsV2'
import { refusalMessage } from '@/services/api/refusal'
import { useAuthStore } from '@/stores/auth'
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import type { ContractLike, Viewer } from '@/services/contracts/next'
import { nameUnnamed } from '@/services/contracts/block'

export const CONTRACT_POLL_MS = 15_000

/** Who is reading: the agent they act as, and every agent of theirs. */
export function useContractViewer() {
  const auth = useAuthStore() as any
  return computed<Viewer>(() => ({
    acting: auth?.activeAgent?.did || null,
    actingName: auth?.activeAgent?.name || null,
    mine: Object.fromEntries(((auth?.availableAgents || []) as any[]).filter(a => a?.did).map(a => [a.did, a.name || a.did])),
  }))
}

export function useContract(id: Ref<string | null>) {
  const { t } = useI18n()
  const contract = ref<ContractLike | null>(null)
  const loading = ref(false)
  /** why there is nothing to show */
  const error = ref('')
  /** a later read failed: what is shown is the last one */
  const stale = ref('')
  const readAt = ref('')
  let seq = 0

  const sentence = (e: any): string => {
    const status = e?.response?.status
    if (status === 403) return t('contracts.read.private', 'Only the two sides can read this contract.')
    if (status === 404) return t('contracts.read.missing', 'There is no contract with this number that you can read here.')
    return refusalMessage(e, t('contracts.read.failed', 'The contract could not be read; try again.'))
  }

  async function reload() {
    const cid = id.value
    if (!cid) return
    const mine = ++seq
    const first = contract.value?.id !== cid
    if (first) { contract.value = null; error.value = ''; loading.value = true }
    try {
      const out = await contractsV2Api.get(cid)
      if (mine !== seq) return
      contract.value = nameUnnamed(out as unknown as ContractLike, t('guildDesk.party.unnamed', 'an agent with no name'))
      error.value = ''
      stale.value = ''
      readAt.value = new Date().toLocaleTimeString(appLocale(), { hour: '2-digit', minute: '2-digit' })
    } catch (e: any) {
      if (mine !== seq) return
      const status = e?.response?.status
      // the right to read is gone, or the contract is: what was shown is not the reader's any more
      if (first || status === 403 || status === 404) { contract.value = null; error.value = sentence(e) } else stale.value = sentence(e)
    } finally {
      if (mine === seq) loading.value = false
    }
  }

  let timer: ReturnType<typeof setInterval> | null = null
  const again = () => { if (typeof document === 'undefined' || document.visibilityState !== 'hidden') void reload() }
  onMounted(() => {
    timer = setInterval(again, CONTRACT_POLL_MS)
    document.addEventListener('visibilitychange', again)
  })
  onUnmounted(() => {
    if (timer) clearInterval(timer)
    document.removeEventListener('visibilitychange', again)
  })
  watch(id, cid => { if (!cid) { seq++; contract.value = null; error.value = ''; loading.value = false } else void reload() }, { immediate: true })

  return { contract, loading, error, stale, readAt, reload }
}
