<template>
  <div class="ls" data-testid="landing-story">
    <GlitchOverlay :intensity="glitchIntensity" :phase="glitchPhase" />
    <div class="ls-ambient" aria-hidden="true" data-testid="story-ambient">
      <div class="ls-grid"></div>
      <div class="ls-glow ls-glow-1"></div>
      <div class="ls-glow ls-glow-2"></div>
      <div class="ls-glow ls-glow-3"></div>
      <div class="ls-shimmer"></div>
      <div class="ls-scan"></div>
      <div class="ls-vignette"></div>
    </div>

    <StoryHeader />

    <main class="ls-main">
      <StoryHero />
      <StoryLiveProof />
      <StoryAuthority />
      <StoryConnect />
      <StoryBlueprints />
      <StoryCheck />
      <StoryArchitecture />
      <StoryRunYourOwn />
    </main>

    <StoryFooter />
  </div>
</template>

<script setup lang="ts">
/**
 * V0685 85-LB1: the story landing page, beside the classic one (views/LandingPage.vue stays as it is). The root route
 * shows it where the frame's registry-config says landing_page: story (router/landingView.ts); every other frame keeps
 * the classic page. Seven sections tell one story: what it is, it runs, who answers for an agent, how you connect, what
 * people build, how you check us, run your own. This part brings the header, the hero with the globe and its legend,
 * the live strips and the shells of the other sections; each section fills from the frame's own sources.
 * V0685 85-LB3: sections 3 to 6, each card only where the frame has its capability (services/landing/capabilities.ts).
 * V0685 85-LC7: section 7, the architecture for organizations (run your own is section 8), and the background in the image
 * registry page's family.
 */
import { onMounted } from 'vue'
import { useRouter } from 'vue-router'
import GlitchOverlay from '@/components/GlitchOverlay.vue'
import StoryHeader from '@/components/landing/story/StoryHeader.vue'
import StoryHero from '@/components/landing/story/StoryHero.vue'
import StoryLiveProof from '@/components/landing/story/StoryLiveProof.vue'
import StoryAuthority from '@/components/landing/story/StoryAuthority.vue'
import StoryConnect from '@/components/landing/story/StoryConnect.vue'
import StoryBlueprints from '@/components/landing/story/StoryBlueprints.vue'
import StoryCheck from '@/components/landing/story/StoryCheck.vue'
import StoryArchitecture from '@/components/landing/story/StoryArchitecture.vue'
import StoryRunYourOwn from '@/components/landing/story/StoryRunYourOwn.vue'
import StoryFooter from '@/components/landing/story/StoryFooter.vue'
import { useThemeFlash } from '@/composables/useThemeFlash'
import { useAuthStore } from '@/stores/auth'

const router = useRouter()
const authStore = useAuthStore()

// a signed-in visitor goes to their desk, as on the classic page
if (authStore.isAuthenticated) router.push('/mission-control')

const { intensity: glitchIntensity, phase: glitchPhase, start: startGlitch } = useThemeFlash({ oncePerTab: true })

onMounted(() => { startGlitch() })
</script>

<style scoped>
/* the @import FIRST: CSS drops an @import that follows any rule (the classic page lost its fonts that way). The story names
   IBM Plex Sans and Mono in every section; index.html loads only Inter and Plex Serif, so without this a visitor who opens
   the story first sees their system's fallback. Vite inlines this public file at build time (LandingPage.vue does the same). */
@import url('/fonts/fonts-extra.css');
.ls { min-height: 100vh; background: #060810; color: #b0bec5; font-family: 'IBM Plex Sans', system-ui, sans-serif; overflow-x: hidden; position: relative; }
/* the page's one content edge: the header's brand, the hero's text, every section and the footer start on it. 1180 px,
   and from a 1600 px screen three quarters of its width (up to 1600 px), so a wide screen keeps no band of empty margin */
.ls { --story-edge: 1180px; }
@media (min-width: 1600px) { .ls { --story-edge: min(75vw, 1600px); } }
.ls-main { position: relative; z-index: 1; }
/* small text in the accent (kickers, titles, doors, figures) takes the theme's bright step, which reads at least 4.5:1 on
   the page in both themes (the red accent itself reads about 4.1:1); large text, fills and hairlines keep the accent */

/* the ambient layer, in the image registry page's family and in the frame's accent: an engineering grid that fades to a
   vignette, three slow glows, a fine shimmer and the travelling beam. Gradients only, no blur and no filter: the layer is
   fixed, and what moves moves by transform and opacity alone, so a scroll repaints none of it. Each glow is the image page's
   blurred disc drawn as one soft gradient, its strength the layer's opacity. The strengths are the layer's own properties:
   the red theme takes about the image page's, the cyan theme less (cyan is the brighter accent), so that even where the
   strongest glow's middle meets the beam the faintest small text keeps 4.5:1. Under reduced motion nothing moves. */
.ls-ambient {
  position: fixed; inset: 0; pointer-events: none; z-index: 0; overflow: hidden;
  --ls-g1: 0.11; --ls-g2: 0.08; --ls-g3: 0.05; --ls-beam: 0.09; --ls-beam-side: 0.05;
}
/* the whole selector global: a scoped `:global(a) b` compiles to `a` alone, and the strengths would land on the body, where the
   layer's own values win over them */
:global(body.theme-sovereign .ls-ambient) { --ls-g1: 0.16; --ls-g2: 0.13; --ls-g3: 0.07; --ls-beam: 0.12; --ls-beam-side: 0.065; }
.ls-grid {
  position: absolute; inset: 0;
  background-image: linear-gradient(rgba(var(--nc-primary-rgb), 0.05) 1px, transparent 1px), linear-gradient(90deg, rgba(var(--nc-primary-rgb), 0.05) 1px, transparent 1px);
  background-size: 60px 60px;
  -webkit-mask-image: radial-gradient(ellipse 80% 70% at 50% 45%, #000 0%, rgba(0, 0, 0, 0.4) 60%, transparent 100%);
  mask-image: radial-gradient(ellipse 80% 70% at 50% 45%, #000 0%, rgba(0, 0, 0, 0.4) 60%, transparent 100%);
}
.ls-glow {
  position: absolute; border-radius: 50%; will-change: transform;
  background: radial-gradient(circle closest-side, rgb(var(--nc-primary-rgb)) 0%, rgba(var(--nc-primary-rgb), 0.62) 24%, rgba(var(--nc-primary-rgb), 0.3) 46%, rgba(var(--nc-primary-rgb), 0.1) 68%, rgba(var(--nc-primary-rgb), 0.02) 86%, transparent 100%);
}
.ls-glow-1 { width: 70vmax; height: 70vmax; top: -25vmax; left: -12vmax; opacity: var(--ls-g1); animation: lsDriftA 24s ease-in-out infinite; }
.ls-glow-2 { width: 70vmax; height: 70vmax; bottom: -30vmax; right: -18vmax; opacity: var(--ls-g2); animation: lsDriftB 30s ease-in-out infinite; }
.ls-glow-3 { width: 40vmax; height: 40vmax; top: 35%; left: 35%; opacity: var(--ls-g3); animation: lsDriftC 36s ease-in-out infinite; }
@keyframes lsDriftA { 0%, 100% { transform: translate3d(0, 0, 0); } 50% { transform: translate3d(4vw, 3vh, 0); } }
@keyframes lsDriftB { 0%, 100% { transform: translate3d(0, 0, 0); } 50% { transform: translate3d(-3vw, -4vh, 0); } }
@keyframes lsDriftC { 0%, 100% { transform: translate3d(0, 0, 0) scale(1); } 50% { transform: translate3d(-2vw, 1vh, 0) scale(1.08); } }
.ls-shimmer { position: absolute; inset: 0; background: repeating-linear-gradient(180deg, transparent 0, rgba(var(--nc-primary-rgb), 0.016) 1px, transparent 3px); opacity: 0.5; }
.ls-scan {
  position: absolute; top: 0; left: 0; width: 100%; height: 220px;
  background: linear-gradient(180deg, transparent 0%, rgba(var(--nc-primary-rgb), var(--ls-beam-side)) 30%, rgba(var(--nc-primary-rgb), var(--ls-beam)) 50%, rgba(var(--nc-primary-rgb), var(--ls-beam-side)) 70%, transparent 100%);
  animation: lsScan 14s linear infinite; will-change: transform;
}
@keyframes lsScan { 0% { transform: translateY(-220px); opacity: 0; } 8% { opacity: 1; } 92% { opacity: 1; } 100% { transform: translateY(calc(100vh + 220px)); opacity: 0; } }
.ls-vignette { position: absolute; inset: 0; background: radial-gradient(ellipse 90% 70% at 50% 40%, transparent 0%, rgba(6, 8, 16, 0.4) 70%, #060810 100%); }

@media (prefers-reduced-motion: reduce) {
  .ls-glow, .ls-scan { animation: none; }
  .ls-scan { display: none; }
}
</style>
