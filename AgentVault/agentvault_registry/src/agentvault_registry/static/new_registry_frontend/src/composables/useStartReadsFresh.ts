/**
 * V0687 87-FP (B5): what the console reads when it starts is read again when the page is shown again after a while.
 *
 * An installed app is not reloaded: its page can live for weeks, and what it read when it started (the legal config, the
 * registry's config, the account's profile with the documents asked of it) was its answer for as long as it lived. A page
 * restored by the browser from its history or its page cache takes the same answers without asking. Each module renews a
 * copy older than ten minutes at its next use; this renews them when the page is shown again, so the next thing a person
 * opens is read from the registry, and the profile (which names the documents to accept) when the page was hidden that long.
 */
import { onBeforeUnmount, onMounted } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { loadLegalConfig, START_READ_MAX_AGE_MS } from '@/services/legal/config'
import { loadRegistryConfig } from '@/composables/useRegistryConfig'

export function useStartReadsFresh(): void {
  const auth = useAuthStore()
  let hiddenAt = 0

  /** `hiddenFor`: how long the page was out of sight (Infinity: restored from the page cache, its age unknown) */
  function renew(hiddenFor: number): void {
    void loadLegalConfig()            // read again only where its copy is older than ten minutes
    void loadRegistryConfig()         // the same
    if (hiddenFor > START_READ_MAX_AGE_MS && auth.isAuthenticated) void auth.refreshProfile()
  }
  function onVisibility(): void {
    if (document.hidden) { hiddenAt = Date.now(); return }
    const was = hiddenAt ? Date.now() - hiddenAt : 0
    hiddenAt = 0
    renew(was)
  }
  function onPageShow(e: PageTransitionEvent): void {
    if (e.persisted) renew(Infinity)
  }

  onMounted(() => {
    document.addEventListener('visibilitychange', onVisibility)
    window.addEventListener('pageshow', onPageShow)
  })
  onBeforeUnmount(() => {
    document.removeEventListener('visibilitychange', onVisibility)
    window.removeEventListener('pageshow', onPageShow)
  })
}
