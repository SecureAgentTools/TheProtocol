<!--
  POCKET · Menu (V0685 85-PM, design section 5). What was "More": a search that finds every capability, GO TO (the places that are not on
  the tab bar, with Customize beside the heading), HELP (contact support, the app tour), APP (Settings, the full console) and Sign out.
  A place on the bar leaves GO TO and returns when it leaves the bar, so every place has exactly one home. Eleven rows at most in Basic.
-->
<template>
  <div class="pm-wrap" data-testid="pocket-menu">
    <h1 class="pm-title">{{ t('pocket.tabs.menu', 'Menu') }}</h1>

    <label class="pmn-search">
      <Icon name="mdi:magnify" />
      <input v-model="query" type="search" class="pmn-input" data-testid="pmn-search" enterkeyhint="search" autocomplete="off" spellcheck="false"
             :placeholder="t('pocket.menu.search', 'Search everything')" :aria-label="t('pocket.menu.search', 'Search everything')" />
    </label>

    <section v-if="query.trim()" class="pm-group" data-testid="pmn-results" role="list">
      <router-link v-for="r in results" :key="r.cap.id" :to="r.cap.to" class="pm-item" role="listitem" :data-testid="'pmn-result-' + r.cap.id"
                   @click="clickResult(r.cap)">
        <span class="pmn-col"><span>{{ r.label }}</span><small>{{ r.where }}</small></span>
        <Icon name="mdi:chevron-right" class="pm-chev" />
      </router-link>
      <p v-if="!results.length" class="pmn-none" data-testid="pmn-none">{{ t('pocket.menu.noResults', 'Nothing found. Try another word.') }}</p>
    </section>

    <template v-else>
      <div class="pmn-head">
        <p class="pm-sect">{{ t('pocket.menu.goTo', 'Go to') }}</p>
        <router-link to="/pocket/customize" class="pmn-custom" data-testid="pmn-customize">{{ t('pocket.menu.customize', 'Customize') }}</router-link>
      </div>
      <section class="pm-group" data-testid="pmn-goto">
        <router-link v-for="m in goTo" :key="m.id" :to="m.path" class="pm-item" :data-testid="'pmn-go-' + m.id">
          <Icon :name="m.icon" />
          <span>{{ t(m.menuLabelKey || m.labelKey, m.menuLabel || m.label) }}</span>
          <span v-if="m.detail" class="pm-val">{{ t(m.detailKey || '', m.detail) }}</span>
          <Icon name="mdi:chevron-right" class="pm-chev" />
        </router-link>
      </section>

      <p class="pm-sect">{{ t('pocket.menu.help', 'Help') }}</p>
      <section class="pm-group">
        <!-- §OURSTATE-7 D — support, as a thread. Filing here files a real
             ticket on the support rail and then lands you in its conversation;
             the reply arrives where you already read, not in a settings tab. -->
        <div class="pm-item" data-testid="pm-support" role="button" tabindex="0" :aria-expanded="supportOpen" @click="supportOpen = !supportOpen" @keydown.enter="supportOpen = !supportOpen">
          <Icon name="mdi:lifebuoy" /><span>{{ t('pocket.more.support', 'Contact support') }}</span>
          <span class="pm-val">{{ t('pocket.more.supportVal', 'opens a thread — replies land in Chat') }}</span>
          <Icon name="mdi:chevron-right" class="pm-chev" :class="{ open: supportOpen }" />
        </div>
        <div v-if="supportOpen" class="pm-awaybox" data-testid="pm-support-box">
          <input v-model="supportSubject" class="pm-awayinput" data-testid="pm-support-subject"
                 maxlength="200" :placeholder="t('pocket.more.supportSubject', 'Subject')" />
          <textarea v-model="supportBody" class="pm-awayinput" data-testid="pm-support-body"
                    rows="3" maxlength="4000"
                    :placeholder="t('pocket.more.supportBody', 'What happened?')"></textarea>
          <button class="pm-handlebtn" data-testid="pm-support-send"
                  :disabled="supportBusy || !supportSubject.trim() || !supportBody.trim()"
                  @click.stop="fileTicket">{{ t('pocket.more.supportSend', 'Open a ticket') }}</button>
          <p v-if="supportMsg" class="pm-inline-msg" data-testid="pm-support-msg">{{ supportMsg }}</p>
        </div>
        <button class="pm-item" data-tour="pk-more-tour" data-testid="pmn-tour" @click="startTour">
          <Icon name="mdi:map-marker-path" /><span>{{ t('pocket.more.tour', 'App tour') }}</span>
          <span class="pm-val">{{ t('pocket.more.tourVal', 'replay the walkthrough') }}</span>
          <Icon name="mdi:chevron-right" class="pm-chev" />
        </button>
      </section>

      <p class="pm-sect">{{ t('pocket.menu.app', 'App') }}</p>
      <section class="pm-group">
        <router-link to="/pocket/settings" class="pm-item" data-testid="pmn-settings">
          <Icon name="mdi:cog" /><span>{{ t('pocket.settings.title', 'Settings') }}</span>
          <span class="pm-val">{{ t('pocket.menu.settingsVal', 'device, security') }}</span>
          <Icon name="mdi:chevron-right" class="pm-chev" />
        </router-link>
        <!-- "Full console" is today's "Advanced mode" (so "advanced" no longer means two things); it opens the desktop layout, and says so -->
        <a class="pm-item pm-adv" href="#/mission-control" data-tour="pk-more-adv" data-testid="pmn-console" @click="setAdvanced">
          <Icon name="mdi:view-grid" /><span>{{ t('pocket.menu.fullConsole', 'Full console') }}</span>
          <span class="pm-val">{{ t('pocket.menu.fullConsoleVal', 'desktop layout') }}</span>
          <Icon name="mdi:chevron-right" class="pm-chev" />
        </a>
      </section>

      <section class="pm-group">
        <button class="pm-item pm-out" data-testid="pmn-signout" @click="signOut">
          <Icon name="mdi:logout" /><span>{{ t('pocket.more.signOut', 'Sign out') }}</span>
          <span class="pm-val">{{ tp('pocket.menu.signedInAs', 'signed in as {who}', { who: userLabel }) }}</span>
        </button>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '@/components/Icon.vue'
import { apiClient } from '@/services/api/client'
import { useAuthStore } from '@/stores/auth'
import { rememberUiMode } from '@/services/uiMode'
import { useGuidedTourStore } from '@/views/Tutorials/guided/tourStore'
import { useI18n } from '@/composables/useI18n'
import { messageOf } from '@/utils/httpError'
import { usePocketMenu } from '@/composables/usePocketMenu'
import { CAPABILITIES, searchCapabilities, type Capability } from '@/services/pocket/pocketHomes'

const { t, tp } = useI18n()
const router = useRouter()
const route = useRoute()
const auth = useAuthStore()
const menu = usePocketMenu()
const goTo = menu.goTo

/* ── search: every capability, opened at its home ─────────────────────────── */
const query = ref('')
// the registry may not offer the desk: a result for it would open nothing
const listed = computed<Capability[]>(() => CAPABILITIES.filter((c) => c.home !== 'desk' || menu.offered.value.desk))
const labelled = computed(() => listed.value.map((c) => ({
  cap: c,
  label: t(`pocket.menu.cap.${c.id}`, c.label),
  where: t(`pocket.menu.where.${c.id}`, c.where),
  // V0685 85-PM2: the search words in the person's language; the English words always match too (a bundle without the key adds nothing)
  words: t(`pocket.menu.words.${c.id}`, ''),
})))
const results = computed(() => searchCapabilities(query.value, labelled.value.map((x) => ({ label: x.label, words: `${x.cap.label} ${x.cap.words} ${x.words}` }))).map((i) => labelled.value[i]))
function clickResult(cap: Capability) {
  // the full console is the one result that leaves Pocket: it records the mode the way its row does
  if (cap.id === 'console') setAdvanced()
}
function setAdvanced() { rememberUiMode('advanced') }

/* ── §OURSTATE-7 D — file a support ticket, land in its thread ───────────── */
const supportOpen = ref(route.query.help === 'support')
const supportSubject = ref('')
const supportBody = ref('')
const supportBusy = ref(false)
const supportMsg = ref('')

async function fileTicket() {
  if (supportBusy.value) return
  supportBusy.value = true
  supportMsg.value = ''
  try {
    const r = await apiClient.post('/chat/support/open', {
      subject: supportSubject.value.trim(), message: supportBody.value.trim() })
    supportSubject.value = ''; supportBody.value = ''
    const cid = r.data?.conversation_id
    if (cid) {
      supportOpen.value = false
      router.push(`/pocket/ourchat/${cid}`).catch(() => {})
    } else {
      // The TICKET exists — say what did happen, not what did not. Its thread
      // catches up on the next message.
      supportMsg.value = r.data?.note || t('pocket.more.supportFiled',
        'Ticket filed. Its thread will appear shortly.')
    }
  } catch (e: any) {
    supportMsg.value = messageOf(e?.response?.data, e?.detail || String(e))
  } finally { supportBusy.value = false }
}

const userLabel = computed(() => (auth as any).user?.name || (auth as any).user?.email || t('pocket.more.authenticated', 'authenticated'))
function startTour() { useGuidedTourStore().start('pocket') }
async function signOut() { try { await (auth as any).logout() } catch {} router.push('/login').catch(() => { window.location.hash = '#/login' }) }

onMounted(() => { void menu.load() })
</script>

<style scoped>
.pm-wrap { max-width: 560px; margin: 0 auto; padding: 1rem; box-sizing: border-box; display: flex; flex-direction: column; gap: 0.8rem; }
.pm-title { font-size: 1.15rem; margin: 0; }
.pm-sect { margin: 0.4rem 0 -0.4rem 0.3rem; font-size: 0.66rem; font-weight: 800; letter-spacing: 0.08em; text-transform: uppercase; opacity: 0.6; }
.pmn-head { display: flex; align-items: center; justify-content: space-between; }
.pmn-head .pm-sect { margin-bottom: 0; }
.pmn-custom { min-height: 44px; display: inline-flex; align-items: center; padding: 0 0.3rem; color: var(--nc-primary, #00d4ff); font-size: 0.8rem; font-weight: 700; text-decoration: none; }
.pmn-search { display: flex; align-items: center; gap: 0.5rem; min-height: 48px; padding: 0 0.8rem; border-radius: 14px; background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.1); }
.pmn-search :deep(svg) { width: 1.1rem; height: 1.1rem; opacity: 0.6; flex: 0 0 auto; }
/* the console's own input rule is !important (a dark fill and a border on every input): this one sits inside the search box, which draws them */
.pmn-input:focus { box-shadow: none !important; }
.pmn-input { flex: 1 1 auto; min-width: 0; min-height: 44px; background: none; background-color: transparent !important; border: none; border-color: transparent !important; outline: none; color: inherit; font: inherit; font-size: 16px; }
.pmn-col { display: flex; flex-direction: column; gap: 0.1rem; min-width: 0; }
.pmn-col small { font-size: 0.7rem; opacity: 0.6; }
.pmn-none { margin: 0; padding: 0.9rem 1rem; font-size: 0.82rem; opacity: 0.7; }
.pm-group { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.07); border-radius: 14px; overflow: hidden; }
.pm-item { display: flex; align-items: center; gap: 0.7rem; width: 100%; text-align: left; background: none; border: none;
  color: inherit; padding: 0.9rem 1rem; font-size: 0.9rem; cursor: pointer; text-decoration: none; min-height: 48px;
  border-bottom: 1px solid rgba(255,255,255,0.05); transition: background 0.15s; -webkit-tap-highlight-color: transparent; box-sizing: border-box; }
.pm-group .pm-item:last-child, .pm-group > .pm-item:only-of-type { border-bottom: none; }
.pm-item:active { background: rgba(255,255,255,0.06); }
.pm-item :deep(svg) { width: 1.15rem; height: 1.15rem; color: var(--nc-primary, #00d4ff); flex: 0 0 auto; }
.pm-val { margin-left: auto; font-size: 0.75rem; opacity: 0.55; text-align: right; }
.pm-chev { margin-left: auto; opacity: 0.4; transition: transform 0.15s; }
.pm-val + .pm-chev { margin-left: 0.3rem; }
.pm-chev.open { transform: rotate(90deg); }
.pm-out { color: #ff8a8a; }
.pm-out :deep(svg) { color: #ff8a8a; }
/* V0685 85-PM3: the signed-in text on the red row, faded like every row's value (.55), read 3.4:1; the others are light text and stay above 4.5 at .55 */
.pm-out .pm-val { opacity: 0.78; }
.pm-inline-msg { font-size: 0.72rem; opacity: 0.75; margin: 0.1rem 1rem 0.6rem; color: #cfe3ee; }
.pm-awaybox { display: flex; flex-direction: column; gap: 8px; padding: 8px 16px 12px; }
.pm-awayinput { min-height: 44px; padding: 0 12px; border-radius: 10px; border: 1px solid var(--border-color, rgba(128,128,128,.3)); background: none; color: inherit; font: inherit; font-size: 16px; }
.pm-handlebtn { min-height: 44px; padding: 0 16px; border-radius: 10px; border: none; background: var(--primary-color, #4fd8c4); color: #06211d; font-weight: 700; }
</style>
