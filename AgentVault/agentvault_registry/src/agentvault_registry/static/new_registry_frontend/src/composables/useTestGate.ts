/** 90-GD: the test's gate for an accept, where the page has only the order's own read: the test is read when a delivery waits under one. */
import { computed, ref, watch } from 'vue'
import { acceptanceApi } from '@/services/api/acceptance'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import { testGate } from '@/services/guild/testGate'
import type { AcceptanceRead } from '@/services/guild/acceptanceView'

export function useTestGate(order: () => any, worker: () => string, t: (k: string, f: string) => string,
  tp: (k: string, f: string, p: Record<string, any>) => string) {
  const read = ref<AcceptanceRead | null>(null)
  const { config } = useRegistryConfig()
  const wanted = () => {
    const o = order()
    return o && o.acceptance_kind && o.status === 'submitted' ? `${o.id}:${o.delivery_no ?? 1}` : ''
  }
  // read with every new read of the order (a verdict filed since then shows); what stands is kept until another delivery is looked at
  let shown = ''
  watch(() => order(), async () => {
    const key = wanted()
    if (key !== shown) { read.value = null; shown = key }
    if (!key) return
    try {
      const got = await acceptanceApi.read(String(order().id))
      if (key === wanted()) read.value = got.read
    } catch { /* a test that cannot be read: the registry's refusal says it after a press */ }
  }, { immediate: true })
  return computed(() => testGate(read.value, order(), config.value.guild_acceptance_kinds, worker(), t, tp))
}
