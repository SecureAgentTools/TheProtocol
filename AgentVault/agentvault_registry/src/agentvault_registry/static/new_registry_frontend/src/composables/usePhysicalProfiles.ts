/**
 * V0683 83-PB: does this frame serve the physical profile extension? The registry's own answer: the public
 * registry-config's `physical_profiles` block, present only while PHYSICAL_PROFILES_MODE is shadow or on. Absent, unread
 * or failed reads as off: the console then asks no physical route, sends no physical filter and draws no physical card.
 */
import { computed } from 'vue'
import { peekRegistryConfig, useRegistryConfig } from '@/composables/useRegistryConfig'
import { extensionServed, type PhysicalProfilesBlock } from '@/services/physical/physicalCard'

export function usePhysicalProfiles(opts: { passive?: boolean } = {}) {
  const { config } = opts.passive ? peekRegistryConfig() : useRegistryConfig()
  const block = computed<PhysicalProfilesBlock | null>(() => {
    const b = (config.value as any)?.physical_profiles
    return b && typeof b === 'object' ? (b as PhysicalProfilesBlock) : null
  })
  return { block, served: computed(() => extensionServed(block.value)) }
}
