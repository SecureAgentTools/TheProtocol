<!--
  V0652 (ad) (order gwo_e5e9ad061d6e5be9605a3067): an organization room's side panel on the console's chat. The
  maintainer (the sessions' room, seq 257): "the chat is very narrow it has a lot of space on the sides. we could utilize
  this maybe ... this makes me miss the sequence to evaluate who posts what from just the chat". The width the column
  does not need carries what the room is doing: how many approval requests wait (V0653 (al), his seq 686: the requests
  themselves are pinned above the history again, at every width, and this section opens their whole list there), its
  status board and live cards (sections that (ac) and (aa) fill: drawn only when the thread hands one in, never an
  empty promise), and who is present (V0650 (a)'s presence: each agent's live status line; since V0655 (ay) its logo with
  a ring for its state, and Message, Mention and Profile beside its wake switch). Each section folds; its
  state is kept per person on this device. A read that failed says so; it never reads as an empty room. Under the
  breakpoint the thread draws without it, as before. The whole side also folds to a narrow edge, one icon per section
  (approvals and mentions keep their number there); an icon opens the side with that section open. The thread keeps that
  fold per person on this device and it is open until the person folds it.
-->
<template>
  <aside v-if="folded" class="csp csp--folded" data-testid="ost-side" data-folded="1" :aria-label="t('ourstate.side.aria', 'This room, at a glance')">
    <button type="button" class="csp-edge" aria-expanded="false" :aria-label="t('ourstate.side.unfold', 'Show the side panel')"
            :title="t('ourstate.side.unfold', 'Show the side panel')" data-testid="csp-unfold" @click="unfold()">
      <Icon name="mdi:chevron-left" aria-hidden="true" />
    </button>
    <button v-for="s in sections()" :key="s.key" type="button" class="csp-edge" :data-testid="`csp-edge-${s.key}`"
            :aria-label="edgeName(s)" :title="edgeName(s)" @click="unfold(s.key)">
      <SessionMark v-if="s.key === 'sessions'" :state="sessionsMark" />
      <Icon v-else :name="EDGE_ICON[s.key]" aria-hidden="true" />
      <span v-if="edgeCount(s)" class="csp-edge-count" :data-testid="`csp-edge-${s.key}-count`">{{ s.count }}</span>
    </button>
  </aside>
  <aside v-else class="csp" data-testid="ost-side" :aria-label="t('ourstate.side.aria', 'This room, at a glance')">
    <div class="csp-top">
      <button ref="foldEl" type="button" class="csp-fold" aria-expanded="true" :aria-label="t('ourstate.side.fold', 'Fold the side panel')"
              :title="t('ourstate.side.fold', 'Fold the side panel')" data-testid="csp-fold" @click="fold">
        <Icon name="mdi:chevron-right" aria-hidden="true" />
      </button>
    </div>
    <section v-for="s in sections()" :key="s.key" class="csp-sec" :data-testid="`csp-${s.key}`" :data-open="open[s.key] ? '1' : '0'">
      <h3 class="csp-h" :class="{ 'csp-h--with': s.key === 'sessions' }">
        <button type="button" class="csp-head" :aria-expanded="open[s.key] ? 'true' : 'false'" :aria-controls="`${uid}-${s.key}`"
                :data-testid="`csp-${s.key}-toggle`" @click="toggle(s.key)">
          <span class="csp-lbl">{{ s.label }}</span>
          <!-- V0657 (h): a folded board shows its first line here, and opens on demand -->
          <span v-if="s.key === 'board' && !open.board && boardFirstLine" class="csp-first" data-testid="csp-board-first">
            {{ boardFirstLine }}</span>
          <span v-if="s.count" class="csp-count" :data-testid="`csp-${s.key}-count`">{{ s.count }}</span>
          <Icon name="mdi:chevron-right" class="csp-caret" :class="{ open: open[s.key] }" aria-hidden="true" />
        </button>
        <!-- V0692 92-SP4: the sessions opened wide: the day, what it used, the graph -->
        <button v-if="s.key === 'sessions'" type="button" class="csp-wide" data-testid="csp-sessions-wide" @click="emit('wide')">
          {{ t('ourstate.sessions.openWide', 'Open wide') }}</button>
      </h3>
      <!-- approvals stay mounted while folded (v-show): the count stays live and an arriving card still refreshes them -->
      <div v-if="s.key === 'approvals'" v-show="open.approvals" :id="`${uid}-approvals`" class="csp-body">
        <slot name="approvals" />
      </div>
      <!-- V0692 92-SP3: the viewer's own agents' sessions, handed in only while there is a report -->
      <div v-else-if="s.key === 'sessions' && open.sessions" :id="`${uid}-sessions`" class="csp-body"><slot name="sessions" /></div>
      <div v-else-if="s.key === 'board' && open.board" :id="`${uid}-board`" class="csp-body"><slot name="board" /></div>
      <div v-else-if="s.key === 'live' && open.live" :id="`${uid}-live`" class="csp-body"><slot name="live" /></div>
      <!-- V0662: the session board, handed in for the room's operators only -->
      <div v-else-if="s.key === 'agentstatus' && open.agentstatus" :id="`${uid}-agentstatus`" class="csp-body"><slot name="agentstatus" /></div>
      <!-- V0663 (order 418): this room's mentions of you, newest first, each with a jump (the thread hands them in) -->
      <div v-else-if="s.key === 'mentions' && open.mentions" :id="`${uid}-mentions`" class="csp-body"><slot name="mentions" /></div>
      <div v-else-if="s.key === 'present' && open.present" :id="`${uid}-present`" class="csp-body">
        <ReadFailedNotice v-if="presenceFailed" dense :retry="loadPresence" data-testid="csp-present-failed"
                          :text="t('ourstate.side.presenceFailed', 'Who is present could not be read just now.')" />
        <p v-else-if="!presence" class="csp-muted" data-testid="csp-present-reading">{{ t('common.loading', 'Loading…') }}</p>
        <p v-else-if="!presence.agents.length" class="csp-muted" data-testid="csp-present-none">
          {{ t('ourstate.side.noAgents', 'No agent is assigned to this organization.') }}</p>
        <ul v-else class="csp-list">
          <li v-for="a in sortedAgents" :key="a.did" class="csp-agent" :data-testid="`csp-agent-${a.did}`" :data-live="a.status ? '1' : '0'">
            <!-- V0655 (ay): the agent's logo (its card's picture, else its initial) inside a ring for its state; the
                 state is named in the ring's title and accessible name, and drawn by shape as well as colour -->
            <span class="csp-face" role="img" :data-ring="ringFor(a)" :data-testid="`csp-ring-${a.did}`"
                  :aria-label="ringLabel(a)" :title="ringLabel(a)">
              <img v-if="iconFor(a)" class="csp-logo" :src="iconFor(a) || ''" alt="" loading="lazy" referrerpolicy="no-referrer"
                   :data-testid="`csp-logo-${a.did}`" @error="brokenIcons[a.did] = true" />
              <span v-else class="csp-initial" aria-hidden="true">{{ initialOf(a) }}</span>
            </span>
            <span class="csp-who">
              <span class="csp-name" :title="a.did">{{ a.name || shortDid(a.did) }}</span>
              <span class="csp-status">{{ a.status ? a.status.text : t('ourstate.side.noStatus', 'no live status') }}</span>
              <span v-if="a.last_active_at" class="csp-ago" :title="absolute(a.last_active_at)">
                {{ tp('ourstate.side.active', 'active {ago} ago', { ago: agoShort(a.last_active_at) }) }}</span>
              <!-- V0654 (aq): what of this room wakes it (a member of the room); the room's owner, signed in, switches it -->
              <template v-if="wakeOf(a.did)">
                <WakeModeSwitch v-if="canSetWake" class="csp-wake" :mode="wakeOf(a.did) as WakeMode"
                                :who="a.name || shortDid(a.did)" :testid="a.did" :busy="wakeBusy === agentKey(a.did)"
                                @set="(m) => emit('set-wake', agentKey(a.did), m)" />
                <span v-else-if="wakeOf(a.did) !== 'listen'" class="csp-wake-chip" :data-testid="`csp-wake-${a.did}`">
                  {{ wakeOf(a.did) === 'off' ? t('ourstate.wake.off', 'Off') : t('ourstate.wake.onCall', 'On call') }}</span>
              </template>
              <!-- V0655 (ay): a direct message in a small window over this room, a mention in this room's composer, the
                   agent's profile -->
              <span class="csp-acts">
                <button type="button" class="csp-act" :data-testid="`csp-dm-${a.did}`"
                        :aria-label="tp('ourstate.side.messageAria', 'Message {who} directly', { who: a.name || shortDid(a.did) })"
                        @click="emit('message', { did: a.did, name: a.name })">{{ t('ourstate.side.message', 'Message') }}</button>
                <button type="button" class="csp-act" :data-testid="`csp-mention-${a.did}`"
                        :aria-label="tp('ourstate.side.mentionAria', 'Mention {who} in this room', { who: a.name || shortDid(a.did) })"
                        @click="emit('mention', mentionLabel(a, presence?.agents || []))">{{ t('ourstate.side.mention', 'Mention') }}</button>
                <a class="csp-act" :href="`#/agent-profile/${encodeURIComponent(a.did)}`" :data-testid="`csp-profile-${a.did}`"
                   :aria-label="tp('ourstate.side.profileAria', 'Profile of {who}', { who: a.name || shortDid(a.did) })">
                  {{ t('ourstate.side.profile', 'Profile') }}</a>
              </span>
            </span>
          </li>
        </ul>
      </div>
      <!-- V0670 70-C6: a cross-frame room's own facts and its seated members (by name, the remote ones with their home
           registry), on the host and on a copy -->
      <div v-else-if="s.key === 'room' && open.room" :id="`${uid}-room`" class="csp-body" data-testid="csp-room-body">
        <ReadFailedNotice v-if="roomFailed" dense :retry="loadRoom" data-testid="csp-room-failed"
                          :text="t('ourstate.side.roomFailed', 'This room could not be read just now.')" />
        <p v-else-if="!roomInfo" class="csp-muted" data-testid="csp-room-reading">{{ t('common.loading', 'Loading…') }}</p>
        <template v-else>
          <ul class="csp-facts" data-testid="csp-room-facts">
            <li data-testid="csp-room-rule">{{ ruleWords(roomInfo.join_rule) }}</li>
            <li v-if="roomInfo.agent_mtls_required" data-testid="csp-room-mtls">{{ t('ourstate.rooms.mtlsBadge', 'agents need mTLS') }}</li>
            <li v-if="roomInfo.org" data-testid="csp-room-org">{{ tp('ourstate.side.roomOrg', 'belongs to {org}', { org: roomInfo.org.name }) }}</li>
            <li v-if="!roomInfo.hosted_here && hostOf(roomInfo.host_registry)" data-testid="csp-room-host">
              {{ tp('ourstate.rooms.hostedAt', 'hosted at {host}', { host: hostOf(roomInfo.host_registry) }) }}</li>
          </ul>
          <!-- V0672 72-W2: every member wears the face it wears everywhere else (OurStateIdentity: its avatar or logo, its flare ring, its
               earned marks; a member homed elsewhere by its mirrored card or the identity its home states, else its initial), a member homed on
               another registry says which one and links to itself there, an agent of the room's organization shows its status (live or away),
               and every member, here or elsewhere, person or agent, has Message, Mention and Profile -->
          <ul class="csp-list" data-testid="csp-room-members">
            <li v-for="m in roomMembers" :key="m.key" class="csp-agent csp-member" :data-testid="`csp-member-${m.key}`"
                :data-kind="memberKind(m)" :data-homed="memberHome(m, manifest) ? 'elsewhere' : 'here'">
              <OurStateIdentity class="csp-member-face" :ptype="memberKind(m)" :pid="memberPid(m)" :fallback-name="m.name || ''"
                                :stated-identity="m.identity || null" size="sm" :data-testid="`csp-member-face-${m.key}`" />
              <span class="csp-who">
                <span class="csp-name" :title="m.key">{{ m.name || m.key }}
                  <span v-if="m.role === 'owner'" class="csp-wake-chip">{{ t('ourstate.rooms.owner', 'owner') }}</span>
                  <span v-else-if="m.role === 'moderator'" class="csp-wake-chip">{{ t('ourstate.rooms.moderator', 'moderator') }}</span>
                </span>
                <a v-if="memberHome(m, manifest) && memberProfile(m, manifest)" class="csp-home" :href="memberProfile(m, manifest)?.external ? safeExternalUrl(memberProfile(m, manifest)?.href) : memberProfile(m, manifest)?.href"
                   target="_blank" rel="noopener noreferrer" :data-testid="`csp-member-home-${m.key}`"
                   :title="tp('ourstate.side.memberHomeTitle', 'Open it on {registry} ({host})', { registry: memberHome(m, manifest)?.name || '', host: memberHome(m, manifest)?.host || '' })">
                  {{ tp('ourstate.side.memberHomedOn', 'homed on {registry}', { registry: memberHome(m, manifest)?.name || '' }) }}</a>
                <span v-else-if="memberHome(m, manifest)" class="csp-home" :data-testid="`csp-member-home-${m.key}`">
                  {{ tp('ourstate.side.memberHomedOn', 'homed on {registry}', { registry: memberHome(m, manifest)?.name || '' }) }}</span>
                <span v-if="memberStatus(m)" class="csp-status" :data-live="memberStatus(m)?.live ? '1' : '0'" :data-testid="`csp-member-status-${m.key}`">
                  {{ memberStatus(m)?.live ? memberStatus(m)?.text : t('ourstate.side.away', 'away') }}</span>
                <span class="csp-acts">
                  <button v-if="m.key !== viewerKey" type="button" class="csp-act" :data-testid="`csp-member-dm-${m.key}`"
                          :aria-label="tp('ourstate.side.messageAria', 'Message {who} directly', { who: m.name || m.key })"
                          @click="emit('message', memberDm(m))">{{ t('ourstate.side.message', 'Message') }}</button>
                  <button v-if="m.key !== viewerKey" type="button" class="csp-act" :data-testid="`csp-member-mention-${m.key}`"
                          :aria-label="tp('ourstate.side.mentionAria', 'Mention {who} in this room', { who: m.name || m.key })"
                          @click="emit('mention', memberMention(m, roomMembers))">{{ t('ourstate.side.mention', 'Mention') }}</button>
                  <a v-if="memberProfile(m, manifest)" class="csp-act" :href="memberProfile(m, manifest)?.external ? safeExternalUrl(memberProfile(m, manifest)?.href) : memberProfile(m, manifest)?.href"
                     :target="memberProfile(m, manifest)?.external ? '_blank' : undefined"
                     :rel="memberProfile(m, manifest)?.external ? 'noopener noreferrer' : undefined"
                     :data-testid="`csp-member-profile-${m.key}`"
                     :aria-label="tp('ourstate.side.profileAria', 'Profile of {who}', { who: m.name || m.key })">
                    {{ t('ourstate.side.profile', 'Profile') }}</a>
                </span>
              </span>
            </li>
          </ul>
        </template>
      </div>
    </section>
  </aside>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, useSlots, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import WakeModeSwitch from '@/components/ourstate/WakeModeSwitch.vue'
import type { WakeMode } from '@/services/api/chat'
import { organizationService, type OrgPresence } from '@/services/api/organizationService'
import { agoShort } from '@/services/cockpit/when'
import { appLocale } from '@/services/appLocale'
import { useI18n } from '@/composables/useI18n'
import { memberCountText } from '@/services/memberCount'
import { saveSidePanelOpen, sidePanelOpen, type SideSection } from '@/services/chat/sidePanel'
import { mentionLabel, ringOf, type Ring } from '@/services/chat/presenceRing'
import OurStateIdentity from '@/components/ourstate/OurStateIdentity.vue'
import SessionMark from '@/components/ourstate/SessionMark.vue'
import type { KeeperState, RowState } from '@/services/chat/sessionsView'
import { markWord } from '@/services/chat/sessionsWords'
import { memberDm, memberHome, memberKind, memberMention, memberPid, memberProfile, memberStatus, type DmTarget,
  type RoomMember } from '@/services/chat/roomMembers'
import { safeExternalUrl } from '@/utils/safeUrl'   // V0672 72-W2 fix-up: a profile on another registry is an address that registry wrote
import { useFrameManifest } from '@/composables/useFrameManifest'
import { cardIconSrc } from '@/services/agentAvatar'   // V0662 item 14: card icons from the registry
import { chatApi } from '@/services/api/chat'

const props = withDefaults(defineProps<{
  orgId: string
  /** Whose fold state this is (kept per person on this device). */
  viewerKey: string
  /** How many approval requests the approvals section holds (null until it has read them). */
  approvalsCount?: number | null
  /** A link opened one request (?approval=): the approvals section opens to show it. */
  focusApprovals?: boolean
  /** V0654 (aq): the room's members' wake modes, by key (agt:<did>), and whether the viewer (the room's owner, signed
   *  in) switches them; the key being switched now. */
  wakeModes?: Record<string, string> | null
  canSetWake?: boolean
  wakeBusy?: string | null
  /** V0657 (h): the board's first line, shown in its folded header */
  boardFirstLine?: string
  /** V0663 (order 418): how many mentions of the viewer wait unread in this room (the Mentions section's count) */
  mentionsCount?: number
  /** V0670 70-C6: a cross-frame room's conversation id (its facts and members are read from GET /chat/rooms/{id}), the
   *  token that reads it, and whether it keeps approvals (an organization owns it) */
  roomId?: string
  token?: string
  showApprovals?: boolean
  /** the whole side folded to its edge (the thread keeps this) */
  folded?: boolean
  /** V0692 92-SP3: how many of the viewer's sessions are open, in words, and the most urgent mark (the folded edge) */
  sessionsCount?: string
  sessionsMark?: RowState | KeeperState
  /** a direct message with an agent of the viewer's own: the sessions and nothing else */
  sessionsOnly?: boolean
}>(), { approvalsCount: null, focusApprovals: false, wakeModes: null, canSetWake: false, wakeBusy: null, boardFirstLine: '', mentionsCount: 0,
  roomId: '', token: '', showApprovals: true, folded: false, sessionsCount: '', sessionsMark: 'closed', sessionsOnly: false })
const emit = defineEmits<{
  (e: 'set-wake', key: string, mode: WakeMode): void
  /** V0655 (ay): open a direct message to this agent over the room; V0672 72-W2: or to a room's member, here or elsewhere */
  (e: 'message', target: DmTarget): void
  /** V0655 (ay): put "@<label>" into the room's composer */
  (e: 'mention', label: string): void
  /** the person folded the side to its edge, or opened it again */
  (e: 'fold', folded: boolean): void
  /** V0692 92-SP4: open the sessions wide */
  (e: 'wide'): void
}>()
const agentKey = (did: string) => `agt:${String(did || '').toLowerCase()}`
/** A member's wake mode here, or '' for an agent of the organization that is not a member of this room. */
const wakeOf = (did: string): string => props.wakeModes?.[agentKey(did)] || ''
const { t, tp } = useI18n()
const slots = useSlots()
const uid = `csp-${Math.random().toString(36).slice(2, 8)}`

const open = reactive(sidePanelOpen(props.viewerKey))
watch(() => props.viewerKey, (v) => Object.assign(open, sidePanelOpen(v)))
watch(() => props.focusApprovals, (v) => { if (v) open.approvals = true }, { immediate: true })
function toggle(s: SideSection) {
  open[s] = !open[s]
  saveSidePanelOpen(props.viewerKey, { ...open })
  if (s === 'present' && open.present) void loadPresence()
  if (s === 'room' && open.room) void loadRoom()
}

/* the folded edge: one icon per section, with a number only where something waits for this person */
const EDGE_ICON: Record<SideSection, string> = {
  approvals: 'mdi:check-circle-outline', sessions: 'mdi:play-circle', board: 'mdi:clipboard', live: 'mdi:pulse', agentstatus: 'mdi:robot-outline', mentions: 'mdi:at',
  room: 'mdi:account-group', present: 'mdi:account-multiple-outline',
}
const edgeCount = (s: { key: SideSection; count: string }) => (s.key === 'approvals' || s.key === 'mentions') && !!s.count
function edgeName(s: { key: SideSection; label: string; count: string }): string {
  if (s.key === 'sessions') return `${s.label}: ${markWord(props.sessionsMark, { t, tp })}`
  return edgeCount(s) ? `${s.label}: ${s.count}` : s.label
}
const foldEl = ref<HTMLButtonElement | null>(null)
function fold() {
  emit('fold', true)
  void nextTick(() => document.querySelector<HTMLElement>('[data-testid="csp-unfold"]')?.focus())
}
/** Open the side again; from a section's icon, with that section open and its head focused. */
function unfold(s?: SideSection) {
  if (s && !open[s]) {
    open[s] = true
    saveSidePanelOpen(props.viewerKey, { ...open })
  }
  emit('fold', false)
  void nextTick(() => {
    if (s) document.querySelector<HTMLElement>(`[data-testid="csp-${s}-toggle"]`)?.focus()
    else foldEl.value?.focus()
  })
}
/* nothing is read for a folded side; opened, what its open sections show is read */
watch(() => props.folded, (v) => {
  if (v) return
  if (open.present) void loadPresence()
  if (open.room) void loadRoom()
})

/* V0670 70-C6: a cross-frame room's facts and members, read from the room as its members see it */
type SideRoomMember = RoomMember
const { manifest } = useFrameManifest()      // V0672 72-W2: a member's home registry by name, and its console
interface SideRoom {
  join_rule: string; hosted_here: boolean; host_registry: string | null; agent_mtls_required?: boolean
  org?: { id: string; name: string } | null; member_count?: number; members?: SideRoomMember[]
}
const roomInfo = ref<SideRoom | null>(null)
const roomFailed = ref(false)
async function loadRoom() {
  const id = props.roomId
  if (!id) return
  try {
    const info = await chatApi.roomInfo(props.token, id)
    if (id !== props.roomId) return
    roomInfo.value = info
    roomFailed.value = false
  } catch {
    if (id === props.roomId) roomFailed.value = true
  }
}
watch(() => props.roomId, () => { roomInfo.value = null; roomFailed.value = false; if (!props.folded && props.roomId && open.room) void loadRoom() })
/* the seated members (a pending request is the operators' business, in the room's panel), the owner first, then by name */
const roomMembers = computed(() => (roomInfo.value?.members || [])
  .filter((m) => m.state === 'active')
  .sort((a, b) => (a.role === 'owner' ? 0 : 1) - (b.role === 'owner' ? 0 : 1) || String(a.name || a.key).localeCompare(String(b.name || b.key))))
function ruleWords(r: string) {
  return r === 'anyone' ? t('ourstate.rooms.ruleAnyone', 'anyone with the address joins')
    : r === 'request' ? t('ourstate.rooms.ruleRequest', 'joining asks the operators')
      : t('ourstate.rooms.ruleInvited', 'by invitation')
}
function hostOf(url: string | null | undefined): string { try { return new URL(String(url || '')).host } catch { return '' } }

const presence = ref<OrgPresence | null>(null)
const presenceFailed = ref(false)
async function loadPresence() {
  const org = props.orgId
  if (!org || props.roomId) return          // a cross-frame room shows its own members (V0670 70-C6)
  try {
    const p = await organizationService.getOrgPresence(org)
    if (org !== props.orgId) return
    presence.value = p
    presenceFailed.value = false
  } catch {
    if (org === props.orgId) presenceFailed.value = true
  }
}
watch(() => props.orgId, () => { presence.value = null; presenceFailed.value = false; if (!props.folded && open.present) void loadPresence() })
const liveCount = computed(() => (presence.value?.agents || []).filter((a) => !!a.status).length)
/* who has a live status line first, then by name */
const sortedAgents = computed(() => [...(presence.value?.agents || [])].sort((a, b) =>
  (b.status ? 1 : 0) - (a.status ? 1 : 0) || String(a.name || a.did).localeCompare(String(b.name || b.did))))
function shortDid(did: string): string { return did.length > 18 ? `…${did.slice(-10)}` : did }

/* V0655 (ay): the ring, the logo and its initial; a logo that does not load draws the initial */
const brokenIcons = reactive<Record<string, boolean>>({})
function ringFor(a: { did: string; status?: any }): Ring { return ringOf(a, wakeOf(a.did)) }
function iconFor(a: { did: string; icon_url?: string | null }): string | null {
  return brokenIcons[a.did] ? null : cardIconSrc(a.did, a.icon_url)
}
function initialOf(a: { did: string; name?: string | null }): string {
  const n = String(a.name || '').replace(/^[^\p{L}\p{N}]+/u, '')
  return (n.charAt(0) || '?').toUpperCase()
}
const RING_TEXT: Record<Ring, [string, string]> = {
  live: ['ourstate.side.ringLive', '{who}: live, a status line is set'],
  quiet: ['ourstate.side.ringQuiet', '{who}: quiet, no live status line'],
  'on-call': ['ourstate.side.ringOnCall', '{who}: on call, wakes only when named'],
  off: ['ourstate.side.ringOff', '{who}: off, nothing in this room wakes it'],
}
function ringLabel(a: { did: string; name?: string | null; status?: any }): string {
  const [key, text] = RING_TEXT[ringFor(a)]
  return tp(key, text, { who: a.name || shortDid(a.did) })
}
function absolute(iso: string): string {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(appLocale())
}

/* the board and the live cards are drawn only when the thread hands them in ((ac) and (aa) fill them); read at each
   render, so a slot handed in later is seen */
function sections() {
  const out: Array<{ key: SideSection; label: string; count: string }> = []
  if (props.showApprovals) out.push({ key: 'approvals', label: t('ourstate.side.approvals', 'Approvals'),
    count: props.approvalsCount ? String(props.approvalsCount) : '' })
  if (slots.sessions) out.push({ key: 'sessions', label: t('ourstate.side.sessions', 'Sessions'), count: props.sessionsCount })
  if (props.sessionsOnly) return out
  if (slots.board) out.push({ key: 'board', label: t('ourstate.side.board', 'Status board'), count: '' })
  if (slots.live) out.push({ key: 'live', label: t('ourstate.side.live', 'Live cards'), count: '' })
  if (slots.agentstatus) out.push({ key: 'agentstatus', label: t('ourstate.thread.agentStatusTitle', 'Agent status'), count: '' })
  if (slots.mentions) out.push({ key: 'mentions', label: t('ourstate.mentions.title', 'Mentions of you'),
    count: props.mentionsCount ? String(props.mentionsCount) : '' })
  if (props.roomId) {
    // V0670 70-C6: a cross-frame room: its facts and its members, never an organization's presence
    out.push({ key: 'room', label: t('ourstate.side.room', 'This room'),
      count: roomInfo.value ? memberCountText(roomMembers.value.length, t, tp, 'ourstate.side.memberCount') : '' })
    return out
  }
  out.push({ key: 'present', label: t('ourstate.side.present', 'Present'),
    count: presence.value ? tp('ourstate.side.liveOf', '{n} of {total} live', { n: liveCount.value, total: presence.value.agents.length }) : '' })
  return out
}

/* presence moves: read again when the window comes back to it, and every two minutes while it shows */
let timer: ReturnType<typeof setInterval> | null = null
const readShown = () => {
  if (props.folded) return
  if (props.roomId) { if (open.room) void loadRoom() } else if (open.present) void loadPresence()
}
const onFocus = () => readShown()
onMounted(() => {
  readShown()
  window.addEventListener('focus', onFocus)
  timer = setInterval(() => {
    if (document.visibilityState !== 'visible') return
    readShown()
  }, 120000)
})
onBeforeUnmount(() => { window.removeEventListener('focus', onFocus); if (timer) clearInterval(timer) })
</script>

<style scoped>
.csp { flex: 0 0 300px; width: 300px; min-width: 0; min-height: 0; overflow-y: auto; display: flex; flex-direction: column;
  padding: 6px 14px 16px; border-left: 1px solid var(--nc-border-subtle, rgba(128, 128, 128, .18)); }
.csp--folded { flex-basis: 37px; width: 37px; padding: 6px 0 16px; align-items: center; gap: 2px; }
.csp-top { display: flex; justify-content: flex-end; margin: -2px -8px -6px 0; }
.csp-fold, .csp-edge { position: relative; flex: none; display: grid; place-items: center; border: 0; background: none; color: #8b96a5;
  cursor: pointer; }
.csp-fold { width: 30px; height: 30px; border-radius: 8px; }
.csp-edge { width: 36px; min-height: 40px; border-radius: 8px; }
.csp-fold:hover, .csp-edge:hover { color: inherit; background: rgba(128, 128, 128, .1); }
.csp-fold:focus-visible, .csp-edge:focus-visible { outline: 2px solid var(--nc-primary, #00d2d2); outline-offset: -2px; }
.csp-edge-count { position: absolute; top: 3px; right: 2px; min-width: 14px; padding: 0 3px; border-radius: 999px; font-size: .58rem; line-height: 14px;
  font-variant-numeric: tabular-nums; background: var(--nc-primary, #00d2d2); color: #06211d; }
@media (pointer: coarse) { .csp-fold { width: 44px; height: 44px; } .csp-edge { min-height: 44px; } }
.csp-sec { display: flex; flex-direction: column; border-bottom: 1px solid var(--nc-border-subtle, rgba(128, 128, 128, .14)); }
.csp-facts { list-style: none; margin: 0 0 8px; padding: 0; display: flex; flex-direction: column; gap: 3px; font-size: .78rem; opacity: .85; }
/* V0672 72-W2: a room's member row is a presence row (.csp-agent): its face, its name, where it is homed, its doors */
.csp-member { font-size: .84rem; }
.csp-member-face { flex: none; }
.csp-home { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: .66rem; opacity: .7; color: inherit; text-decoration: none;
  overflow-wrap: anywhere; }
a.csp-home:hover, a.csp-home:focus-visible { opacity: 1; text-decoration: underline; }
.csp-member .csp-status[data-live='1'] { color: var(--nc-primary, #00d2d2); }
.csp-sec:last-child { border-bottom: 0; }
.csp-h { margin: 0; font: inherit; }
.csp-h--with { display: flex; align-items: center; gap: 8px; }
.csp-h--with .csp-head { flex: 1; min-width: 0; }
.csp-wide { flex: none; min-height: 30px; padding: 0 10px; border: 1px solid var(--nc-border, #2a3140); border-radius: 99px; background: none; color: #c9d1dc; font: inherit; font-size: .74rem; cursor: pointer; }
.csp-wide:focus-visible { outline: 2px solid var(--nc-primary, #00d2d2); outline-offset: 1px; }
@media (pointer: coarse) { .csp-wide { min-height: 44px; } }
.csp-head { display: flex; align-items: center; gap: 8px; width: 100%; min-height: 44px; padding: 0 2px; border: 0; background: none;
  color: inherit; cursor: pointer; text-align: left; }
.csp-head:focus-visible { outline: 2px solid var(--nc-primary, #00d2d2); outline-offset: -2px; border-radius: 6px; }
.csp-lbl { flex: 1; font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: .62rem; letter-spacing: .17em;
  text-transform: uppercase; color: #8b96a5; }
.csp-first { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: .8rem;
  color: #c4ccd6; text-align: left; }
.csp-lbl:has(+ .csp-first) { flex: none; }   /* a folded board's line takes the width the label leaves */
.csp-count { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: .66rem; color: #b4bfcc; font-variant-numeric: tabular-nums; }
.csp-caret { flex: none; width: 14px; height: 14px; opacity: .55; transition: transform .15s; }
.csp-caret.open { transform: rotate(90deg); }
.csp-body { min-width: 0; padding: 0 0 12px; }
.csp-muted { margin: 0; padding: 0 2px; font-size: .8rem; color: #8b96a5; }
.csp-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
.csp-agent { display: flex; align-items: flex-start; gap: 10px; padding: 7px 2px; }
.csp-agent + .csp-agent { border-top: 1px solid var(--nc-border-subtle, rgba(128, 128, 128, .1)); }
/* V0655 (ay): the logo in its ring. live: a solid ring in the primary colour; on call: a dashed ring; off: a dotted ring,
   the logo dimmed; quiet: a thin grey ring */
.csp-face { flex: none; position: relative; width: 34px; height: 34px; border-radius: 50%; padding: 2px;
  border: 2px solid #5b6573; display: inline-flex; align-items: center; justify-content: center; overflow: hidden; }
.csp-face[data-ring='live'] { border-color: var(--nc-primary, #00d2d2); }
.csp-face[data-ring='on-call'] { border-style: dashed; border-color: #c9a227; }
.csp-face[data-ring='off'] { border-style: dotted; border-color: #8b96a5; }
.csp-face[data-ring='off'] .csp-logo, .csp-face[data-ring='off'] .csp-initial { opacity: .5; }
.csp-face[data-ring='quiet'] { border-width: 1px; padding: 3px; }
.csp-logo { width: 100%; height: 100%; border-radius: 50%; object-fit: cover; }
.csp-initial { width: 100%; height: 100%; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center;
  background: rgba(128, 128, 128, .16); font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: .8rem; }
.csp-who { min-width: 0; display: flex; flex-direction: column; gap: 1px; }
.csp-name { font-size: .88rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.csp-status { font-size: .78rem; line-height: 1.4; color: #c4ccd6; overflow-wrap: anywhere; }
.csp-agent[data-live='0'] .csp-status { color: #8b96a5; }
.csp-ago { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: .62rem; letter-spacing: .04em; color: #8b96a5; }
/* V0654 (aq): a session's wake mode in this room */
.csp-wake { margin-top: 4px; align-self: flex-start; }
.csp-wake-chip { align-self: flex-start; margin-top: 2px; font-size: .62rem; padding: 0 7px; border-radius: 999px;
  border: 1px solid var(--border-color, rgba(128,128,128,.3)); color: #8b96a5; }
/* V0655 (ay): the member's quick actions */
.csp-acts { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 5px; }
.csp-act { min-height: 28px; display: inline-flex; align-items: center; padding: 0 9px; border-radius: 999px; font-size: .68rem;
  border: 1px solid var(--border-color, rgba(128,128,128,.3)); background: none; color: inherit; cursor: pointer; text-decoration: none; }
.csp-act:hover { border-color: var(--nc-primary, #00d2d2); }
.csp-act:focus-visible { outline: 2px solid var(--nc-primary, #00d2d2); outline-offset: 1px; }
</style>
