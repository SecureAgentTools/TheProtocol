<template>
  <!-- V0659 (f): a cross-frame room, at the top of its thread. Folded: its address and member count. Open: the address to
       share (and its link form), the join rule (its owner sets it), the members with the key each goes by, and, for
       the room's operators on its HOST, one menu per member. A copy on another registry shows; it never moderates. -->
  <section class="rp" data-testid="room-panel">
    <ReadFailedNotice v-if="failed" dense :retry="load" />
    <template v-else-if="info">
      <button type="button" class="rp-head" :aria-expanded="open" data-testid="room-panel-toggle" @click="open = !open">
        <!-- V0670 70-C6: the logo the room shows (its own, else its organization's; a copy the one its host states) -->
        <img v-if="logoSrc" :src="logoSrc" alt="" class="rp-logo" data-testid="room-logo" @error="logoBroken = true" />
        <Icon v-else name="mdi:account-group" />
        <span class="rp-count" data-testid="room-member-count">{{ memberCountText(info.member_count, t, tp, 'ourstate.rooms.memberCount') }}</span>
        <span class="rp-rule" data-testid="room-rule">{{ ruleWords(info.join_rule) }}</span>
        <!-- V0669 T15 (C4): the room asks every agent in it for an active mTLS identity -->
        <span v-if="info.agent_mtls_required" class="rp-mtls" data-testid="room-mtls-badge"
              :title="t('ourstate.rooms.mtlsRule', 'Agents need an active mTLS identity to take part in this room')">
          <Icon name="mdi:lock" /> {{ t('ourstate.rooms.mtlsBadge', 'agents need mTLS') }}</span>
        <!-- V0674 74-AT: a room that keeps its files on its host says so, on the host and on every copy (a copy never fetches them) -->
        <span v-if="info.files_stay_on_host" class="rp-mtls" data-testid="room-files-badge"
              :title="t('ourstate.rooms.filesRule', 'This room keeps its files on its host: other registries do not copy them, so their members open them on the host')">
          {{ t('ourstate.rooms.filesBadge', 'files stay on the host') }}</span>
        <!-- V0670 70-C1 (design B0b): the organization that owns the room -->
        <span v-if="info.org" class="rp-org" data-testid="room-org-badge"><Icon name="mdi:domain" /> {{ info.org.name }}</span>
        <span v-if="!info.hosted_here" class="rp-hosted" data-testid="room-hosted-elsewhere">
          {{ tp('ourstate.rooms.hostedAt', 'hosted at {host}', { host: hostName }) }}</span>
        <Icon :name="open ? 'mdi:chevron-up' : 'mdi:chevron-down'" />
      </button>
      <!-- V0690 90-RM (C11): the room is offered to the viewer: it changes hands only on their yes -->
      <div v-if="info.offer?.mine" class="rp-offer" data-testid="room-offer">
        <span>{{ tp('ourstate.rooms.offer.mine', '{name} offers you this room. You would own it, and they stay as a moderator.', { name: ownerName }) }}</span>
        <button type="button" class="rp-btn" data-testid="room-offer-yes" :disabled="busy" @click="act('take_offer')">
          {{ t('ourstate.rooms.offer.take', 'Take it') }}</button>
        <button type="button" class="rp-btn" data-testid="room-offer-no" :disabled="busy" @click="act('refuse_offer')">
          {{ t('ourstate.rooms.offer.refuse', 'No, thank you') }}</button>
        <p v-if="error && !open" class="rp-error" data-testid="room-offer-error">{{ error }}</p>
      </div>
      <div v-if="open" class="rp-body">
        <div class="rp-addr">
          <span class="rp-label">{{ t('ourstate.rooms.address', 'Address to share') }}</span>
          <code data-testid="room-address">{{ info.address }}</code>
          <button type="button" class="rp-btn" data-testid="room-copy" @click="copy(info.address)">
            {{ copied ? t('ourstate.rooms.copied', 'Copied') : t('ourstate.rooms.copy', 'Copy') }}</button>
        </div>
        <p v-if="!info.hosted_here" class="rp-note rp-hosted-note" data-testid="room-hosted-note">
          {{ tp('ourstate.rooms.hostedAt', 'hosted at {host}', { host: hostName }) }}</p>
        <p class="rp-note">{{ t('ourstate.rooms.shareHow', 'Someone on another registry pastes this address under "Join a room" in OurChat there.') }}</p>
        <!-- V0690 90-RM (C1): invite by name, address or a link, for whoever may invite here -->
        <RoomInvite v-if="mayInvite" ref="inviteEl" :token="token" :conversation-id="conversationId" :members="info.members"
                    @invited="changed('invite')" />
        <!-- V0669 T15 (C4): the owner, on the host, asks every agent for an active mTLS identity, or stops asking (stopping is always possible) -->
        <!-- V0674 74-AT: where the room's files are kept, the owner's word on the host -->
        <div v-if="info.hosted_here && info.my_role === 'owner'" class="rp-mtls-ctl" data-testid="room-files-ctl">
          <button v-if="!info.files_stay_on_host" type="button" class="rp-btn" data-testid="room-files-host" :disabled="busy"
                  @click="act('files', undefined, 'host')">
            {{ t('ourstate.rooms.filesKeep', 'Keep this room\'s files on this registry') }}</button>
          <button v-else type="button" class="rp-btn" data-testid="room-files-copies" :disabled="busy" @click="act('files', undefined, 'copies')">
            {{ t('ourstate.rooms.filesLetCopies', 'Let other registries copy a file when their members open it') }}</button>
        </div>
        <!-- V0675 (the room's settings): the rule's state in words for every member, what an agent reads when refused, and for the owner on the host the control, with what
             turning it on would do said and confirmed first (the registry sends the sentence and who would be held: mtls_rule); stopping is always one press -->
        <div v-if="info.agent_mtls_required || isOwnerHere" class="rp-mtls-ctl" data-testid="room-mtls-ctl">
          <p class="rp-note" data-testid="room-mtls-state">{{ info.agent_mtls_required
            ? t('ourstate.rooms.mtlsStateOn', 'Every agent here needs an active mTLS identity to read or post. People are not asked.')
            : t('ourstate.rooms.mtlsStateOff', 'Agents here are not asked for an mTLS identity.') }}</p>
          <p v-if="info.agent_mtls_required && rule?.refusal" class="rp-note" data-testid="room-mtls-refusal">
            {{ t('ourstate.rooms.mtlsRefusalLead', 'An agent without one reads:') }} “{{ rule.refusal }}”</p>
          <template v-if="isOwnerHere">
            <template v-if="!info.agent_mtls_required">
              <button v-if="!confirming" type="button" class="rp-btn" data-testid="room-mtls-on"
                      :disabled="busy || !info.agent_mtls_allowed" @click="confirming = true">
                {{ t('ourstate.rooms.mtlsAsk', 'Ask every agent here for an active mTLS identity') }}</button>
              <div v-else class="rp-mtls-confirm" role="group" data-testid="room-mtls-confirm"
                   :aria-label="t('ourstate.rooms.mtlsConfirmAria', 'What turning the rule on does')">
                <p class="rp-note">{{ t('ourstate.rooms.mtlsConfirmLead', 'Turning this on asks every agent in this room for an active mTLS identity before it can read or post. People are not asked.') }}</p>
                <p v-if="rule && rule.would_hold && rule.would_hold.length" class="rp-note" data-testid="room-mtls-held-now">
                  {{ tp('ourstate.rooms.mtlsHeldNow', 'Held at once, because they have no active identity: {names}.', { names: rule.would_hold.join(', ') }) }}</p>
                <p v-else-if="rule && rule.would_hold" class="rp-note" data-testid="room-mtls-held-none">
                  {{ t('ourstate.rooms.mtlsHeldNone', 'No agent here would be held: every agent of this registry in the room has an active identity.') }}</p>
                <p v-else class="rp-note" data-testid="room-mtls-held-general">
                  {{ t('ourstate.rooms.mtlsHeldGeneral', 'An agent of this registry without an active mTLS identity is refused at once.') }}</p>
                <p v-if="rule && rule.remote_agents" class="rp-note" data-testid="room-mtls-remote">
                  {{ rule.remote_agents === 1
                    ? t('ourstate.rooms.mtlsRemoteOne', '1 agent of another registry is in this room: its registry is asked now, and it is held if the registry does not vouch for it.')
                    : tp('ourstate.rooms.mtlsRemote', '{n} agents of other registries are in this room: each one\'s registry is asked now, and an agent it does not vouch for is held.', { n: String(rule.remote_agents) }) }}</p>
                <p v-if="rule?.refusal" class="rp-note" data-testid="room-mtls-sentence">
                  {{ t('ourstate.rooms.mtlsRefusalLead', 'An agent without one reads:') }} “{{ rule.refusal }}”</p>
                <p class="rp-note">{{ t('ourstate.rooms.mtlsStopAnytime', 'You can stop asking at any time: the agents held then come back with their role.') }}</p>
                <button type="button" class="rp-btn" data-testid="room-mtls-confirm-on" :disabled="busy" @click="turnOn">
                  {{ t('ourstate.rooms.mtlsConfirmOn', 'Turn the rule on') }}</button>
                <button type="button" class="rp-btn" data-testid="room-mtls-cancel" :disabled="busy" @click="confirming = false">
                  {{ t('ourstate.rooms.mtlsCancel', 'Cancel') }}</button>
              </div>
            </template>
            <template v-else>
              <button type="button" class="rp-btn" data-testid="room-mtls-off" :disabled="busy" @click="act('mtls', undefined, 'off')">
                {{ t('ourstate.rooms.mtlsStop', 'Stop asking') }}</button>
              <p class="rp-note" data-testid="room-mtls-stop-note">{{ t('ourstate.rooms.mtlsStopNote', 'Stopping gives every agent the rule held its seat and role back: they come back at once.') }}</p>
            </template>
            <p v-if="!info.agent_mtls_required && !info.agent_mtls_allowed" class="rp-note" data-testid="room-mtls-reason">
              {{ t('ourstate.rooms.mtlsNotAllowed', 'The operator of this registry has switched the rule off, so a room here cannot ask for it.') }}</p>
          </template>
        </div>
        <!-- V0670 70-C1 (design B0b): the organization that owns the room keeps its approval cards and its board here; its
             owner, on the host, names its own organization or none -->
        <div class="rp-org-ctl" data-testid="room-org">
          <p v-if="info.org" class="rp-note" data-testid="room-org-note">
            {{ tp('ourstate.rooms.org.belongs', 'This room belongs to {org}: that organization decides its approval cards and keeps its board.', { org: info.org.name }) }}</p>
          <template v-if="info.hosted_here && info.my_role === 'owner'">
            <button v-if="info.org" type="button" class="rp-btn" data-testid="room-org-clear" :disabled="busy" @click="act('clear_org')">
              {{ t('ourstate.rooms.org.clear', 'Belongs to no organization') }}</button>
            <template v-else-if="(info.org_choices || []).length">
              <label class="rp-label" for="rp-org">{{ t('ourstate.rooms.org.name', 'The organization that owns this room') }}</label>
              <select id="rp-org" v-model="orgPick" :disabled="busy" data-testid="room-org-select">
                <option v-for="o in info.org_choices" :key="o.id" :value="o.id">{{ o.name }}</option>
              </select>
              <button type="button" class="rp-btn" data-testid="room-org-set" :disabled="busy || !orgPick"
                      @click="act('set_org', undefined, orgPick)">{{ t('ourstate.rooms.org.set', 'Name it') }}</button>
            </template>
            <p v-else class="rp-note" data-testid="room-org-none">
              {{ t('ourstate.rooms.org.noChoice', 'You own no organization to name here.') }}</p>
          </template>
        </div>
        <!-- V0670 70-C6: its owner, on the host, uploads the room's logo (a PNG or a JPEG of at most 256 KB, hosted here like an
             organization's) or removes it; without one the room shows its organization's -->
        <div v-if="info.hosted_here && info.my_role === 'owner'" class="rp-logo-ctl" data-testid="room-logo-ctl">
          <span id="rp-logo-words" class="rp-label">{{ t('ourstate.rooms.logo.label', "The room's logo (a PNG or a JPEG of at most 256 KB)") }}</span>
          <!-- the browser's own file button speaks the browser's language: it stays in reach of the keyboard, unseen -->
          <label class="rp-btn rp-file-btn" :class="{ off: busy }" for="rp-logo-file">
            {{ t('ourstate.rooms.logo.choose', 'Choose a picture') }}
            <input id="rp-logo-file" class="rp-file" type="file" accept="image/png,image/jpeg" :disabled="busy" data-testid="room-logo-file"
                   aria-describedby="rp-logo-words" @change="uploadLogo(($event.target as HTMLInputElement).files?.[0])" />
          </label>
          <button v-if="info.own_logo" type="button" class="rp-btn" data-testid="room-logo-clear" :disabled="busy" @click="act('clear_logo')">
            {{ t('ourstate.rooms.logo.clear', "Remove the room's own logo") }}</button>
        </div>
        <div v-if="info.i_moderate">
          <label class="rp-label" for="rp-rule">{{ t('ourstate.rooms.joinRule', 'Who may join') }}</label>
          <select id="rp-rule" :value="info.join_rule" :disabled="busy" data-testid="room-rule-select"
                  @change="act('rule', undefined, ($event.target as HTMLSelectElement).value)">
            <option v-for="r in JOIN_RULES" :key="r" :value="r">{{ ruleWords(r) }}</option>
          </select>
        </div>
        <!-- V0690 90-RM (C11, C12): name, topic, who may invite, shown in the search, a new owner -->
        <RoomOwnerControls v-if="isOwnerHere && !info.archived" :token="token" :conversation-id="conversationId" :info="info"
                           @changed="changed" />
        <ul ref="membersEl" class="rp-members" data-testid="room-members">
          <!-- V0672 72-W2: the same member as the side panel draws it (where a phone has no side panel): its face, where it is homed when
               that is another registry (a link to it there), and Message, Mention and Profile for a seated member -->
          <li v-for="m in info.members" :key="m.key" class="rp-member" :data-key="m.key" :data-testid="`room-member-${m.key}`">
            <OurStateIdentity :ptype="memberKind(m)" :pid="memberPid(m)" :fallback-name="m.name || ''" :stated-identity="m.identity || null"
                              size="xs" :data-testid="`room-member-face-${m.key}`" />
            <span>{{ m.name }}</span>
            <template v-if="memberHome(m, manifest)">
              <a v-if="memberProfile(m, manifest)" class="rp-tag rp-home" :href="memberProfile(m, manifest)?.external ? safeExternalUrl(memberProfile(m, manifest)?.href) : memberProfile(m, manifest)?.href" target="_blank"
                 rel="noopener noreferrer" :data-testid="`room-member-home-${m.key}`">
                {{ tp('ourstate.side.memberHomedOn', 'homed on {registry}', { registry: memberHome(m, manifest)?.name || '' }) }}</a>
              <span v-else class="rp-tag" :data-testid="`room-member-home-${m.key}`">
                {{ tp('ourstate.side.memberHomedOn', 'homed on {registry}', { registry: memberHome(m, manifest)?.name || '' }) }}</span>
            </template>
            <span v-else-if="m.remote" class="rp-tag">{{ t('ourstate.rooms.remote', 'another registry') }}</span>
            <span v-if="m.role === 'owner' || m.role === 'moderator'" class="rp-tag">{{ roleWords(m.role) }}</span>
            <span v-if="m.state === 'pending' && m.held_for_mtls" class="rp-tag rp-tag--wait" data-testid="room-held">{{ t('ourstate.rooms.mtlsHeld', 'waits for its registry to vouch') }}</span>
            <span v-else-if="m.state === 'pending' && m.role === 'invited'" class="rp-tag rp-tag--wait" data-testid="room-invited">{{ t('ourstate.rooms.invited', 'invited') }}</span>
            <span v-else-if="m.state === 'pending'" class="rp-tag rp-tag--wait">{{ t('ourstate.rooms.asks', 'asks to join') }}</span>
            <span v-if="m.mtls === 'lapsed'" class="rp-tag rp-tag--muted" data-testid="room-mtls-lapsed">{{ t('ourstate.rooms.mtlsLapsed', 'no active mTLS identity') }}</span>
            <span v-if="!m.can_post" class="rp-tag rp-tag--muted">{{ t('ourstate.rooms.muted', 'muted') }}</span>
            <span v-if="m.state === 'active'" class="rp-doors">
              <button v-if="m.key !== viewerKey" type="button" class="rp-btn" :data-testid="`room-member-dm-${m.key}`"
                      @click="emit('message', memberDm(m))">{{ t('ourstate.side.message', 'Message') }}</button>
              <button v-if="m.key !== viewerKey" type="button" class="rp-btn" :data-testid="`room-member-mention-${m.key}`"
                      @click="emit('mention', memberMention(m, info.members))">{{ t('ourstate.side.mention', 'Mention') }}</button>
              <a v-if="memberProfile(m, manifest)" class="rp-btn" :href="memberProfile(m, manifest)?.external ? safeExternalUrl(memberProfile(m, manifest)?.href) : memberProfile(m, manifest)?.href"
                 :target="memberProfile(m, manifest)?.external ? '_blank' : undefined"
                 :rel="memberProfile(m, manifest)?.external ? 'noopener noreferrer' : undefined"
                 :data-testid="`room-member-profile-${m.key}`">{{ t('ourstate.side.profile', 'Profile') }}</a>
            </span>
            <span v-if="info.i_moderate" class="rp-acts">
              <button v-for="a in actsOn(m, info.my_role, null)" :key="a" type="button" class="rp-btn"
                      :disabled="busy" :data-testid="`room-act-${a}`" @click="act(a, m.key)">{{ actWords(a) }}</button>
            </span>
          </li>
        </ul>
        <!-- V0690 90-RM (C11): the room's roles and its rule "no secrets", for older rooms too -->
        <RoomRoles v-if="info.hosted_here" :token="token" :conversation-id="conversationId" :members="seated" />
        <RoomSecretsRule v-if="info.hosted_here || info.no_secrets" :token="token" :conversation-id="conversationId"
                         :on="!!info.no_secrets" :may-set="isOwnerHere" @changed="changed('no_secrets')" />
        <!-- V0663: archive takes the room out of the lists and out of its owner's cap of 20 rooms, history kept and readable;
             close removes a room nobody has spoken in (a room with messages is archived instead) -->
        <p v-if="info.archived" class="rp-note" data-testid="room-archived-note">
          {{ t('ourstate.rooms.archivedNote', 'This room is archived: it can be read, not posted in.') }}</p>
        <div v-if="info.i_moderate && info.hosted_here" class="rp-lifecycle" data-testid="room-lifecycle">
          <button v-if="!info.archived" type="button" class="rp-btn" :disabled="busy" data-testid="room-archive" @click="act('archive')">
            {{ t('ourstate.rooms.archive', 'Archive this room') }}</button>
          <button v-else type="button" class="rp-btn" :disabled="busy" data-testid="room-unarchive" @click="act('unarchive')">
            {{ t('ourstate.rooms.unarchive', 'Unarchive this room') }}</button>
          <button type="button" class="rp-btn" :disabled="busy" data-testid="room-close" @click="closeIt">
            {{ t('ourstate.rooms.close', 'Close this room') }}</button>
          <p class="rp-note">{{ t('ourstate.rooms.lifecycleNote', 'Archiving takes the room out of your lists and out of your cap of 20 rooms; its history stays readable. Closing removes a room nobody has spoken in.') }}</p>
        </div>
        <p v-if="error" class="rp-error" data-testid="room-error">{{ error }}</p>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { chatApi, type RoomAction } from '@/services/api/chat'
import { JOIN_RULES, actsOn, type RoomMember } from '@/services/chat/rooms'
import { safeRoomLogo } from '@/services/chat/roomLogo'
import { useI18n } from '@/composables/useI18n'
import { memberCountText } from '@/services/memberCount'
import OurStateIdentity from '@/components/ourstate/OurStateIdentity.vue'
import RoomInvite from '@/components/ourstate/RoomInvite.vue'              // V0690 90-RM
import RoomOwnerControls from '@/components/ourstate/RoomOwnerControls.vue'
import RoomRoles from '@/components/ourstate/RoomRoles.vue'
import RoomSecretsRule from '@/components/ourstate/RoomSecretsRule.vue'
import { memberDm, memberHome, memberKind, memberMention, memberPid, memberProfile, type DmTarget } from '@/services/chat/roomMembers'
import { safeExternalUrl } from '@/utils/safeUrl'   // V0672 72-W2 fix-up: a profile on another registry is an address that registry wrote
import { useFrameManifest } from '@/composables/useFrameManifest'

// V0672 72-W2: whose row is the viewer's own (no Message or Mention there); a member's Message and Mention, for the thread to open or write
const props = withDefaults(defineProps<{ conversationId: string; token: string; viewerKey?: string }>(), { viewerKey: '' })
const emit = defineEmits<{ (e: 'acted', action: string): void; (e: 'closed'): void; (e: 'message', target: DmTarget): void
  (e: 'mention', label: string): void }>()
const { manifest } = useFrameManifest()
const { t, tp } = useI18n()

interface RoomInfo {
  address: string
  join_rule: string
  hosted_here: boolean
  host_registry: string | null
  i_moderate: boolean
  archived?: boolean
  /** V0669 T15 (C4): the room asks agents for an active mTLS identity; whether this registry lets its owner turn that on */
  agent_mtls_required?: boolean
  files_stay_on_host?: boolean          // V0674 74-AT: the room keeps its files on its host (its copies never fetch them)
  agent_mtls_allowed?: boolean
  /** V0675: the sentence an agent reads when refused, and for the owner while the rule is off who it would hold and how many agents of other registries are asked */
  mtls_rule?: { refusal: string; would_hold?: string[]; remote_agents?: number } | null
  /** V0670 70-C1 (design B0b): the organization that owns the room, and (its owner, on the host) the ones it may name */
  org?: { id: string; name: string } | null
  /** V0670 70-C6: the logo the room shows, and (on the host) whether it has one of its own */
  logo?: string | null
  own_logo?: boolean
  org_choices?: { id: string; name: string }[]
  my_role: string
  member_count: number
  members: RoomMember[]
  /** V0690 90-RM: the room's name and topic; who may invite and whether the viewer may; shown in "Find someone"; an open offer
      of the room (to its owner and to the member it is made to); the rule "no secrets" */
  title?: string | null
  topic?: string | null
  who_may_invite?: string | null
  can_invite?: boolean
  listed?: boolean
  offer?: { key: string; name?: string | null; mine: boolean; until: string } | null
  no_secrets?: boolean
}

const info = ref<RoomInfo | null>(null)
const failed = ref(false)
const open = ref(false)
const membersEl = ref<HTMLElement | null>(null)
const busy = ref(false)
const error = ref('')
const copied = ref(false)
const orgPick = ref('')
const logoBroken = ref(false)
const logoSrc = computed(() => (logoBroken.value ? null : safeRoomLogo(info.value?.logo || null)))
watch(() => info.value?.logo, () => { logoBroken.value = false })

const hostName = computed(() => {
  try { return new URL(String(info.value?.host_registry || '')).host } catch { return String(info.value?.host_registry || '') }
})

async function load() {
  failed.value = false
  try {
    info.value = await chatApi.roomInfo(props.token, props.conversationId)
    const choices = info.value?.org_choices || []
    if (!choices.some((o) => o.id === orgPick.value)) orgPick.value = choices[0]?.id || ''
  } catch {
    failed.value = true
  }
}

/* V0670 70-C6: the owner's upload; the registry reads the type from the bytes and answers the sentence of a refusal */
async function uploadLogo(file: File | null | undefined) {
  if (!file) return
  busy.value = true
  error.value = ''
  try {
    await chatApi.uploadRoomLogo(props.token, props.conversationId, file)
    emit('acted', 'set_logo')
    await load()
  } catch (e: any) {
    error.value = e?.detail || e?.message || t('ourstate.rooms.actFailed', 'That did not go through.')
  } finally {
    busy.value = false
  }
}

// V0675: turning the rule on is asked twice: the press opens what it would do, the confirmation sends the act
const confirming = ref(false)
const rule = computed(() => info.value?.mtls_rule || null)
const isOwnerHere = computed(() => !!info.value?.hosted_here && info.value?.my_role === 'owner')
/* V0690 90-RM */
const mayInvite = computed(() => !!info.value?.can_invite && !!info.value?.hosted_here && !info.value?.archived)
const seated = computed(() => (info.value?.members || []).filter((m) => m.state === 'active'))
const ownerName = computed(() => (info.value?.members || []).find((m) => m.role === 'owner')?.name || '')
const inviteEl = ref<InstanceType<typeof RoomInvite> | null>(null)
async function changed(action: string) {
  emit('acted', action)
  await load()
}
/** The composer's /invite in a room hosted here: open at the invite block. False where the viewer may not invite. */
async function openInvite(): Promise<boolean> {
  if (!mayInvite.value) return false
  open.value = true
  await nextTick()
  inviteEl.value?.focus()
  return true
}
async function showMembers() {
  open.value = true
  await nextTick()
  membersEl.value?.scrollIntoView?.({ block: 'nearest' })
}
async function turnOn() {
  await act('mtls', undefined, 'on')
  confirming.value = false
}

async function act(action: string, member?: string, value?: string) {
  busy.value = true
  error.value = ''
  try {
    await chatApi.roomAct(props.token, props.conversationId, { action: action as RoomAction, member, value })
    emit('acted', action)
    await load()
  } catch (e: any) {
    error.value = e?.detail || e?.message || t('ourstate.rooms.actFailed', 'That did not go through.')
  } finally {
    busy.value = false
  }
}

async function closeIt() {
  busy.value = true
  error.value = ''
  try {
    await chatApi.closeRoom(props.token, props.conversationId)
    emit('closed')
  } catch (e: any) {
    error.value = e?.detail || e?.message || t('ourstate.rooms.actFailed', 'That did not go through.')
  } finally {
    busy.value = false
  }
}

async function copy(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    copied.value = true
    setTimeout(() => { copied.value = false }, 1500)
  } catch { /* a browser that refuses the clipboard: the address is on screen to select */ }
}

function ruleWords(r: string) {
  return r === 'anyone' ? t('ourstate.rooms.ruleAnyone', 'anyone with the address joins')
    : r === 'request' ? t('ourstate.rooms.ruleRequest', 'joining asks the operators')
      : t('ourstate.rooms.ruleInvited', 'by invitation')
}
function roleWords(r: string) {
  return r === 'owner' ? t('ourstate.rooms.owner', 'owner') : t('ourstate.rooms.moderator', 'moderator')
}
function actWords(a: string) {
  const w: Record<string, string> = {
    accept: t('ourstate.rooms.actAccept', 'Accept'), decline: t('ourstate.rooms.actDecline', 'Decline'),
    mute: t('ourstate.rooms.actMute', 'Mute'),
    unmute: t('ourstate.rooms.actUnmute', 'Unmute'), remove: t('ourstate.rooms.actRemove', 'Remove'),
    ban: t('ourstate.rooms.actBan', 'Ban'), moderator: t('ourstate.rooms.actModerator', 'Make moderator'),
    unmoderator: t('ourstate.rooms.actUnmoderator', 'Remove moderator'),
  }
  return w[a] || a
}

onMounted(load)
watch(() => props.conversationId, load)
defineExpose({ load, openInvite, showMembers })
</script>

<style scoped>
.rp { border-bottom: 1px solid rgba(255,255,255,.08); padding: .35rem .75rem; }
.rp-logo { flex: none; width: 22px; height: 22px; border-radius: 50%; object-fit: cover; }
.rp-logo-ctl { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; margin: .5rem 0; }
.rp-head { display: flex; align-items: center; gap: .5rem; width: 100%; background: none; border: 0; color: inherit;
  font: inherit; font-size: .82rem; cursor: pointer; padding: .2rem 0; text-align: left; }
.rp-count { font-weight: 600; white-space: nowrap; flex: none; }
.rp-rule, .rp-hosted { color: #8b96a5; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rp-rule { flex: 1 1 0; }
/* V0669 T11 (finding 7): at a phone's width the head is ONE line (members, the rule); where the room is hosted moves into the opened body, never a fourth column */
.rp-hosted-note { display: none; }
@media (max-width: 480px) {
  .rp-hosted { display: none; }
  .rp-hosted-note { display: block; }
}
.rp-body { display: flex; flex-direction: column; gap: .5rem; padding: .4rem 0 .2rem; font-size: .82rem;
  max-height: clamp(10rem, calc(100vh - 36rem), 36rem); max-height: clamp(10rem, calc(100dvh - 36rem), 36rem); overflow-y: auto; }   /* V0690 90-RM: the panel scrolls; the thread below it keeps its room */
.rp-offer { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; font-size: .82rem; margin: .3rem 0; padding: .45rem .6rem;
  border: 1px solid #c9a227; border-radius: .5rem; }
.rp-offer .rp-error { flex-basis: 100%; }
.rp-addr { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; }
.rp-addr code { word-break: break-all; font-size: .76rem; }
.rp-label { color: #8b96a5; }
.rp-note { margin: 0; color: #8b96a5; font-size: .76rem; }
.rp-mtls { flex: none; display: inline-flex; align-items: center; gap: 3px; font-size: .72rem; color: #b6c0cc; border: 1px solid rgba(255,255,255,.18); border-radius: 999px; padding: 0 .4rem; }
.rp-mtls-ctl { display: flex; flex-direction: column; gap: .3rem; align-items: flex-start; }
.rp-mtls-confirm { display: flex; flex-direction: column; gap: .4rem; align-items: flex-start; max-width: 38rem; padding: .6rem .75rem; border: 1px solid rgba(255,255,255,.18); border-radius: .5rem; background: rgba(255,255,255,.04); }
.rp-org { flex: none; display: inline-flex; align-items: center; gap: 3px; font-size: .72rem; color: #b6c0cc; border: 1px solid rgba(255,255,255,.18); border-radius: 999px; padding: 0 .4rem; max-width: 14rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rp-org-ctl { display: flex; flex-direction: column; gap: .3rem; align-items: flex-start; }
.rp-lifecycle { display: flex; flex-wrap: wrap; gap: .4rem; align-items: center; }   /* V0663 */
.rp-members { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: .3rem; }
.rp-member { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; }
.rp-home { color: inherit; text-decoration: none; }
a.rp-home:hover, a.rp-home:focus-visible { text-decoration: underline; }
.rp-doors { display: inline-flex; flex-wrap: wrap; gap: .3rem; }
.rp-tag { font-size: .7rem; border: 1px solid rgba(255,255,255,.18); border-radius: 999px; padding: 0 .4rem; color: #b6c0cc; }
.rp-tag--wait { border-color: #c9a227; color: #e2c35a; }
.rp-tag--muted { border-color: #8b96a5; }
.rp-acts { display: inline-flex; gap: .25rem; margin-left: auto; }
.rp-btn { font-size: .74rem; padding: .1rem .45rem; border-radius: 6px; border: 1px solid rgba(255,255,255,.22);
  background: transparent; color: inherit; cursor: pointer; }
.rp-btn:disabled { opacity: .5; cursor: default; }
.rp-file-btn { position: relative; display: inline-flex; align-items: center; min-height: 24px; }
.rp-file-btn.off { opacity: .5; cursor: default; }
.rp-file-btn:focus-within { outline: 2px solid #e2c35a; outline-offset: 2px; }
.rp-file { position: absolute; width: 1px; height: 1px; opacity: 0; overflow: hidden; }
.rp-error { margin: 0; color: #f08a8a; }
</style>
