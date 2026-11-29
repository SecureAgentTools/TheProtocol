/**
 * V0674 74-RF1b: the regulator's licence verified to the network's genesis, for a page. It runs AFTER the page is shown (it reads another registry's documents and may be
 * slow), never throws, and never blocks: `pending` while it runs, then `chain` (verified, failed or "not checked", with the reason). A newer `verify` supersedes an older one.
 */
import { ref } from 'vue'
import { loadLicenceChain } from '@/services/regulator/licenceAnchor'
import { notChecked, type LicenceChain } from '@/services/regulator/licenceChain'
import type { LicenceDoc } from '@/services/regulator/regulator'

export function useLicenceChain() {
  const chain = ref<LicenceChain | null>(null)
  const pending = ref(false)
  let seq = 0

  function verify(licence: LicenceDoc | null): void {
    const mine = ++seq
    chain.value = null
    pending.value = true
    loadLicenceChain(licence)
      .catch((e: unknown) => notChecked(`the licence check could not be run (${String((e as any)?.message || e)})`))
      .then((c) => { if (mine === seq) chain.value = c })
      .finally(() => { if (mine === seq) pending.value = false })
  }

  return { chain, pending, verify }
}
