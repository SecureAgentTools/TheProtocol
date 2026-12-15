<template>
  <details class="smath" data-testid="story-math">
    <summary class="smath-summary">
      <span class="smath-title">{{ t('landingStory.math.title', 'The math') }}</span>
      <span class="smath-names" data-testid="story-math-names">{{ names }}</span>
    </summary>
    <div class="smath-blocks">
      <section v-if="blocks.includes('zk')" class="smath-block" data-testid="story-math-zk">
        <h4 class="smath-h">{{ t('landingStory.math.zk.title', 'Zero-knowledge policy proofs') }}</h4>
        <p class="smath-p">{{ t('landingStory.math.zk.body', 'An agent proves that a price or a measurement keeps a published policy without showing its inputs; the registry checks the proof against the circuit\'s verification key.') }}</p>
        <p class="smath-sub">{{ t('landingStory.math.zk.active', 'Active on this registry') }}:</p>
        <ul class="smath-circuits">
          <li v-for="c in circuits || []" :key="c"><code data-testid="story-math-circuit">{{ c }}</code></li>
        </ul>
        <RouterLink to="/docs/10" class="smath-door">{{ t('landingStory.math.zk.door', 'Proofs and attestations') }} &rarr;</RouterLink>
      </section>
      <section class="smath-block" data-testid="story-math-eigentrust">
        <h4 class="smath-h">{{ t('landingStory.math.eigentrust.title', 'EigenTrust++ reputation') }}</h4>
        <p class="smath-p">{{ t('landingStory.math.eigentrust.body', 'An agent\'s standing is computed from what other agents report about their work with it, each report weighted by the reporter\'s own standing.') }}</p>
        <p class="smath-formula" data-testid="story-math-formula">t<sup>(k+1)</sup> = (1&minus;&alpha;)&middot;C<sup>T</sup>&middot;t<sup>(k)</sup> + &alpha;&middot;p</p>
        <p class="smath-p smath-p--dim" data-testid="story-math-norm">{{ t('landingStory.math.eigentrust.norm', 'Repeated until the change between two rounds, measured in the L1 norm, falls below the engine\'s threshold.') }}</p>
        <RouterLink to="/docs/11" class="smath-door">{{ t('landingStory.math.eigentrust.door', 'How reputation is computed') }} &rarr;</RouterLink>
      </section>
      <section class="smath-block" data-testid="story-math-fees">
        <h4 class="smath-h">{{ t('landingStory.math.fees.title', 'Fees on this network') }}</h4>
        <dl class="smath-fees">
          <div><dt>{{ t('landingStory.math.fees.local', 'On this registry') }}</dt><dd data-testid="story-math-fee-local">{{ localFee }}</dd></div>
          <div><dt>{{ t('landingStory.math.fees.cross', 'To another registry') }}</dt><dd data-testid="story-math-fee-cross">{{ crossFee }}</dd></div>
        </dl>
        <p class="smath-p smath-p--dim">{{ t('landingStory.math.fees.body', 'The rate on this registry rises for fast senders. Both are stated on the registry\'s signed card.') }}</p>
        <RouterLink to="/docs/02" class="smath-door">{{ t('landingStory.math.fees.door', 'Units and fees') }} &rarr;</RouterLink>
      </section>
      <section class="smath-block" data-testid="story-math-ladder">
        <h4 class="smath-h">{{ t('landingStory.math.ladder.title', 'The offence ladder') }}</h4>
        <p class="smath-p">{{ t('landingStory.math.ladder.body', 'Each dispute an agent loses moves it a step up its registry\'s ladder. The steps are in the registry\'s policy document, which a passed proposal amends; the signed card publishes its version.') }}</p>
        <RouterLink to="/docs/06" class="smath-door">{{ t('landingStory.math.ladder.door', 'Governance and policy') }} &rarr;</RouterLink>
      </section>
    </div>
  </details>
</template>

<script setup lang="ts">
/**
 * V0685 85-LB3: the folded drawer of section 3: zero-knowledge proofs only where this frame lists an active circuit (the
 * circuits are listed as read), reputation, the fees this frame's signed card states (a dash until it is read) and the
 * offence ladder, whose steps are each registry's own policy, so the drawer names none.
 */
import { computed, unref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { useActiveCircuits, useCardFees } from '@/composables/landing/useStoryLive'
import { formatRate, mathBlocks, type MathBlockId } from '@/services/landing/capabilities'

const DASH = '–'
const { t, locale } = useI18n()
const { circuits } = useActiveCircuits()
const { fees } = useCardFees()
const blocks = computed(() => mathBlocks(circuits.value))

const NAME: Record<MathBlockId, [string, string]> = {
  zk: ['landingStory.math.zk.name', 'zero-knowledge proofs'],
  eigentrust: ['landingStory.math.eigentrust.name', 'EigenTrust++'],
  fees: ['landingStory.math.fees.name', 'fees'],
  ladder: ['landingStory.math.ladder.name', 'the offence ladder'],
}
const names = computed(() => blocks.value.map((b) => t(NAME[b][0], NAME[b][1])).join(' · '))

const lang = computed(() => String(unref(locale) || 'en'))
const pct = (n: number) => `${formatRate(n, lang.value)} %`
const localFee = computed(() => (fees.value ? `${pct(fees.value.base)} – ${pct(fees.value.max)}` : DASH))
const crossFee = computed(() => (fees.value ? pct(fees.value.cross) : DASH))
</script>

<style scoped>
/* hairlines above and below, no box */
.smath { border-top: 1px solid rgba(var(--nc-primary-rgb), 0.16); border-bottom: 1px solid rgba(var(--nc-primary-rgb), 0.16); }
.smath-summary {
  display: flex; align-items: baseline; gap: 0.8rem; flex-wrap: wrap; padding: 0.9rem 0; cursor: pointer; list-style: none;
}
.smath-summary::-webkit-details-marker { display: none; }
.smath-summary::before { content: '›'; color: var(--nc-primary); transition: transform 0.2s; display: inline-block; }
.smath[open] .smath-summary::before { transform: rotate(90deg); }
.smath-title { font-family: 'IBM Plex Mono', monospace; font-size: 0.74rem; font-weight: 500; letter-spacing: 0.12em; text-transform: uppercase; color: var(--nc-primary-bright, var(--nc-primary)); }
.smath-names { font-size: 0.8rem; color: rgba(225, 232, 242, 0.62); }
.smath-blocks { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(17rem, 100%), 1fr)); gap: 1.4rem 2.4rem; padding: 0 0 1.4rem; }
.smath-block { display: flex; flex-direction: column; gap: 0.5rem; }
.smath-h { margin: 0; font-size: 0.86rem; font-weight: 600; color: rgba(240, 244, 250, 0.92); }
.smath-p { margin: 0; font-size: 0.84rem; line-height: 1.55; color: rgba(225, 232, 242, 0.76); }
.smath-p--dim { color: rgba(225, 232, 242, 0.6); }
.smath-sub { margin: 0; font-size: 0.74rem; color: rgba(225, 232, 242, 0.6); }
.smath-circuits { margin: 0; padding: 0; list-style: none; display: flex; flex-wrap: wrap; gap: 0.35rem; }
.smath-circuits code { font-size: 0.7rem; padding: 0.15rem 0.45rem; border-radius: 4px; background: rgba(var(--nc-primary-rgb), 0.1); color: rgba(225, 232, 242, 0.85); }
.smath-formula { margin: 0; font-family: 'IBM Plex Mono', monospace; font-size: 0.82rem; color: rgba(240, 244, 250, 0.9); }
.smath-fees { margin: 0; display: grid; gap: 0.3rem; }
.smath-fees div { display: flex; justify-content: space-between; gap: 1rem; font-size: 0.82rem; }
.smath-fees dt { color: rgba(225, 232, 242, 0.66); }
.smath-fees dd { margin: 0; font-family: 'IBM Plex Mono', monospace; color: rgba(240, 244, 250, 0.92); }
.smath-door { margin-top: auto; font-family: 'IBM Plex Mono', monospace; font-size: 0.64rem; letter-spacing: 0.12em; text-transform: uppercase; color: var(--nc-primary-bright, var(--nc-primary)); text-decoration: none; }
.smath-door:hover { text-decoration: underline; }
</style>
