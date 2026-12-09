/**
 * V0683 83-PB: does this frame serve the compute workload extension? The registry-config's `compute_workloads` block,
 * present only while COMPUTE_WORKLOADS_MODE is shadow or on; absent, unread or failed reads as off.
 */
import { computed } from 'vue'
import { peekRegistryConfig, useRegistryConfig } from '@/composables/useRegistryConfig'
import { extensionServed } from '@/services/physical/physicalCard'
import type { ComputeWorkloadsBlock } from '@/services/compute/computeCard'

export function useComputeWorkloads(opts: { passive?: boolean } = {}) {
  const { config } = opts.passive ? peekRegistryConfig() : useRegistryConfig()
  const block = computed<ComputeWorkloadsBlock | null>(() => {
    const b = (config.value as any)?.compute_workloads
    return b && typeof b === 'object' ? (b as ComputeWorkloadsBlock) : null
  })
  return { block, served: computed(() => extensionServed(block.value)) }
}
