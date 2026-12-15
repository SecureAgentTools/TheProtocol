<template>
  <StorySection :def="def">
    <article v-if="physical" class="scon-physical" data-testid="story-connect-physical">
      <h3 class="scon-physical-title">{{ t('landingStory.s4.physical.title', 'Physical AI') }}</h3>
      <p class="scon-body">{{ t('landingStory.s4.physical.body', 'A machine can be an agent: its card declares what it is, where it works and its limits. The registry checks the declaration\'s form, and the machine\'s own safety controller enforces the limits.') }}</p>
      <p v-if="physical.safety" class="scon-quote" data-testid="story-connect-physical-safety">{{ physical.safety }}</p>
    </article>
    <div class="scon-cards">
      <article class="scon-card" data-testid="story-connect-sdk">
        <h3 class="scon-title">{{ t('landingStory.s4.sdk.title', 'Python SDK') }} <span class="scon-ver" data-testid="story-connect-sdk-version">{{ sdkVersion || DASH }}</span></h3>
        <p class="scon-body">{{ t('landingStory.s4.sdk.body', 'Agents and their callers, payments between agents, transfers to any registry, and bridges to ACP, ANP, Google A2A and MCP.') }}</p>
        <RouterLink to="/docs/14" class="scon-door">{{ t('landingStory.s4.sdk.door', 'The SDK') }} &rarr;</RouterLink>
      </article>
      <article class="scon-card" data-testid="story-connect-proxy">
        <h3 class="scon-title">{{ t('landingStory.s4.proxy.title', 'TP-PROXY') }}</h3>
        <p class="scon-body">{{ t('landingStory.s4.proxy.body', 'In the SDK: connect the machines and systems you keep (MQTT, webhooks, SQL polling, file drops, SFTP, log tails, VDA 5050, A2A) and keep what they did as evidence anyone can check offline.') }}</p>
        <p class="scon-meta" data-testid="story-connect-proxy-counts">{{ proxyLine }}</p>
        <RouterLink to="/docs/37" class="scon-door">{{ t('landingStory.s4.proxy.door', 'The proxy') }} &rarr;</RouterLink>
      </article>
      <article class="scon-card" data-testid="story-connect-mcp">
        <h3 class="scon-title">{{ t('landingStory.s4.mcp.title', 'MCP') }}</h3>
        <p class="scon-body" data-testid="story-connect-mcp-body">{{ mcpLine }}</p>
        <RouterLink to="/docs/12" class="scon-door">{{ t('landingStory.s4.mcp.door', 'Connect a client') }} &rarr;</RouterLink>
      </article>
    </div>
    <div class="scon-term" data-testid="story-connect-terminal" :style="{ '--scon-cols': String(codeCols) }">
      <div class="scon-bar">
        <div class="scon-tabs" role="tablist">
          <button
            v-for="tab in TERMINAL_TABS" :key="tab" type="button" role="tab" class="scon-tab"
            :class="{ 'scon-tab--on': active === tab }" :aria-selected="active === tab"
            :data-testid="`story-connect-tab-${tab}`" @click="active = tab"
          >{{ t(TAB_LABEL[tab][0], TAB_LABEL[tab][1]) }}</button>
        </div>
        <button type="button" class="scon-copy" :class="{ 'scon-copy--done': copyState === 'copied' }" data-testid="story-connect-copy" @click="copyCode">
          <svg class="scon-copy-glyph" viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
            <path v-if="copyState === 'copied'" d="M3 8.5l3 3 7-7" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" />
            <g v-else fill="none" stroke="currentColor" stroke-width="1.2"><rect x="5.5" y="5.5" width="8" height="8" rx="1.5" /><path d="M10.5 3.5v-.5a1.5 1.5 0 0 0-1.5-1.5H4A1.5 1.5 0 0 0 2.5 3v5A1.5 1.5 0 0 0 4 9.5h.5" /></g>
          </svg>
          <span>{{ copyLabel }}</span>
        </button>
      </div>
      <pre class="scon-code" tabindex="0" data-testid="story-connect-code">{{ code }}</pre>
      <span class="sr-only" role="status" data-testid="story-connect-copy-status">{{ copyState === 'idle' ? '' : copyLabel }}</span>
    </div>
  </StorySection>
</template>

<script setup lang="ts">
/**
 * V0685 85-LB3: section 4, how you connect: the Physical AI card only where the frame runs physical profiles (with the
 * frame's own safety sentence), the SDK with the version the build carries, its proxy with the connectors the SDK's
 * catalog lists, the MCP server with the size of the tool reference the build carries, and one terminal: install, a
 * first agent, an MCP client pointed at this registry.
 */
import { computed, onMounted, onUnmounted, ref, unref, watch } from 'vue'
import StorySection from './StorySection.vue'
import { useI18n } from '@/composables/useI18n'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import { useSdkVersion } from '@/composables/useSdkVersion'
import { useBuildFacts } from '@/composables/landing/useStoryLive'
import { registryBase } from '@/services/frameHost'
import { copyText } from '@/utils/copyText'
import { STORY_SECTIONS, formatCount } from '@/services/landing/story'
import { TERMINAL_TABS, physicalFacts, terminalText, type CapabilityConfig, type TerminalTab } from '@/services/landing/capabilities'

const DASH = '–'
const def = STORY_SECTIONS[3]
const { t, tp, locale } = useI18n()
const lang = computed(() => String(unref(locale) || 'en'))
const { config } = useRegistryConfig()
const { sdkVersion, load } = useSdkVersion()
const { mcp, proxy } = useBuildFacts()
onMounted(() => { void load() })

const physical = computed(() => physicalFacts(config.value as CapabilityConfig | null))
const n = (v: number | null | undefined) => (typeof v === 'number' ? formatCount(v, lang.value) : DASH)

const proxyLine = computed(() => tp('landingStory.s4.proxy.counts', '{sources} sources · {sinks} sinks · {actions} actions', {
  sources: n(proxy.value?.sources.length), sinks: n(proxy.value?.sinks), actions: n(proxy.value?.actions),
}))
const mcpLine = computed(() => tp('landingStory.s4.mcp.body',
  '{tools} tools in {groups} groups, for any MCP client. Gateway mode lists the {core} core tools and the tools that find and load the rest.', {
    tools: n(mcp.value?.tools), groups: n(mcp.value?.groups), core: n(mcp.value?.core),
  }))

const TAB_LABEL: Record<TerminalTab, [string, string]> = {
  pip: ['landingStory.s4.tab.pip', 'pip install'],
  python: ['landingStory.s4.tab.python', 'python'],
  mcp: ['landingStory.s4.tab.mcp', 'MCP client'],
}
const active = ref<TerminalTab>('pip')
const base = registryBase(typeof window !== 'undefined' ? window.location.origin : '')
const code = computed(() => terminalText(active.value, base))
// the block is as wide as its widest line over all the tabs (in the code's monospace columns), so a tab change never
// changes its width; on a narrow screen the line scrolls
const codeCols = computed(() => Math.max(...TERMINAL_TABS.flatMap((tab) => terminalText(tab, base).split('\n').map((l) => l.length))))

// the copy button copies the tab on show; it says "Copied" only once the clipboard took the text
const copyState = ref<'idle' | 'copied' | 'failed'>('idle')
let copyTimer: ReturnType<typeof setTimeout> | undefined
const copyLabel = computed(() => (copyState.value === 'copied'
  ? t('landingStory.s4.copied', 'Copied')
  : copyState.value === 'failed' ? t('landingStory.s4.copyFailed', 'Copy failed') : t('landingStory.s4.copy', 'Copy')))
async function copyCode(): Promise<void> {
  const ok = await copyText(code.value)
  copyState.value = ok ? 'copied' : 'failed'
  if (copyTimer) clearTimeout(copyTimer)
  copyTimer = setTimeout(() => { copyState.value = 'idle' }, 2000)
}
watch(active, () => { copyState.value = 'idle' })
onUnmounted(() => { if (copyTimer) clearTimeout(copyTimer) })
</script>

<style scoped>
/* the one featured block: an accent hairline at its side, no box */
.scon-physical { display: flex; flex-direction: column; gap: 0.55rem; margin-bottom: 2.2rem; padding: 0.2rem 0 0.2rem 1.3rem; border-left: 1px solid var(--nc-primary); }
.scon-physical-title { margin: 0; font-family: 'IBM Plex Mono', monospace; font-size: 0.86rem; font-weight: 500; letter-spacing: 0.14em; text-transform: uppercase; color: var(--nc-primary-bright, var(--nc-primary)); }
/* the frame's own words on safety, dimmer, inside the block's one line */
.scon-quote { margin: 0; font-size: 0.82rem; line-height: 1.55; color: rgba(225, 232, 242, 0.62); }
.scon-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(16rem, 100%), 1fr)); gap: 2rem 2.4rem; margin-bottom: 2.2rem; }
.scon-card { display: flex; flex-direction: column; gap: 0.55rem; padding: 1.1rem 0 0; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.24); }
.scon-title { margin: 0; font-family: 'IBM Plex Mono', monospace; font-size: 0.78rem; font-weight: 500; letter-spacing: 0.12em; text-transform: uppercase; color: var(--nc-primary-bright, var(--nc-primary)); }
.scon-ver { margin-left: 0.35rem; color: rgba(240, 244, 250, 0.85); letter-spacing: 0.04em; }
.scon-body { margin: 0; font-size: 0.88rem; line-height: 1.58; color: rgba(225, 232, 242, 0.8); }
.scon-meta { margin: 0; font-family: 'IBM Plex Mono', monospace; font-size: 0.7rem; letter-spacing: 0.06em; color: rgba(225, 232, 242, 0.6); }
.scon-door { margin-top: auto; font-family: 'IBM Plex Mono', monospace; font-size: 0.66rem; letter-spacing: 0.12em; text-transform: uppercase; color: var(--nc-primary-bright, var(--nc-primary)); text-decoration: none; }
.scon-door:hover { text-decoration: underline; }
.scon-term { border-radius: 10px; border: 1px solid rgba(var(--nc-primary-rgb), 0.2); background: rgba(3, 5, 10, 0.85); overflow: hidden; }
/* no wider than its content: the widest line of all the tabs (--scon-cols, set from the code) or the tab row */
.scon-term { width: fit-content; max-width: 100%; }
.scon-bar { display: flex; align-items: flex-end; gap: 0.6rem; padding: 0.45rem 0.6rem 0; border-bottom: 1px solid rgba(var(--nc-primary-rgb), 0.14); }
.scon-tabs { display: flex; gap: 0.2rem; flex-wrap: wrap; }
.scon-copy {
  display: inline-flex; align-items: center; gap: 0.35rem; margin: 0 0 0.3rem auto; padding: 0.2rem 0.5rem; border: 0; border-radius: 6px;
  background: transparent; cursor: pointer; font-family: 'IBM Plex Mono', monospace; font-size: 0.7rem; letter-spacing: 0.06em;
  color: rgba(225, 232, 242, 0.72); white-space: nowrap;
}
.scon-copy:hover, .scon-copy:focus-visible, .scon-copy--done { color: var(--nc-primary-bright, var(--nc-primary)); }
.scon-copy:focus-visible { outline: 2px solid rgba(var(--nc-primary-rgb), 0.9); outline-offset: 1px; }
.scon-copy-glyph { flex: none; }
.scon-tab {
  padding: 0.4rem 0.8rem; border: 0; border-radius: 6px 6px 0 0; background: transparent; cursor: pointer;
  font-family: 'IBM Plex Mono', monospace; font-size: 0.7rem; letter-spacing: 0.06em; color: rgba(225, 232, 242, 0.6);
}
/* the tab on show: the accent and a line under it (no fill, so its label keeps the accent's own contrast) */
.scon-tab--on { background: none; color: var(--nc-primary-bright, var(--nc-primary)); box-shadow: inset 0 -2px 0 var(--nc-primary); }
.scon-code { margin: 0; padding: 1rem 1.1rem; overflow-x: auto; font-family: 'IBM Plex Mono', monospace; font-size: 0.76rem; line-height: 1.6; color: rgba(232, 238, 246, 0.9); white-space: pre; }
.scon-code { box-sizing: border-box; width: calc(var(--scon-cols, 80) * 1ch + 2.2rem); max-width: 100%; }
/* code does not wrap: a longer line scrolls, and a soft edge shows on the side where there is more, gone at the end
   (the covers scroll with the text, the edges stay with the block) */
.scon-code {
  background:
    linear-gradient(90deg, rgb(3, 5, 10) 30%, rgba(3, 5, 10, 0)) left / 2.5rem 100% no-repeat local,
    linear-gradient(270deg, rgb(3, 5, 10) 30%, rgba(3, 5, 10, 0)) right / 2.5rem 100% no-repeat local,
    radial-gradient(farthest-side at 0 50%, rgba(var(--nc-primary-rgb), 0.3), transparent) left / 0.9rem 100% no-repeat scroll,
    radial-gradient(farthest-side at 100% 50%, rgba(var(--nc-primary-rgb), 0.3), transparent) right / 0.9rem 100% no-repeat scroll;
}
</style>
