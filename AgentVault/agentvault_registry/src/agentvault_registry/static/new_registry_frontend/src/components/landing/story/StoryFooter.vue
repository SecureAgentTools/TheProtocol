<template>
  <footer class="sfoot" data-testid="story-footer">
    <div class="sfoot-inner">
      <div class="sfoot-top">
        <div class="sfoot-brand">
          <span class="sfoot-name">THE PROTOCOL</span>
          <span class="sfoot-tagline">{{ t('landingPage.footer.tagline') }}</span>
        </div>
        <nav class="sfoot-links" :aria-label="t('landingStory.footer.label', 'Footer')">
          <template v-for="l in FOOTER_LINKS" :key="l.id">
            <a
              v-if="'href' in l"
              :href="safeExternalUrl(l.href)"
              target="_blank"
              rel="noopener"
              :data-testid="`story-footer-${l.id}`"
            >{{ t(l.key, l.fallback) }}</a>
            <RouterLink v-else :to="l.to" :data-testid="`story-footer-${l.id}`">{{ t(l.key, l.fallback) }}</RouterLink>
          </template>
        </nav>
      </div>
      <!-- V0685 85-LC8: the software the stack runs on, names only, from the list the classic page's stack section reads -->
      <div class="sfoot-stack" data-testid="story-footer-stack">
        <span class="sfoot-stack-label" aria-hidden="true">{{ t('landingStory.footer.stack', 'Built with') }}</span>
        <ul class="sfoot-stack-list" :aria-label="t('landingStory.footer.stackLabel', 'Software in this stack')">
          <li v-for="name in STACK_SOFTWARE" :key="name">{{ name }}</li>
        </ul>
      </div>
      <div class="sfoot-bottom">
        <span data-testid="story-footer-copyright">{{ t('landingPage.footer.copyright') }}</span>
        <span class="sfoot-sep" aria-hidden="true">·</span>
        <span data-testid="story-footer-hosting">{{ t('landingStory.footer.hosting', 'Hosted in Germany (Hetzner)') }}</span>
      </div>
    </div>
  </footer>
</template>

<script setup lang="ts">
/** V0685 85-LB1: the story landing page's footer: the roadmap, the docs, the code base, the status page and the legal pages.
 *  V0685 85-LC8: under the links, the software the stack runs on (data/landing/stackSoftware.ts, the classic page's list). */
import { useI18n } from '@/composables/useI18n'
import { STACK_SOFTWARE } from '@/data/landing/stackSoftware'
import { safeExternalUrl } from '@/utils/safeUrl'
import { GITHUB_REPO_URL } from '../projectLinks'

const { t } = useI18n()

/** A page of this console (a route), or an outside address, which opens in a new tab. */
type FooterLink = { id: string; key: string; fallback: string } & ({ to: string } | { href: string })

const FOOTER_LINKS: readonly FooterLink[] = [
  { id: 'roadmap', to: '/roadmap', key: 'landingPage.footer.roadmap', fallback: 'Roadmap' },
  { id: 'docs', to: '/docs', key: 'landingPage.footer.docs', fallback: 'Docs' },
  // the label is the brand's own name in every language
  { id: 'github', href: GITHUB_REPO_URL, key: 'landingPage.footer.github', fallback: 'GitHub' },
  { id: 'status', to: '/status', key: 'landingPage.footer.status', fallback: 'Status' },
  { id: 'pricing', to: '/pricing', key: 'landingPage.footer.pricing', fallback: 'Pricing' },
  { id: 'contact', to: '/contact', key: 'landingPage.footer.contact', fallback: 'Contact' },
  { id: 'terms', to: '/legal/terms', key: 'landingPage.footer.terms', fallback: 'Terms' },
  { id: 'privacy', to: '/legal/privacy', key: 'landingPage.footer.privacy', fallback: 'Privacy' },
  { id: 'disclaimer', to: '/legal/disclaimer', key: 'landingPage.footer.disclaimer', fallback: 'Disclaimer' },
  { id: 'cookies', to: '/legal/cookies', key: 'landingPage.footer.cookies', fallback: 'Cookies' },
  { id: 'sla', to: '/legal/sla', key: 'landingPage.footer.sla', fallback: 'SLA' },
  { id: 'dpa', to: '/legal/dpa', key: 'landingPage.footer.dpa', fallback: 'DPA' },
  { id: 'imprint', to: '/legal/imprint', key: 'landingPage.footer.imprint', fallback: 'Imprint' },
]
</script>

<style scoped>
.sfoot {
  position: relative; z-index: 1; padding: 2.5rem 0; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.06);
  /* V0685 85-LC7: an opaque base, so the footer's small text reads on the page colour wherever the background's glows and beam are */
  background: radial-gradient(ellipse 80% 50% at 50% 100%, rgba(var(--nc-primary-rgb), 0.02) 0%, transparent 70%), #060810;
}
/* the page's one content edge (--story-edge), as the sections' container */
.sfoot-inner { max-width: var(--story-edge, 1180px); margin: 0 auto; padding: 0 2rem; }
.sfoot-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 2rem; margin-bottom: 2rem; }
.sfoot-brand { display: flex; flex-direction: column; gap: 0.35rem; }
.sfoot-name { font-size: 0.8rem; letter-spacing: 0.18em; color: #778899; }
/* every line here keeps at least 4.5:1 on the page's #060810 */
.sfoot-tagline { font-size: 0.7rem; color: #738393; }
.sfoot-links { display: flex; gap: 1.2rem 1.5rem; flex-wrap: wrap; justify-content: flex-end; }
.sfoot-links a { font-size: 0.75rem; color: #7a8a9a; text-decoration: none; transition: color 0.2s; }
.sfoot-links a:hover { color: var(--nc-primary); }
/* V0685 85-LC8: the stack's software, very small and quiet: one wrapped row of names under the links, a dot between them
   that is drawn (no character, so a screen reader reads a list of names), each line at 4.5:1 or better on #060810 */
.sfoot-stack { display: flex; align-items: baseline; gap: 0.4rem 0.9rem; margin: -0.6rem 0 1.6rem; }
.sfoot-stack-label {
  flex: 0 0 auto; font-family: 'IBM Plex Mono', monospace; font-size: 0.56rem; letter-spacing: 0.16em; text-transform: uppercase; color: #8796a5;
}
.sfoot-stack-list {
  display: flex; flex-wrap: wrap; align-items: center; gap: 0.3rem 0.5rem; margin: 0; padding: 0; list-style: none;
  font-family: 'IBM Plex Mono', monospace; font-size: 0.6rem; line-height: 1.5; letter-spacing: 0.02em; color: #738393;
}
.sfoot-stack-list li { display: inline-flex; align-items: center; gap: 0.5rem; }
/* the dot follows a name, so a wrapped line starts with a name */
.sfoot-stack-list li:not(:last-child)::after { content: ''; width: 2px; height: 2px; border-radius: 50%; background: #3d4b59; }
.sfoot-bottom { display: flex; flex-wrap: wrap; gap: 0.2rem 0.6rem; padding-top: 1.5rem; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.04); font-size: 0.7rem; color: #6e7e8e; }
.sfoot-sep { color: #33414f; }
@media (max-width: 900px) {
  .sfoot-inner { padding: 0 1.25rem; }
  .sfoot-top { flex-direction: column; }
  .sfoot-links { justify-content: flex-start; }
  .sfoot-stack { flex-direction: column; gap: 0.45rem; margin-top: 0; }
  /* on a phone the names wrap over many lines: keep them close, so the row stays small */
  .sfoot-stack-list { gap: 0.1rem 0.45rem; letter-spacing: 0; }
}
</style>
