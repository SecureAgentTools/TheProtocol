<!--
  POCKET · Needs you (V0685 85-PM, design section 5). The ONE place for everything waiting on the person: To decide (the command queue:
  approvals in rooms, confirmations, contracts, votes, bids, disputes), Notices (notifications and announcements) and History (what
  was delivered, held back or failed). It replaces the header's clipboard and bell.

  The badge on its tab counts what waits on a DECISION; an unread notice is a dot. The Emergency freeze sits at the foot of To decide,
  set apart: it opens the confirmation that already guards it (Approvals), never freezes on a tap.
-->
<template>
  <div class="ny-wrap">
    <h1 class="ny-title">{{ t('pocket.tabs.needsYou', 'Needs you') }}</h1>

    <div class="ny-seg" data-tour="pk-needs-views" role="tablist" :aria-label="t('pocket.needs.views', 'Needs you views')">
      <button v-for="v in VIEWS" :key="v.id" type="button" role="tab" class="ny-seg-btn" :class="{ on: view === v.id }"
              :aria-selected="view === v.id" :data-testid="'ny-view-' + v.id" @click="go(v.id)">
        {{ t(v.key, v.label) }}
        <span v-if="v.id === 'decide' && count" class="ny-n" data-testid="ny-decide-count">{{ count }}</span>
        <span v-else-if="v.id === 'notices' && unread" class="ny-dot" data-testid="ny-notice-dot" aria-hidden="true"></span>
      </button>
    </div>

    <section v-if="view === 'decide'" class="ny-view" data-testid="ny-decide">
      <BridgeAttention :show="true" :inline="true" :unread-door="true" :decisions-only="true" :console-doors="true"
                       @count="onCount" @open-work="onWork" @open-lane="onLane" />
      <!-- sign-ins, spends and permits: their own page keeps its lists until they move here -->
      <router-link to="/pocket/approvals" class="ny-row" data-testid="ny-approvals-door">
        <Icon name="mdi:shield-key" />
        <span class="ny-row-txt">{{ t('pocket.needs.approvalsDoor', 'Sign-ins, spends and permits') }}
          <small>{{ t('pocket.needs.approvalsDoorVal', 'what your agents may do, and what is waiting on your phone') }}</small></span>
        <Icon name="mdi:chevron-right" class="ny-chev" />
      </router-link>
      <div class="ny-foot">
        <router-link :to="{ path: '/pocket/approvals', query: { panic: '1' } }" class="ny-freeze" data-testid="ny-freeze" data-tour="pk-more-emergency">
          <Icon name="mdi:alert-octagon" />
          <span class="ny-row-txt">{{ t('pocket.needs.freeze', 'Emergency: freeze all your agents') }}
            <small>{{ t('pocket.needs.freezeVal', 'stops every agent of yours until you unfreeze them; you confirm first') }}</small></span>
        </router-link>
      </div>
    </section>

    <section v-else-if="view === 'notices'" class="ny-view" data-testid="ny-notices">
      <PocketAlerts :open="true" :inline="true" />
    </section>

    <section v-else class="ny-view" data-testid="ny-history">
      <PocketNotificationLog :embedded="true" />
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, inject, ref, type Ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '@/components/Icon.vue'
import BridgeAttention from '@/components/bridge/BridgeAttention.vue'
import PocketAlerts from './PocketAlerts.vue'
import PocketNotificationLog from './PocketNotificationLog.vue'
import { useNotificationStore } from '@/stores/notifications'
import { useI18n } from '@/composables/useI18n'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const notif = useNotificationStore()

type ViewId = 'decide' | 'notices' | 'history'
const VIEWS: { id: ViewId; key: string; label: string }[] = [
  { id: 'decide', key: 'pocket.needs.decide', label: 'To decide' },
  { id: 'notices', key: 'pocket.needs.notices', label: 'Notices' },
  { id: 'history', key: 'pocket.needs.history', label: 'History' },
]
const view = computed<ViewId>(() => {
  const v = String(route.query.view || '')
  return v === 'notices' || v === 'history' ? v : 'decide'
})
function go(v: ViewId) { router.replace({ path: '/pocket/needs-you', query: v === 'decide' ? {} : { view: v } }).catch(() => {}) }

// the shell's tab badge: this page's copy of the queue reports while it is open (the shell's own is not mounted then)
const shellCount = inject<Ref<number | null> | null>('pocketAttnCount', null)
const shell = inject<{ openWork: (tab?: 'contracts' | 'guild' | 'disputes', id?: string) => void; openLane: (lane: string, ref?: string) => void } | null>('pocketShellDoors', null)
const count = ref<number | null>(null)
function onCount(n: number | null) { count.value = n; if (shellCount) shellCount.value = n }
function onWork(tab?: 'contracts' | 'guild' | 'disputes') { shell?.openWork(tab) }
function onLane(lane: string, ref?: string) { shell?.openLane(lane, ref) }

const unread = computed(() => Number((notif as any).unreadCount || 0) > 0)
</script>

<style scoped>
.ny-wrap { padding: 1rem 1rem 1.5rem; max-width: 40rem; margin: 0 auto; }
.ny-title { font-size: 1.3rem; margin: 0 0 0.8rem; }
.ny-seg { display: flex; gap: 0.35rem; margin-bottom: 0.9rem; }
.ny-seg-btn { position: relative; flex: 1 1 0; min-height: 44px; display: inline-flex; align-items: center; justify-content: center; gap: 0.4rem;
  background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.1); border-radius: 12px; color: rgba(230,237,243,0.8); font-size: 0.8rem; font-weight: 600; cursor: pointer; }
.ny-seg-btn.on { color: var(--nc-primary, #00d4ff); border-color: rgba(0,212,255,0.4); background: rgba(0,212,255,0.09); }
.ny-n { min-width: 18px; height: 18px; padding: 0 5px; border-radius: 9px; background: #ff6b6b; color: #fff; font-size: 0.62rem; font-weight: 800; display: inline-grid; place-items: center; }
.ny-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--nc-primary, #00d4ff); }
.ny-view { display: flex; flex-direction: column; gap: 0.6rem; }
.ny-row { display: flex; align-items: center; gap: 0.6rem; min-height: 48px; padding: 0.6rem 0.75rem; text-decoration: none; color: inherit;
  background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); border-radius: 12px; }
.ny-row :deep(svg) { width: 1.1rem; height: 1.1rem; flex: 0 0 auto; }
.ny-row-txt { flex: 1 1 auto; display: flex; flex-direction: column; font-size: 0.84rem; font-weight: 600; min-width: 0; }
.ny-row-txt small { font-weight: 400; font-size: 0.7rem; opacity: 0.62; }
.ny-chev { opacity: 0.5; }
.ny-foot { margin-top: 1.2rem; padding-top: 0.9rem; border-top: 1px solid rgba(255,255,255,0.08); }
.ny-freeze { display: flex; align-items: center; gap: 0.6rem; min-height: 56px; padding: 0.7rem 0.8rem; text-decoration: none; color: #ff8a8a;
  background: rgba(255,80,80,0.07); border: 1px solid rgba(255,107,107,0.35); border-radius: 12px; }
.ny-freeze :deep(svg) { width: 1.2rem; height: 1.2rem; flex: 0 0 auto; }
</style>
