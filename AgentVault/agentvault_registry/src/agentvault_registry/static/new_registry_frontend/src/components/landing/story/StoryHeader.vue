<template>
  <header class="sh" :class="{ 'sh--open': menuOpen }" data-testid="story-header">
    <div class="sh-inner">
      <!-- the brand and the live pill: the release the frame's signed card states, the dot the status line's verdict -->
      <div class="sh-left">
        <RouterLink to="/" class="sh-brand" data-testid="story-brand">
          <ProtocolMark :size="34" alive />
          <span class="sh-name">THE PROTOCOL</span>
        </RouterLink>
        <div ref="pillRef" class="sh-pill-wrap">
          <button
            type="button"
            class="sh-pill"
            data-testid="story-pill"
            aria-haspopup="menu"
            :aria-expanded="pillOpen"
            @click.stop="pillOpen = !pillOpen"
          >
            <span class="sh-dot" :class="`sh-dot--${verdict}`" data-testid="story-pill-dot" aria-hidden="true"></span>
            <span class="sh-pill-live">{{ t('landingStory.pill.live', 'Live') }}</span>
            <span class="sh-pill-sep" aria-hidden="true">·</span>
            <span class="sh-pill-release" data-testid="story-pill-release">{{ release || DASH }}</span>
            <svg class="sh-chev" width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><path d="M2 3.5l3 3 3-3" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>
          </button>
          <ul v-if="pillOpen" class="sh-pill-menu" role="menu" data-testid="story-pill-menu">
            <li v-for="item in menu" :key="item.id" role="none">
              <RouterLink
                v-if="item.to"
                :to="item.to"
                role="menuitem"
                class="sh-pill-item"
                :data-testid="`story-pill-${item.id}`"
                @click="pillOpen = false"
              >{{ t(item.labelKey, item.fallback) }}</RouterLink>
              <a
                v-else-if="item.href"
                :href="safeExternalUrl(item.href)"
                target="_blank"
                rel="noopener"
                role="menuitem"
                class="sh-pill-item"
                :data-testid="`story-pill-${item.id}`"
              >{{ t(item.labelKey, item.fallback) }}</a>
              <button
                v-else
                type="button"
                role="menuitem"
                class="sh-pill-item"
                :data-testid="`story-pill-${item.id}`"
                @click.stop="copy(item)"
              >{{ copied === item.id ? t('landingStory.pill.copied', 'Copied') : t(item.labelKey, item.fallback) }}</button>
            </li>
          </ul>
        </div>
      </div>

      <!-- the five links; on a phone they open from the menu button -->
      <nav class="sh-centre" :aria-label="t('landingStory.header.navLabel', 'Main')" data-testid="story-nav">
        <RouterLink
          v-for="l in links"
          :key="l.id"
          :to="l.to"
          class="sh-link"
          :data-testid="`story-nav-${l.id}`"
          @click="menuOpen = false"
        >{{ t(l.labelKey, l.fallback) }}</RouterLink>
      </nav>

      <div class="sh-right">
        <RouterLink to="/login" class="sh-login" data-testid="story-login">{{ t('landingPage.nav.logIn', 'Log in') }}</RouterLink>
        <RouterLink to="/register" class="sh-register" data-testid="story-register">{{ t('landingPage.nav.register', 'Register') }}</RouterLink>
        <div ref="langRef" class="sh-lang">
          <button
            type="button"
            class="sh-lang-btn"
            data-testid="story-lang"
            :aria-label="t('landingStory.header.language', 'Language') + ': ' + (availableLocales[locale] || locale)"
            aria-haspopup="menu"
            :aria-expanded="langOpen"
            @click.stop="langOpen = !langOpen"
          >
            <span>{{ String(locale).toUpperCase() }}</span>
            <svg class="sh-chev" width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><path d="M2 3.5l3 3 3-3" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>
          </button>
          <ul v-if="langOpen" class="sh-lang-menu" role="menu">
            <li v-for="(name, code) in availableLocales" :key="code" role="none">
              <button
                type="button"
                role="menuitem"
                class="sh-lang-item"
                :class="{ 'sh-lang-item--active': locale === code }"
                @click="pickLocale(String(code))"
              >
                <span class="sh-lang-code">{{ String(code).toUpperCase() }}</span>
                <span>{{ name }}</span>
              </button>
            </li>
          </ul>
        </div>
        <button
          type="button"
          class="sh-burger"
          data-testid="story-burger"
          :aria-label="menuOpen ? t('landingPage.nav.closeMenu', 'Close menu') : t('landingPage.nav.openMenu', 'Open menu')"
          :aria-expanded="menuOpen"
          @click="menuOpen = !menuOpen"
        >
          <svg v-if="!menuOpen" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="18" x2="21" y2="18"/></svg>
          <svg v-else width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
        </button>
      </div>
    </div>
  </header>
</template>

<script setup lang="ts">
/**
 * V0685 85-LB1: the story landing page's header, in three zones: the brand with the live pill (the dot is the status
 * line's verdict, the release is read from the frame's signed registry card; a dash while unread), the five links
 * (Journal only where the frame carries the journal), and Log in, Register and the language. On a phone the centre
 * opens from the menu button.
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import ProtocolMark from '@/components/ProtocolMark.vue'
import { useI18n } from '@/composables/useI18n'
import { setLocale } from '@/i18n'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import { useCardRelease, useStackVerdict } from '@/composables/landing/useStoryLive'
import { headerLinks, pillMenu, type PillItem } from '@/services/landing/story'
import { registryBase } from '@/services/frameHost'
import { safeExternalUrl } from '@/utils/safeUrl'

const DASH = '–'

const { t, locale, availableLocales } = useI18n()
const { config } = useRegistryConfig()
const { release } = useCardRelease()
const { verdict } = useStackVerdict()

const links = computed(() => headerLinks(config.value))
const menu = pillMenu(registryBase(typeof window !== 'undefined' ? window.location.origin : ''))

const menuOpen = ref(false)
const pillOpen = ref(false)
const langOpen = ref(false)
const copied = ref<string | null>(null)
const pillRef = ref<HTMLElement | null>(null)
const langRef = ref<HTMLElement | null>(null)
let copiedTimer: ReturnType<typeof setTimeout> | null = null

function copy(item: PillItem): void {
  if (!item.copy || typeof navigator === 'undefined' || !navigator.clipboard) return
  navigator.clipboard.writeText(item.copy).then(() => {
    copied.value = item.id
    if (copiedTimer) clearTimeout(copiedTimer)
    copiedTimer = setTimeout(() => { copied.value = null }, 1400)
  }).catch(() => { /* the item keeps its label */ })
}

function pickLocale(code: string): void {
  setLocale(code as any)
  langOpen.value = false
}

function closeOnOutside(e: MouseEvent): void {
  const target = e.target as Node
  if (pillOpen.value && pillRef.value && !pillRef.value.contains(target)) pillOpen.value = false
  if (langOpen.value && langRef.value && !langRef.value.contains(target)) langOpen.value = false
}
onMounted(() => document.addEventListener('click', closeOnOutside))
onUnmounted(() => {
  document.removeEventListener('click', closeOnOutside)
  if (copiedTimer) clearTimeout(copiedTimer)
})
</script>

<style scoped>
.sh {
  position: fixed; top: 0; left: 0; right: 0; z-index: 50;
  background: linear-gradient(180deg, rgba(6, 8, 16, 0.92), rgba(6, 8, 16, 0.72));
  backdrop-filter: blur(10px);
  border-bottom: 1px solid rgba(var(--nc-primary-rgb), 0.08);
  font-family: 'IBM Plex Sans', system-ui, sans-serif;
}
/* the page's one content edge (--story-edge): the brand starts where the hero's text and every section start */
.sh-inner {
  max-width: var(--story-edge, 1180px); margin: 0 auto; padding: 0.7rem 2rem;
  display: flex; align-items: center; gap: 1.25rem;
}
.sh-left { display: flex; align-items: center; gap: 0.9rem; flex-shrink: 0; }
.sh-brand { display: flex; align-items: center; gap: 0.65rem; text-decoration: none; color: #e8eef6; }
.sh-name { font-size: 0.82rem; font-weight: 600; letter-spacing: 0.2em; white-space: nowrap; }
.sh-pill-wrap { position: relative; }
.sh-pill {
  display: inline-flex; align-items: center; gap: 0.4rem; cursor: pointer;
  padding: 0.28rem 0.6rem; border-radius: 999px;
  border: 1px solid rgba(var(--nc-primary-rgb), 0.22); background: rgba(var(--nc-primary-rgb), 0.06);
  color: rgba(255, 255, 255, 0.86); font-family: 'IBM Plex Mono', monospace; font-size: 0.66rem; letter-spacing: 0.08em;
}
.sh-pill:hover { border-color: rgba(var(--nc-primary-rgb), 0.45); }
.sh-pill-live { text-transform: uppercase; letter-spacing: 0.14em; }
.sh-pill-sep { opacity: 0.45; }
.sh-pill-release { min-width: 2.6rem; text-align: left; }
.sh-chev { opacity: 0.6; }
.sh-dot { width: 7px; height: 7px; border-radius: 50%; background: rgba(255, 255, 255, 0.25); flex: 0 0 auto; }
.sh-dot--up { background: #00c853; box-shadow: 0 0 8px rgba(0, 200, 83, 0.6); animation: shPulse 2.4s ease-in-out infinite; }
.sh-dot--partial { background: #f5a623; box-shadow: 0 0 8px rgba(245, 166, 35, 0.6); }
.sh-dot--wait { background: rgba(255, 255, 255, 0.25); }
@keyframes shPulse { 0%, 100% { box-shadow: 0 0 6px rgba(0, 200, 83, 0.5); } 50% { box-shadow: 0 0 12px rgba(0, 200, 83, 0.85); } }
.sh-pill-menu, .sh-lang-menu {
  position: absolute; top: calc(100% + 0.45rem); left: 0; min-width: 14rem; margin: 0; padding: 0.35rem;
  list-style: none; border-radius: 10px; border: 1px solid rgba(var(--nc-primary-rgb), 0.18);
  background: rgba(8, 11, 20, 0.97); box-shadow: 0 18px 40px rgba(0, 0, 0, 0.5);
}
.sh-lang-menu { left: auto; right: 0; min-width: 11rem; max-height: 60vh; overflow: auto; }
.sh-pill-item, .sh-lang-item {
  display: flex; align-items: center; gap: 0.6rem; width: 100%; padding: 0.45rem 0.6rem; border-radius: 6px;
  color: rgba(255, 255, 255, 0.82); text-decoration: none; background: none; border: none; cursor: pointer;
  font-family: 'IBM Plex Mono', monospace; font-size: 0.7rem; letter-spacing: 0.03em; text-align: left;
}
.sh-pill-item:hover, .sh-lang-item:hover, .sh-lang-item--active { background: rgba(var(--nc-primary-rgb), 0.1); color: var(--nc-primary); }
.sh-lang-code { min-width: 1.8rem; opacity: 0.7; }
.sh-centre { display: flex; align-items: center; gap: 0.25rem; margin: 0 auto; }
.sh-link {
  padding: 0.4rem 0.7rem; border-radius: 6px; color: rgba(255, 255, 255, 0.72); text-decoration: none;
  font-size: 0.82rem; letter-spacing: 0.02em; transition: color 0.2s, background 0.2s;
}
.sh-link:hover { color: #fff; background: rgba(var(--nc-primary-rgb), 0.08); }
.sh-right { display: flex; align-items: center; gap: 0.6rem; flex-shrink: 0; margin-left: auto; }
.sh-login { color: rgba(255, 255, 255, 0.8); text-decoration: none; font-size: 0.82rem; padding: 0.4rem 0.6rem; }
.sh-login:hover { color: var(--nc-primary); }
.sh-register {
  padding: 0.42rem 0.95rem; border-radius: 6px; text-decoration: none; font-size: 0.8rem; font-weight: 600;
  color: var(--nc-on-primary); background: var(--nc-primary); box-shadow: 0 0 18px rgba(var(--nc-primary-rgb), 0.35);
}
.sh-register:hover { box-shadow: 0 0 26px rgba(var(--nc-primary-rgb), 0.55); }
.sh-lang { position: relative; }
.sh-lang-btn {
  display: inline-flex; align-items: center; gap: 0.3rem; padding: 0.35rem 0.5rem; border-radius: 6px; cursor: pointer;
  background: none; border: 1px solid rgba(255, 255, 255, 0.1); color: rgba(255, 255, 255, 0.75);
  font-family: 'IBM Plex Mono', monospace; font-size: 0.68rem;
}
.sh-burger { display: none; background: none; border: none; color: rgba(255, 255, 255, 0.85); cursor: pointer; padding: 0.25rem; }

@media (max-width: 1023px) {
  .sh-inner { flex-wrap: wrap; gap: 0.75rem; }
  .sh-burger { display: inline-flex; }
  .sh-centre {
    display: none; order: 3; width: 100%; flex-direction: column; align-items: stretch; margin: 0;
    padding: 0.4rem 0 0.6rem; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.08);
  }
  .sh--open .sh-centre { display: flex; }
  .sh-link { padding: 0.65rem 0.4rem; font-size: 0.9rem; }
}
@media (max-width: 900px) {
  .sh-inner { padding: 0.6rem 1.25rem; }
}
@media (max-width: 560px) {
  /* V0685 85-PM3: not display: none (a link whose only word is not displayed has no name): the word stays for a screen reader and takes no room */
  .sh-name { position: absolute; width: 1px; height: 1px; margin: -1px; padding: 0; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }
  .sh-login { display: none; }
  /* one row on a phone: the pill keeps its dot and the release, the word Live goes */
  .sh-inner { gap: 0.5rem; }
  .sh-right { gap: 0.45rem; }
  .sh-pill-live, .sh-pill-sep { display: none; }
}
@media (max-width: 400px) {
  /* still one row on a 360 px phone: tighter gaps and paddings, the same pieces */
  .sh-left { gap: 0.55rem; }
  .sh-pill { padding: 0.28rem 0.5rem; gap: 0.35rem; }
  .sh-pill-release { min-width: 2.3rem; }
  .sh-register { padding: 0.42rem 0.7rem; }
}
@media (prefers-reduced-motion: reduce) {
  .sh-dot--up { animation: none; }
}
</style>
