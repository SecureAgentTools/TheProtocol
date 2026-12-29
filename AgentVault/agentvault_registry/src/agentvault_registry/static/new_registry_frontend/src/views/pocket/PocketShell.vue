<!--
  POCKET mode — the consumer shell (2026-07-07 · AAA+ polish 2026-07-08). Phone-app layout:
  ambient glow field, minimal header (frame + IRONKEY badge), routed tab content, thumb-zone
  bottom bar with an active pill (safe-area aware). Full Mission Control ("Advanced mode") is
  one tap away in More — untouched.
-->
<template>
  <div class="pk-shell">
    <div class="pk-ambient" aria-hidden="true"></div>

    <header class="pk-top">
      <!-- §POCKETCREDS — the identity corner IS the identity control: tapping
           the brand opens the global agent sheet (switch / import / adopt).
           The acting line makes "who am I right now" permanent chrome instead
           of something each tab answers differently. -->
      <button class="pk-brand" data-testid="pk-acting-chip" @click="agentSheetTab = 'switch'; agentSheetOpen = true"
              :aria-label="actingName ? `${t('pocket.shell.actingAs', 'Acting as')} ${actingName}` : t('pocket.agentSheet.title', 'Acting agent')">
        <!-- §OURCHAT polish (2026-08-25, D3) — the mark had NINE desktop mounts
             and ZERO in Pocket. It sits BESIDE the dot rather than replacing it,
             because they are two different facts: the mark says whose app this
             is, the dot says what mode the registry is enforcing. Collapsing
             them would make the brand blink green.
             `alive` is deliberately OFF: that mode runs a breathing drop-shadow,
             a 5s sweep and a blinking core forever, which on a phone is battery
             spent on chrome — and it would compete with the dot's own pulse,
             which is the one animation here that MEANS something.
             aria-hidden: the button already names itself via aria-label, so the
             mark would only add a second voice for one control. -->
        <ProtocolMark :size="24" class="pk-mark" aria-hidden="true" />
        <!-- The ENFORCE text badge was header real estate spent on something More
             already states. The dot that was always here now CARRIES
             the meaning: solid green = IRONKEY enforce, mode readable on
             touch/hover and to screen readers. -->
        <span class="pk-dot" :class="{ enforce: ironkeyMode === 'enforce' }" role="img"
              :title="ironkeyMode ? `IRONKEY ${ironkeyMode} (details in Menu → Settings)` : ''"
              :aria-label="ironkeyMode ? `IRONKEY ${ironkeyMode}` : 'registry status'"></span>
        <span class="pk-brand-col">
          <span class="pk-brand-name">{{ registryName }}</span>
          <span class="pk-acting" data-testid="pk-acting-line">
            <!-- V0652 (ak), session-lead's review item 18: the text in a span of its own, so a narrow phone ends it
                 with an ellipsis (an anonymous flex item cannot) instead of cutting a word -->
            <span class="pk-acting-text"><template v-if="actingName">{{ t('pocket.shell.actingAs', 'Acting as') }}{{ ' ' }}<strong>{{ actingName }}</strong></template>
            <template v-else>{{ t('pocket.shell.noActing', 'No acting agent — tap to choose') }}</template></span>
            <Icon name="mdi:chevron-down" class="pk-acting-chev" />
          </span>
        </span>
      </button>
      <div class="pk-top-right">
        <!-- V0685 85-PM (design 5): the header says who you are acting as and holds ONE Assistant button (typed, voice, or Claude).
             The clipboard and the bell are Needs you now (a tab); the microphone is inside the Assistant. -->
        <router-link to="/pocket/assistant" class="pk-assist" data-tour="pk-assistant-btn" data-testid="pk-assistant-btn"
                     :aria-label="t('pocket.shell.assistant', 'Assistant')">
          <Icon name="mdi:robot-outline" />
          <span class="pk-assist-label">{{ t('pocket.shell.assistant', 'Assistant') }}</span>
        </router-link>
      </div>
    </header>

    <div v-if="!online" class="pk-offline" role="status" data-testid="pk-offline">
      {{ t('pocket.shell.offline', "Offline — showing what this device last saw. Nothing sends until you're back.") }}
    </div>

    <!-- V0685 85-PM: Needs you is a TAB now (/pocket/needs-you), with To decide, Notices and History inside it. This is the same
         command queue the tab page hosts, mounted hidden here only while another page is open so the tab's badge and the app icon
         keep their count; on the Needs you page the page's own copy reports the count (provided below). decisions-only: the badge
         counts what waits on a decision, a notice is a dot. -->
    <BridgeAttention v-if="!onNeedsYou" :show="false" :decisions-only="true" @count="attnCount = $event" />
    <!-- #PK13 — contracts / guild work / disputes arrive in Pocket through the
         existing WORK view (Teleported; its phone sheet CSS is global). -->
    <component :is="BridgeWorkView" v-if="workEver" :show="workOpen" :initial-tab="workLane" :initial-id="workId" :against="workAgainst" :land-seq="workSeq" @close="workOpen = false" />
    <!-- #PK17 — the senate sheet; also reachable from Home's VOTE door via ?sheet=senate. -->
    <PocketSenate :open="senateOpen" @close="senateOpen = false" />
    <!-- §POCKETCREDS — the global agent sheet (switch / import / adopt), owned
         by the shell so every tab shares one instance; ?sheet=agent&tab=… is
         the deep-link door (More's credential rows use it). -->
    <PocketAgentSheet :open="agentSheetOpen" :initial-tab="agentSheetTab"
                      @close="agentSheetOpen = false" @switched="onAgentSwitched"
                      @create="agentSheetOpen = false; uiStore.openQuickAgentModal()" />
    <QuickAgentModal />

    <!-- V0685 85-PM: a note, once, after the update: the bell and the clipboard are Needs you, More is Menu.
         V0685 85-PM3: in the page's own flow under the header, never over it: it was fixed above the tab bar, where it covered the chat's
         composer and the support box's field (the console proof of cut 6), and its see-through background let the words under it show -->
    <!-- said once: a saved menu choice this app could not use fell back to Basic -->
    <div v-if="menu.repairNote.value" class="pk-intro" role="status" data-testid="pk-menu-repair">
      <span>{{ menu.repairNote.value === 'format'
        ? t('pocket.menu.repairFormat', 'Your saved menu could not be read, so Pocket is showing Basic. You can set it again in Menu, Customize.')
        : t('pocket.menu.repairPlace', 'A place in your saved menu is not available here, so it went back to Basic. You can change it in Menu, Customize.') }}</span>
      <button type="button" class="pk-intro-ok" data-testid="pk-menu-repair-ok" @click="menu.clearRepairNote()">{{ t('pocket.menu.introOk', 'Got it') }}</button>
    </div>

    <div v-else-if="introOpen" class="pk-intro" role="status" data-testid="pk-menu-intro">
      <span>{{ t('pocket.menu.intro', 'The bell and the clipboard are now Needs you. More is now Menu.') }}</span>
      <button type="button" class="pk-intro-ok" data-testid="pk-menu-intro-ok" @click="dismissIntro">{{ t('pocket.menu.introOk', 'Got it') }}</button>
    </div>

    <main id="main-content" class="pk-main app-main" tabindex="-1" style="position: relative;">
      <!-- §POCKETBRIDGE2 W3.1 — a throwing tab used to escape to the APP-level
           boundary, unmounting the whole pocket chrome (tab bar, header, lock)
           into the desktop fallback. Caught here, the tab shows recovery in
           place and the shell stays alive. -->
      <ErrorBoundary :fallback="t('pocket.shell.tabError', 'This tab hit an error. The rest of Pocket is fine — try again or switch tabs.')">
        <!-- ⚠ NO `mode="out-in"` HERE, AND IT MUST STAY THAT WAY.
             Every pocket route is a LAZY `() => import(...)`. With out-in, Vue
             tears the old view down, runs its leave transition, and only then
             mounts the new one — but an async component that is still resolving
             when that gap closes never gets mounted at all: the outlet keeps
             rendering an empty comment and only a full page load recovers.
             MEASURED 2026-08-24 on his own report: tapping a thread in the
             OurState list changed the hash, fetched the chunk (HTTP 200), and
             left the screen blank; F5 fixed it. It bit here first because this
             is the app's first LIST → DETAIL step inside one tab, and every
             battery until now entered a thread by URL, so the click path was
             never measured (the "audit that always presses Next" class).
             A simultaneous cross-fade has no gap to fall into. -->
        <router-view v-slot="{ Component }">
          <transition name="pk-tab">
            <component :is="Component" />
          </transition>
        </router-view>
      </ErrorBoundary>
    </main>

    <nav class="pk-bar" :aria-label="t('pocket.shell.navLabel', 'Pocket navigation')" data-tour="pk-tabbar">
      <!-- loop var is `tab`, NOT `t`: `t` is the translate function in this scope
           and a v-for alias would shadow it (the DOM-global-shadowing class).
           V0685 85-PM: Home, Needs you, the person's two places (Basic: Chat), Menu. -->
      <router-link v-for="tab in tabs" :key="tab.id" :to="tab.path" class="pk-tab-btn"
                   :class="{ active: activeTab === tab.id }" :data-testid="'pk-tab-' + tab.id"
                   :data-tour="tab.id === 'needs' ? 'pk-attn' : undefined"
                   :aria-current="activeTab === tab.id ? 'page' : undefined"
                   :aria-label="tab.id === 'needs' && attnCount ? `${tab.label} (${attnCount})` : tab.label">
        <span class="pk-tab-pill" aria-hidden="true"></span>
        <Icon :name="tab.icon" />
        <span class="pk-tab-label">{{ tab.label }}</span>
        <!-- the badge counts what waits on a DECISION; unread notices are a dot (a count of notices would turn it into noise) -->
        <span v-if="tab.id === 'needs' && attnCount" class="pk-bell-badge pk-badge-attn" data-testid="pk-attn-badge">{{ attnCount > 9 ? '9+' : attnCount }}</span>
        <span v-else-if="tab.id === 'needs' && alertCount" class="pk-tab-dot" data-testid="pk-notice-dot" aria-hidden="true"></span>
      </router-link>
    </nav>

    <!-- biometric app-lock overlay -->
    <transition name="pk-lock">
      <!-- Not on the approve-sign-in screen: that device may have no session at all (the lock is
           protecting nothing), and the approval itself already demands a verified fingerprint —
           gating it behind the lock asked for TWO prompts for one intent. -->
      <div v-if="lock.locked.value && route.name !== 'pocket-approve-login'"
           class="pk-lockscreen" role="dialog" aria-modal="true" :aria-label="t('pocket.shell.lockedAria', 'Locked')">
        <div class="pk-lock-ring"><Icon name="mdi:fingerprint" /></div>
        <h2 class="pk-lock-title">{{ registryName }}</h2>
        <p class="pk-lock-sub">{{ t('pocket.shell.lockedSub', 'Pocket is locked') }}</p>
        <button class="pk-lock-btn" :disabled="lock.busy.value" @click="doUnlock">
          <Icon name="mdi:fingerprint" /> {{ lock.busy.value ? t('pocket.shell.verifying', 'Verifying…') : t('pocket.shell.unlock', 'Unlock with biometrics') }}
        </button>
        <p v-if="unlockErr" class="pk-lock-err">{{ unlockErr }}</p>
      </div>
    </transition>

    <!-- guided-tour overlay — Pocket has its own shell, so the DashboardLayout mount never covers /pocket/* -->
    <GuidedTour />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, nextTick, onMounted, onUnmounted, defineAsyncComponent, provide } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '@/components/Icon.vue'
import ProtocolMark from '@/components/ProtocolMark.vue'
import { apiClient } from '@/services/api/client'
import { usePocketLock, maybeUnsealDeviceKeyVault } from '@/composables/usePocketLock'
import { useAlive } from '@/composables/useAlive'
import { usePocketAgent } from '@/composables/usePocketAgent'
import { useNotificationStore } from '@/stores/notifications'
import BridgeAttention from '@/components/bridge/BridgeAttention.vue'
import ErrorBoundary from '@/components/common/ErrorBoundary.vue'
import { useLedgerStream } from '@/composables/useLedgerStream'
import { usePocketMenu } from '@/composables/usePocketMenu'
import { POCKET_PAGE_HOMES } from '@/services/pocket/pocketHomes'
import { moduleOf, type ModuleId } from '@/services/pocket/pocketMenu'
import PocketSenate from './PocketSenate.vue'
import PocketAgentSheet from './PocketAgentSheet.vue'
import { useUIStore } from '@/stores/ui'
import { useAuthStore } from '@/stores/auth'
import GuidedTour from '@/views/Tutorials/guided/GuidedTour.vue'
import { useGuidedTourStore } from '@/views/Tutorials/guided/tourStore'
import { useI18n } from '@/composables/useI18n'

const { t } = useI18n()
const route = useRoute()
const registryName = ref('TheProtocol')
const ironkeyMode = ref('')
const lock = usePocketLock()
const unlockErr = ref('')
// unread notices: a dot on the Needs you tab, never a count (the badge counts decisions)
const alertCount = ref(0)
lock.arm()

/* ── §POCKETBRIDGE #PK11/#PK13/#PK17 — the command queue + its doors ── */
const router = useRouter()
const notif = useNotificationStore()
const auth = useAuthStore()
const { restoreActing, credAgents } = usePocketAgent()

/* §POCKETCREDS — the global agent sheet + the header's acting line. The name
   resolves store-first, vault-second: the auth store knows WHO is acting, the
   vault usually knows what they are CALLED. */
const agentSheetOpen = ref(false)
const agentSheetTab = ref<'switch' | 'import' | 'adopt'>('switch')
// §PHONESTART (2026-09-02) — THE quick-create modal (DashboardLayout mounts the same one),
// so Pocket's create doors (`uiStore.openQuickAgentModal()`) open something on a phone.
const uiStore = useUIStore()
const QuickAgentModal = defineAsyncComponent(() => import('@/components/common/QuickAgentModal.vue'))
const actingName = computed<string>(() => {
  const act = (auth as any).activeAgent
  if (!act?.did) return ''
  if (act.name) return String(act.name)
  const hit = credAgents.value.find(a => a.did === act.did)
  return hit?.name || `${String(act.did).slice(0, 18)}…`
})
function onAgentSwitched() { agentSheetOpen.value = false }
// §FESUITE (V0578): null until NEEDS YOU has answered (its count is null while it loads and when every read failed); the
// shell read that null as 0 and cleared the installed app's icon badge on it: "nothing needs you" said by the phone
const attnCount = ref<number | null>(null)
const workOpen = ref(false)
const workEver = ref(false)          // mount-once latch: keeps WORK's tab state across opens
const senateOpen = ref(false)
const BridgeWorkView = defineAsyncComponent(() => import('@/components/bridge/BridgeWorkView.vue'))

/* §POCKETBRIDGE #PK19 — ONE live wire (S9): the SHELL owns setMineDids, the
   §LITEBRIDGE lesson verbatim (the stage owned it once; with no stage, MINE
   read empty forever on a healthy machine). The slim /agent-dids read is the
   §BRIDGE R1 endpoint: identity only, whole fleet, one request. */
const stream = useLedgerStream()
async function loadMineDids(): Promise<void> {
  try {
    const res = await apiClient.get('/developers/me/agent-dids')
    const dids = Array.isArray(res.data?.dids) ? res.data.dids.map((d: any) => String(d)) : []
    if (dids.length) stream.setMineDids(dids)
  } catch { /* MINE stays unset — live views still count everything, honestly unmarked */ }
}

/* #PK25 — offline honesty: the cached shell may boot with no network; a page
   that looks normal while silently failing every fetch is a lie of omission. */
const online = ref(typeof navigator === 'undefined' ? true : navigator.onLine)
// V0672 72-PK1: when the network returns and the agents' read FAILED (it did not answer: agentFetchFailed), read it again, and the list that
// lands is picked up by the watcher below. A real "you have no agents" answer is not a failure and is not read again.
const onNet = () => {
  online.value = true
  const a = auth as any
  if (a.isAuthenticated && !a.activeAgent?.did && a.agentFetchFailed) void a.fetchAvailableAgents?.({ force: true })
}
const offNet = () => { online.value = false }
// §POCKETBRIDGE5 A' — the modal opens ONTO the lane (and row) the attention
// row named; a bare open keeps the default tab.
const workLane = ref<'contracts' | 'guild' | 'disputes' | undefined>(undefined)
const workId = ref<string | undefined>(undefined)
// Every openWork bumps this: a deep link naming the SAME record while the
// modal is already open would otherwise be invisible to the modal (identical
// prop values fire no watcher) — and the record may have changed under it.
const workSeq = ref(0)
const workAgainst = ref<string | undefined>(undefined)   // V0690 90-RM: the other side of the thread /dispute was typed in
function openWork(tab?: 'contracts' | 'guild' | 'disputes', id?: string, against?: string) {
  workLane.value = tab; workId.value = id; workAgainst.value = against; workSeq.value++
  workEver.value = true; workOpen.value = true
}
function onAttnLane(lane: string, ref?: string) {
  if (lane === 'senate') { senateOpen.value = true }
  // §POCKETBRIDGE2 W5.3 — a guild row lands on ITS order, not just the tab.
  else if (lane === 'guild') { router.push(ref ? { path: '/pocket/payments', query: { order: ref } } : '/pocket/payments').catch(() => {}) }
  else if (lane === 'staking') { router.push({ path: '/pocket/home', query: { sheet: 'stake' } }).catch(() => {}) }
  // Anything else has no pocket door yet — the queue's own rows are the truth.
}

/* Deep links: a push lands on ?attention=1 (#PK14), Home's VOTE door on
   ?sheet=senate. Query-only navigation never remounts — watch, don't mount
   (§NOTIFLOG). Cleaned after handling so reloads do not re-open. */
watch(() => route.query, (q) => {
  let dirty = false
  const clean: Record<string, any> = { ...q }
  if (q.attention === '1') { delete clean.attention; dirty = true; if (!route.path.startsWith('/pocket/needs-you')) router.push('/pocket/needs-you').catch(() => {}) }
  if (q.sheet === 'senate') { senateOpen.value = true; delete clean.sheet; dirty = true }
  // §POCKETCREDS — ?sheet=agent(&tab=import|adopt) opens the global agent
  // sheet on the named lane (More's credential rows arrive this way).
  else if (q.sheet === 'agent') {
    agentSheetTab.value = q.tab === 'import' || q.tab === 'adopt' ? q.tab : 'switch'
    agentSheetOpen.value = true
    delete clean.sheet; delete clean.tab; dirty = true
  }
  // §POCKETBRIDGE5 — ?dispute=<id> lands ON that dispute in the WORK modal;
  // ?work=<lane> opens the modal on a lane (the Earn disputed-order door).
  if (q.dispute) { openWork('disputes', String(q.dispute)); delete clean.dispute; dirty = true }
  else if (q.work === 'disputes' || q.work === 'contracts' || q.work === 'guild') {
    openWork(q.work as any, undefined, q.work === 'disputes' && q.against ? String(q.against) : undefined)
    delete clean.work; delete clean.against; dirty = true
  }
  if (dirty) router.replace({ query: clean }).catch(() => {})
}, { immediate: true, deep: true })
async function doUnlock() { unlockErr.value = ''; const ok = await lock.unlock(); if (!ok) unlockErr.value = t('pocket.shell.unlockFailed', 'Verification failed or cancelled. Try again.') }

// V0685 85-PM: the tab bar is the person's choice (Basic: Home, Needs you, Chat, Menu), read from ONE list of modules. Computed, not
// a const: the bar must re-label when the locale changes.
const menu = usePocketMenu()
const tabs = computed(() => menu.bar.value.map((m) => ({
  id: m.id, path: m.path, icon: m.icon, label: t(m.labelKey, m.label),
})))
// Which tab a page belongs to: its module's, when that module is on the bar; a place that is in the Menu's list lights Menu (the way
// there); Settings and Customize are Menu's own pages; the Assistant and a sign-in approval belong to no tab.
const onNeedsYou = computed(() => route.path.startsWith('/pocket/needs-you'))
const activeTab = computed<ModuleId | ''>(() => {
  const home = POCKET_PAGE_HOMES[String(route.name || '')]
  if (!home || home === 'assistant' || home === 'address') return ''
  if (home === 'settings' || home === 'help' || home === 'menu') return 'menu'
  if (tabs.value.some((x) => x.id === home)) return home as ModuleId
  return moduleOf(home)?.place ? 'menu' : ''
})
// the Needs you page reports its own count (its copy of the queue is the one running while it is open)
provide('pocketAttnCount', attnCount)
provide('pocketShellDoors', { openWork: (tab?: 'contracts' | 'guild' | 'disputes', id?: string) => openWork(tab, id), openLane: (lane: string, ref?: string) => onAttnLane(lane, ref) })

// the note after the update, once: only for someone who has been in Pocket before (a first visit has no "before")
// V0685 85-PM3: decided when the shell is made (a read of storage, no wait), so the note is in the first layout and the pages under it measure
// themselves with it there, instead of a note that arrives after them
function introDue(): boolean { try { return !!localStorage.getItem('pk_tour_done') && !localStorage.getItem('pk_menu_intro_v1') } catch { return false } }
const introOpen = ref(introDue())
function dismissIntro() { introOpen.value = false; try { localStorage.setItem('pk_menu_intro_v1', '1') } catch { /* it may show again */ } }
// the pages under the note measure their room from where they sit (the chat thread is the viewport less its top): the note arriving or going
// moves them, so they are asked to measure again the way a window resize asks
watch(() => [introOpen.value, menu.repairNote.value], () => { void nextTick().then(() => { try { window.dispatchEvent(new Event('resize')) } catch { /* noop */ } }) })

// §FESUITE (the leave sweep): the shell's network listeners went on after its first reads and never came off; a shell
// left during those reads starts nothing when they land, and one that unmounts takes its listeners with it
const alive = useAlive()
onMounted(async () => {
  // Registry identity + IRONKEY posture — best-effort, never blocks the shell.
  try {
    const r = await fetch('/.well-known/registry-card.json')
    if (r.ok) {
      const data = await r.json()
      registryName.value = data?.identity?.display_name || data?.identity?.name || 'TheProtocol'
    }
  } catch { /* keep default */ }
  // §FESUITE: the shell also frames a PUBLIC page (approve-login, opened on a device with no session): there the
  // member's questions (the IRONKEY badge, the fleet's DIDs) have no one to answer them and came back 401.
  if (auth.isAuthenticated) {
    try {
      const { data } = await apiClient.get('/agents/authz/catalog')
      ironkeyMode.value = data?.mode || ''
    } catch { /* badge hidden */ }
  }
  if (!alive()) return
  window.addEventListener('online', onNet)
  window.addEventListener('offline', offNet)
  if (auth.isAuthenticated) { void loadMineDids(); void menu.load() }
  // #PK32 — device-key vaults open without a prompt (the lock still gates the
  // UI); PRF vaults open inside the unlock ceremony itself.
  void maybeUnsealDeviceKeyVault()
  // #PK11 — make SOME agent the acting one so the command queue can read the
  // agent-scoped rails on arrival. Failure = the queue states its blind spot.
  void restoreActing()
  // unread-alerts badge — via the notifications STORE now, one fetch that also
  // feeds the command queue's unread row (the bridge reads the same store).
  try {
    await (notif as any).fetchUnread?.()
    alertCount.value = Number((notif as any).unreadCount || 0)
  } catch { /* badge hidden */ }
  if (!alive()) return

  // First Pocket visit → run the walkthrough once, ever. Replay lives in Menu → App tour.
  // Flag is set the moment we fire (skip counts as seen); never fires over the lock screen.
  //
  // §OPGUIDE-7 — MUST NOT fire while a tour is already running. The pocket tour's own
  // second step routes to /pocket/home, which mounts this shell; the auto-start then
  // restarted the very tour that was mid-flight (observed: 3/13 → 1/13), so it could
  // never reach the trade/earn/agents/approvals/more steps. It also hijacked any other
  // tour that happened to route through Pocket. Checked twice — once now and again
  // inside the timeout, because 700ms is plenty of time for a tour to start.
  try {
    const gt = useGuidedTourStore()
    if (!localStorage.getItem('pk_tour_done') && !lock.locked.value && !gt.isActive) {
      localStorage.setItem('pk_tour_done', '1')
      localStorage.setItem('pk_menu_intro_v1', '1')   // a first visit has no "before": the note about the menu is for people who knew the old one
      setTimeout(() => { if (!gt.isActive) gt.start('pocket') }, 700)
    }
  } catch { /* storage unavailable — skip auto-start */ }
})
// V0672 72-PK1 (V0671's console proof: "No acting agent" kept after a 502 burst): the shell asked for the acting agent ONCE, at mount. When the
// agents' list is read inside a failure burst it is empty then, and the auth store's own retry fills it later with nothing here listening. When the
// agents the member can act as change while no agent is acting, ask again (once per change; a refusal to choose, several agents and none saved, stays
// a refusal: the list did not change again).
watch(() => credAgents.value.map(a => a.did).join('|'), (now) => {
  if (!now || !alive()) return
  const a = auth as any
  if (a.isAuthenticated && !a.activeAgent?.did) void restoreActing()
})
onUnmounted(() => {
  window.removeEventListener('online', onNet)
  window.removeEventListener('offline', offNet)
})

// §POCKETBRIDGE4 WS-H — the NEEDS-YOU count on the installed app's icon.
// Badging is a silent nicety: feature-detected, never throws, and a 0 clears.
watch(attnCount, (n) => {
  if (n === null) return   // unanswered: the icon keeps what it last showed, never a cleared "nothing needs you"
  try {
    const nav: any = navigator
    if (typeof nav.setAppBadge !== 'function') return
    if (n > 0) nav.setAppBadge(n).catch(() => {})
    else nav.clearAppBadge?.().catch(() => {})
  } catch { /* unsupported browser */ }
}, { immediate: true })

</script>

<style scoped>
.pk-shell { min-height: 100dvh; display: flex; flex-direction: column; background: #06080c; color: #e6edf3;
  position: relative; isolation: isolate; }
/* ambient glow field — fixed, GPU-cheap, behind everything */
.pk-ambient { position: fixed; inset: 0; z-index: -1; pointer-events: none;
  background:
    radial-gradient(60rem 34rem at 85% -8%, rgba(0,212,255,0.075), transparent 62%),
    radial-gradient(46rem 30rem at -18% 32%, rgba(99,102,241,0.055), transparent 60%),
    radial-gradient(40rem 30rem at 55% 118%, rgba(16,185,129,0.045), transparent 62%); }

.pk-top { display: flex; align-items: center; justify-content: space-between; gap: 0.75rem; padding: 0.7rem 1rem;
  padding-top: calc(0.7rem + env(safe-area-inset-top, 0px));
  border-bottom: 1px solid rgba(255,255,255,0.06); background: rgba(9,12,17,0.86); backdrop-filter: blur(12px);
  position: sticky; top: 0; z-index: 20; }
.pk-brand { display: flex; align-items: center; gap: 0.5rem; font-weight: 600; font-size: 0.92rem;
  letter-spacing: 0.02em; min-width: 0; flex: 1 1 auto;
  /* §POCKETCREDS — the brand is a BUTTON now (the agent-sheet door); the
     resets keep it looking exactly like the label it always was. */
  background: none; border: none; color: inherit; padding: 0; text-align: left;
  cursor: pointer; -webkit-tap-highlight-color: transparent; min-height: 44px; }
.pk-brand-col { display: flex; flex-direction: column; gap: 0.08rem; min-width: 0; }
.pk-brand-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pk-acting { display: flex; align-items: center; gap: 0.2rem; font-size: 0.64rem; font-weight: 500;
  color: rgba(230,237,243,0.55); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; letter-spacing: 0.01em; }
.pk-acting strong { color: var(--nc-primary, #00d4ff); font-weight: 700; overflow: hidden; text-overflow: ellipsis; }
.pk-acting-text { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pk-acting-chev { flex: 0 0 auto; opacity: 0.6; }
.pk-acting :deep(svg) { width: 0.8rem; height: 0.8rem; }
/* §OURCHAT polish — the mark leads the identity corner. `flex: 0 0 auto` so a
   long registry name ellipsises the NAME and never squeezes the brand; the
   negative right margin tightens it against the dot so the two read as one
   identity cluster rather than as two separate widgets. */
.pk-mark { flex: 0 0 auto; margin-right: -0.12rem; }
.pk-dot.enforce { background: #22c55e; box-shadow: 0 0 7px rgba(34,197,94,0.55); }
.pk-dot { width: 9px; height: 9px; border-radius: 50%; background: var(--nc-primary, #00d4ff);
  box-shadow: 0 0 10px var(--nc-primary, #00d4ff); flex: 0 0 auto;
  animation: pk-pulse 3.2s ease-in-out infinite; }
.pk-top-right { flex: 0 0 auto; display: flex; align-items: center; gap: 0.45rem; }
.pk-assist { display: inline-flex; align-items: center; gap: 0.4rem; background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.1); border-radius: 10px;
  min-height: 44px; padding: 0 0.75rem; color: rgba(230,237,243,0.85); font-size: 0.78rem; font-weight: 600; text-decoration: none; cursor: pointer;
  -webkit-tap-highlight-color: transparent; }
.pk-assist :deep(svg) { width: 1.05rem; height: 1.05rem; }
/* the word beside the icon: it gives way on a very narrow screen, the icon and the aria-label stay */
.pk-assist-label { white-space: nowrap; }
@media (max-width: 340px) { .pk-assist-label { display: none; } }
.pk-intro { flex: 0 0 auto; margin: 0.2rem 0.8rem 0.4rem; padding: 0.6rem 0.75rem; display: flex; align-items: center; gap: 0.6rem; font-size: 0.78rem; line-height: 1.35;
  background: #0a1b24; border: 1px solid rgba(0,212,255,0.32); border-radius: 12px; color: #e6edf3; }
.pk-intro span { flex: 1 1 auto; }
.pk-intro-ok { flex: 0 0 auto; min-height: 44px; padding: 0 0.8rem; border-radius: 10px; border: 1px solid rgba(255,255,255,0.18); background: rgba(255,255,255,0.08); color: #e6edf3; font-weight: 700; font-size: 0.76rem; cursor: pointer; }
.pk-tab-dot { position: absolute; top: 7px; left: calc(50% + 8px); width: 9px; height: 9px; border-radius: 50%; background: var(--nc-primary, #00d4ff); box-shadow: 0 0 0 2px rgba(9,12,17,0.92); }
.pk-tab-btn .pk-bell-badge { top: 4px; left: calc(50% + 6px); right: auto; }
.pk-bell-badge { position: absolute; top: -5px; right: -5px; min-width: 15px; height: 15px; border-radius: 8px; padding: 0 3px;
  background: #ff6b6b; color: #fff; font-size: 0.56rem; font-weight: 800; display: grid; place-items: center; line-height: 1; }
.pk-secure { display: inline-flex; align-items: center; gap: 0.3rem; font-size: 0.64rem; font-weight: 700; letter-spacing: 0.08em;
  color: #34d399; background: rgba(16,185,129,0.12); border: 1px solid rgba(16,185,129,0.3); border-radius: 7px; padding: 0.24rem 0.5rem;
  white-space: nowrap; }
.pk-secure :deep(svg) { width: 0.85rem; height: 0.85rem; }

.pk-main { flex: 1 1 auto; overflow-y: auto; -webkit-overflow-scrolling: touch;
  padding-bottom: calc(5.2rem + env(safe-area-inset-bottom, 0px)); }

.pk-bar { position: fixed; left: 0; right: 0; bottom: 0; z-index: 30; display: flex;
  background: rgba(9,12,17,0.92); backdrop-filter: blur(16px) saturate(1.3);
  border-top: 1px solid rgba(255,255,255,0.08);
  box-shadow: 0 -12px 32px rgba(0,0,0,0.35);
  padding: 0.3rem 0.4rem; padding-bottom: calc(0.3rem + env(safe-area-inset-bottom, 0px)); }
/* §FESUITE: an inactive tab's label was 42% white, 3.64:1 on the bar (AA asks 4.5:1); 55% is about 5.3:1 */
.pk-tab-btn { position: relative; flex: 1 1 0; min-width: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 0.16rem;
  padding: 0.55rem 0.1rem 0.25rem; min-height: 56px; text-decoration: none; color: rgba(230,237,243,0.55);
  font-size: 0.58rem; letter-spacing: 0.01em; border-radius: 14px;
  transition: color 0.18s ease, transform 0.12s ease; -webkit-tap-highlight-color: transparent; }
.pk-tab-btn:active { transform: scale(0.94); }
.pk-tab-btn :deep(svg) { width: 1.3rem; height: 1.3rem; flex: 0 0 auto; transition: transform 0.2s cubic-bezier(0.34, 1.56, 0.64, 1); }
.pk-tab-label { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pk-tab-pill { position: absolute; inset: 4px 3px; border-radius: 12px; opacity: 0;
  background: linear-gradient(180deg, rgba(0,212,255,0.13), rgba(0,212,255,0.05));
  border: 1px solid rgba(0,212,255,0.22); transition: opacity 0.2s ease; }
.pk-tab-btn.active { color: var(--nc-primary, #00d4ff); }
.pk-tab-btn.active .pk-tab-pill { opacity: 1; }
.pk-tab-btn.active :deep(svg) { filter: drop-shadow(0 0 7px rgba(0,212,255,0.55)); }
.pk-tab-label { position: relative; }
.pk-tab-btn.active .pk-tab-label { font-weight: 700; }

.pk-tab-enter-active { transition: opacity 0.18s ease, transform 0.18s ease; }
.pk-tab-leave-active { transition: opacity 0.12s ease; position: absolute; inset: 0; }
.pk-tab-enter-from { opacity: 0; transform: translateY(6px); }
.pk-tab-leave-to { opacity: 0; }

/* lock screen */
.pk-lockscreen { position: fixed; inset: 0; z-index: 100; display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 0.5rem; padding: 2rem; text-align: center;
  background: radial-gradient(40rem 30rem at 50% 30%, rgba(0,212,255,0.08), transparent 60%), rgba(6,8,12,0.98); backdrop-filter: blur(6px); }
.pk-lock-ring { width: 5rem; height: 5rem; border-radius: 50%; display: grid; place-items: center; margin-bottom: 0.5rem;
  background: rgba(0,212,255,0.07); border: 1px solid rgba(0,212,255,0.25); color: var(--nc-primary, #00d4ff);
  box-shadow: 0 0 30px -6px rgba(0,212,255,0.35); animation: pk-lock-breathe 3s ease-in-out infinite; }
.pk-lock-ring :deep(svg) { width: 2.6rem; height: 2.6rem; }
.pk-lock-title { font-size: 1.05rem; margin: 0; }
.pk-lock-sub { font-size: 0.82rem; opacity: 0.55; margin: 0 0 1rem; }
.pk-lock-btn { display: inline-flex; align-items: center; gap: 0.5rem; background: linear-gradient(160deg, rgba(0,212,255,0.18), rgba(0,212,255,0.06));
  border: 1px solid rgba(0,212,255,0.35); border-radius: 14px; padding: 0.85rem 1.4rem; color: #e6edf3; font-size: 0.92rem; font-weight: 600;
  cursor: pointer; min-height: 48px; -webkit-tap-highlight-color: transparent; transition: transform 0.12s; }
.pk-lock-btn:active { transform: scale(0.96); }
.pk-lock-btn :deep(svg) { width: 1.2rem; height: 1.2rem; color: var(--nc-primary, #00d4ff); }
.pk-lock-err { font-size: 0.78rem; color: #ff8a8a; margin: 0.6rem 0 0; }
.pk-lock-enter-active, .pk-lock-leave-active { transition: opacity 0.2s ease; }
.pk-lock-enter-from, .pk-lock-leave-to { opacity: 0; }
@keyframes pk-lock-breathe { 0%, 100% { box-shadow: 0 0 30px -6px rgba(0,212,255,0.35); } 50% { box-shadow: 0 0 44px -4px rgba(0,212,255,0.55); } }
@keyframes pk-pulse { 0%, 100% { box-shadow: 0 0 10px var(--nc-primary, #00d4ff); }
  50% { box-shadow: 0 0 3px var(--nc-primary, #00d4ff); } }
/* §POCKETBRIDGE #PK9/#PK11 — NEEDS YOU, thumb-sized. BridgeAttention renders
   in-tree (no Teleport), so scoped :deep reaches it: bottom-sheet posture,
   44px rows, safe-area. The desktop keeps its own compact sizing. */
.pk-badge-attn { background: #f6c453; color: #1a1205; }
.pk-offline { position: sticky; top: 0; z-index: 25; text-align: center; font-size: 0.72rem; font-weight: 600;
  color: #ffd9a0; background: rgba(224,166,63,0.14); border-bottom: 1px solid rgba(224,166,63,0.35);
  padding: 0.35rem 0.8rem; }
.pk-shell :deep(.bat-wrap) { padding: 0; align-items: flex-end; z-index: 95; }
.pk-shell :deep(.bat) { width: 100%; max-width: 560px; max-height: 86dvh;
  border-radius: 22px 22px 0 0; border-bottom: none;
  padding-bottom: env(safe-area-inset-bottom, 0px); background: #0c0f15; }
.pk-shell :deep(.bat-hdr) { padding: 0.85rem 1rem; }
.pk-shell :deep(.bat-title) { font-size: 0.8rem; }
.pk-shell :deep(.bat-x) { min-width: 44px; min-height: 44px; font-size: 1.3rem; }
.pk-shell :deep(.bat-body) { padding: 0.7rem 0.9rem 1rem; gap: 0.45rem; }
.pk-shell :deep(.bat-row) { min-height: 44px; font-size: 0.82rem; border-radius: 12px; padding: 0.6rem 0.7rem; }
.pk-shell :deep(.bat-note), .pk-shell :deep(.bat-clear), .pk-shell :deep(.bat-blind) { font-size: 0.78rem; }

@media (prefers-reduced-motion: reduce) {
  .pk-tab-enter-active, .pk-tab-leave-active, .pk-tab-btn, .pk-tab-btn :deep(svg), .pk-tab-pill { transition: none; }
  .pk-dot, .pk-lock-ring { animation: none; }
}


/* V0663 (the browser pass, seq 3591): in a short window the bar sat over the OurChat composer (a keyboard is open there). It leaves
   while the composer has the focus and is back the moment it loses it. */
@media (max-height: 560px) {
  .pk-shell:has(.ost-input:focus) .pk-bar { display: none; }
}
</style>
