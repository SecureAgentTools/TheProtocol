<template>
  <StorySection :def="def">
    <div v-if="cards.length" class="sauth-cards" data-testid="story-authority-cards">
      <StoryCapCard v-for="c in cards" :key="c.id" :card="c" />
    </div>
    <StoryMath />
  </StorySection>
</template>

<script setup lang="ts">
/**
 * V0685 85-LB3: section 3, who answers for an agent: the Cockpit, Pocket and the workflows card, each only where the
 * serving frame has it (services/landing/capabilities.ts says which key gates which card), and the folded drawer with
 * the math behind them.
 */
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import StorySection from './StorySection.vue'
import StoryCapCard from './StoryCapCard.vue'
import StoryMath from './StoryMath.vue'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import { STORY_SECTIONS } from '@/services/landing/story'
import { authorityCards, pocketRouteServed, type CapabilityConfig } from '@/services/landing/capabilities'

const def = STORY_SECTIONS[2]
const { config } = useRegistryConfig()
const router = useRouter()
const pocket = pocketRouteServed(router.getRoutes().map((r) => r.path))
const cards = computed(() => authorityCards(config.value as CapabilityConfig | null, pocket))
</script>

<style scoped>
.sauth-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(16rem, 100%), 1fr)); gap: 2rem 2.4rem; margin-bottom: 2.2rem; }
</style>
