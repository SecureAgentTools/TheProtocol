<!-- V0677 77-LA (design sessionlogs2026/DESIGN_2026-11-25_CHAT_LINK.md, part 4): "Add a session" on an organization, in one pass.
     A role template (lead, code, test, release, watch) fills the agent's wake mode and wake rules in each of the organization's
     rooms; the owner's signed-in console sets them through the existing PUT /chat/conversations/{id}/wake (where the room's owner
     sets another member's, never a key), and the pass ends in one connector address, and in the runner's command once the registry
     hands out its single-use invite. The rules count as set only when the registry's answer echoes them (services/chat/addSession).
     It changes no authority: the agent's spend limits stay on its access page.
     77-SI: the invite is the registry's (POST /chat/session-invites, 15 minutes, once), asked only where its registry-config says
     it hands them out, for the signed-in developer's own agents; a refusal is shown by its name; a room where the agent holds no
     seat yet gets it when the runner redeems the invite (with the role's wake mode); the command names this registry. -->
<template>
  <section class="asp" data-testid="add-session">
    <h3 class="asp-h">{{ t('addSession.title', 'Add a session') }}</h3>
    <p class="asp-muted">{{ t('addSession.lede', "One of the organization's agents, its rooms and what wakes it there, in one pass. It ends in the address the session connects to.") }}</p>

    <div class="asp-grid">
      <label class="asp-field">{{ t('addSession.role', 'Role') }}
        <select v-model="role" data-testid="as-role" @change="applyTemplate">
          <option v-for="r in SESSION_ROLES" :key="r" :value="r">{{ roleWord(r) }}</option>
        </select>
      </label>
      <label class="asp-field">{{ t('addSession.agent', 'Agent') }}
        <select v-model="agentDid" data-testid="as-agent">
          <option value="" disabled>{{ t('addSession.pickAgent', 'Choose an agent') }}</option>
          <option v-for="a in offered" :key="a.did" :value="a.did">{{ a.name || a.did }}</option>
        </select>
        <span v-if="othersHidden" class="asp-muted" data-testid="as-others-hidden">{{ t('addSession.ownOnly', "Only your own agents: another member's agent gets its session from its owner.") }}</span>
      </label>
      <label class="asp-field">{{ t('addSession.mode', 'Wake mode') }}
        <select v-model="mode" data-testid="as-mode">
          <option value="listen">{{ t('addSession.modeListen', 'listen: every line meant for it') }}</option>
          <option value="on-call">{{ t('addSession.modeOnCall', 'on call: only when named') }}</option>
          <option value="off">{{ t('addSession.modeOff', 'off') }}</option>
        </select>
      </label>
      <label class="asp-field">{{ t('addSession.gather', 'Gather lines for (seconds)') }}
        <input v-model.number="rules.gather_seconds" type="number" min="0" max="3600" data-testid="as-gather" />
      </label>
      <label class="asp-field">{{ t('addSession.budget', 'At most wakes an hour') }}
        <input v-model.number="rules.budget_per_hour" type="number" min="1" max="120" data-testid="as-budget" />
      </label>
      <label class="asp-field">{{ t('addSession.quiet', 'Quiet hours (HH:MM-HH:MM, UTC)') }}
        <input v-model.trim="quietText" type="text" placeholder="22:00-07:00" data-testid="as-quiet" />
      </label>
    </div>
    <p class="asp-muted">{{ t('addSession.ownerLines', "The organization owner's lines and approval cards always pass a spent budget and quiet hours. The agent's spend limits stay on its access page.") }}</p>

    <fieldset class="asp-rooms">
      <legend>{{ t('addSession.rooms', 'Rooms') }}</legend>
      <p v-if="roomsFailed" class="asp-muted" data-testid="as-rooms-failed">{{ t('addSession.roomsFailed', "The organization's rooms could not be read just now.") }}</p>
      <p v-else-if="roomsRead && !rooms.length" class="asp-muted" data-testid="as-rooms-none">{{ t('addSession.roomsNone', 'This organization has no room yet.') }}</p>
      <label v-for="r in rooms" :key="r.id" class="asp-room" :data-testid="`as-room-${r.id}`">
        <input v-model="chosen" type="checkbox" :value="r.id" /> {{ r.title || r.id }}
      </label>
    </fieldset>

    <p v-if="ruleProblems.length" class="asp-warn" data-testid="as-rule-problems">{{ t('addSession.rulesOut', 'A wake rule is out of bounds: a gather window of 0 to 3600 seconds, 1 to 120 wakes an hour, quiet hours as HH:MM-HH:MM.') }}</p>
    <button type="button" class="asp-btn" data-testid="as-apply" :disabled="!canApply" @click="apply">
      {{ busy ? t('addSession.applying', 'Adding…') : t('addSession.apply', 'Add the session') }}</button>

    <ul v-if="results.length" class="asp-results">
      <li v-for="r in results" :key="r.room" :data-testid="`as-result-${r.room}`">{{ r.text }}</li>
    </ul>

    <div v-if="done" class="asp-end" data-testid="as-end">
      <p class="asp-muted">{{ t('addSession.connectorLede', 'Connect the session through MCP alone, with its agent credential, at:') }}</p>
      <code class="asp-code" data-testid="as-connector">{{ connector }}</code>
      <template v-if="command">
        <p class="asp-muted">{{ minutes === null ? t('addSession.commandLedeOnce', 'Or start the runner on its machine. The invite works once:')
          : tp('addSession.commandLedeMinutes', 'Or start the runner on its machine. The invite works once, within {n} minutes:', { n: minutes }) }}</p>
        <code class="asp-code" data-testid="as-command">{{ command }}</code>
      </template>
      <p v-else-if="inviteState === 'refused'" class="asp-warn" data-testid="as-invite-refused" :data-code="refusal?.code || ''">
        {{ refusal?.code ? tp('addSession.inviteRefusedCode', "The registry refused the runner's invite: {code}: {why}", { code: refusal.code, why: refusal.sentence })
          : tp('addSession.inviteRefused', "The registry refused the runner's invite: {why}", { why: refusal?.sentence || '' }) }}</p>
      <p v-else-if="inviteState === 'off'" class="asp-muted" data-testid="as-invites-off">{{ t('addSession.invitesOff', 'This registry hands out no session invites (they are switched off here), so the connector above is the way in.') }}</p>
      <p v-else-if="inviteState === 'unread'" class="asp-muted" data-testid="as-invites-unread">{{ t('addSession.invitesUnread', 'Whether this registry hands out session invites could not be read just now; the connector above is the way in.') }}</p>
      <p v-else class="asp-muted" data-testid="as-command-waits">{{ t('addSession.commandWaits', "The runner's command comes when this registry hands out a session invite; until then the connector above is the way in.") }}</p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { chatApi, type WakeMode } from '@/services/api/chat'
import { readAccessToken } from '@/services/accessToken'
import { useAuthStore } from '@/stores/auth'
import { useI18n } from '@/composables/useI18n'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import {
  SESSION_ROLES, ROLE_TEMPLATES, templateFor, checkRules, connectorAddress, memberKeyFor, rulesTook, runnerCommand, refusalOf,
  minutesLeft, ownAgents, type SessionRole, type WakeRules,
} from '@/services/chat/addSession'

const props = defineProps<{ orgId: string; agents: Array<{ did: string; name?: string | null; owner_developer_id?: number | null }> }>()
const { t, tp } = useI18n()
const auth = useAuthStore() as any
const token = () => auth.token || readAccessToken() || ''

const role = ref<SessionRole>('lead')
const agentDid = ref('')
const mode = ref<WakeMode>('listen')
const rules = reactive<WakeRules>({ gather_seconds: null, budget_per_hour: null, quiet_hours: null })
const quietText = ref('')
const profile = ref('session')
const rooms = ref<Array<{ id: string; title: string }>>([])
const roomsRead = ref(false)
const roomsFailed = ref(false)
const chosen = ref<string[]>([])
const busy = ref(false)
const done = ref(false)
const command = ref<string | null>(null)
const minutes = ref<number | null>(null)
const inviteState = ref<'' | 'issued' | 'refused' | 'off' | 'unread'>('')
const refusal = ref<{ code: string | null; sentence: string } | null>(null)
const results = ref<Array<{ room: string; text: string }>>([])
const { config, readOk, readFailed } = useRegistryConfig()
/** the registry hands out session invites (77-SI): its own answer, never assumed */
const invitesOn = computed(() => readOk.value && config.value.chat_session_invites_enabled === true)
const myId = computed<number | null>(() => {
  const id = Number((auth.user as any)?.id ?? (auth.user as any)?.developer_id)
  return Number.isFinite(id) ? id : null
})
/** with invites on, only the signed-in developer's own agents: the registry issues an invite for its owner alone */
const offered = computed(() => invitesOn.value ? ownAgents(props.agents, myId.value) : props.agents)
const othersHidden = computed(() => invitesOn.value && offered.value.length < props.agents.length)

function applyTemplate() {
  const tpl = templateFor(role.value)
  mode.value = tpl.wake_mode
  Object.assign(rules, tpl.rules)
  quietText.value = tpl.rules.quiet_hours || ''
  profile.value = tpl.profile
}
applyTemplate()

const asked = computed<WakeRules>(() => ({
  gather_seconds: rules.gather_seconds === null || (rules.gather_seconds as any) === '' ? null : Number(rules.gather_seconds),
  budget_per_hour: rules.budget_per_hour === null || (rules.budget_per_hour as any) === '' ? null : Number(rules.budget_per_hour),
  quiet_hours: quietText.value ? quietText.value : null,
}))
const ruleProblems = computed(() => checkRules(asked.value))
const canApply = computed(() => !busy.value && !!agentDid.value && chosen.value.length > 0 && !ruleProblems.value.length)
const connector = computed(() => connectorAddress(window.location.origin, profile.value))

function roleWord(r: SessionRole): string {
  return r === 'lead' ? t('addSession.roleLead', 'lead') : r === 'code' ? t('addSession.roleCode', 'code')
    : r === 'test' ? t('addSession.roleTest', 'test') : r === 'release' ? t('addSession.roleRelease', 'release') : t('addSession.roleWatch', 'watch')
}

async function loadRooms() {
  roomsRead.value = roomsFailed.value = false
  try {
    const r = await chatApi.orgRooms(token())
    rooms.value = (r?.rooms || []).filter((x: any) => x?.org_id === props.orgId && x?.conversation_id)
      .map((x: any) => ({ id: String(x.conversation_id), title: String(x.title || x.name || '') }))
    chosen.value = rooms.value.map((x) => x.id)
    roomsRead.value = true
  } catch {
    roomsFailed.value = true
  }
}

async function apply() {
  if (!canApply.value) return
  busy.value = true
  done.value = false
  results.value = []
  const did = agentDid.value
  const want = asked.value
  for (const room of chosen.value) {
    const title = rooms.value.find((x) => x.id === room)?.title || room
    try {
      const m = await chatApi.roomMembers(token(), room)
      const key = memberKeyFor(m?.members, did)
      if (!key) {
        results.value.push({ room, text: invitesOn.value
          ? tp('addSession.result.seatByInvite', "{room}: no seat yet; the runner's invite makes it, with the {role} role's wake mode ({mode})",
            { room: title, role: roleWord(role.value), mode: ROLE_TEMPLATES[role.value].wake_mode })
          : tp('addSession.result.notSeated', '{room}: the agent is not seated in this room; seat it, then add the session again', { room: title }) })
        continue
      }
      const answer = await chatApi.setWakeMode(token(), room, mode.value, key, want)
      const took = rulesTook(answer, want)
      results.value.push({ room, text: took === 'set'
        ? tp('addSession.result.set', '{room}: wake mode set, wake rules set', { room: title })
        : took === 'mode-only'
          ? tp('addSession.result.modeOnly', "{room}: wake mode set; the wake rules wait for this registry's release that keeps them", { room: title })
          : tp('addSession.result.differs', '{room}: wake mode set; the registry kept other wake rules than asked', { room: title }) })
    } catch (e: any) {
      results.value.push({ room, text: tp('addSession.result.refused', '{room}: refused: {why}', { room: title, why: String(e?.detail || e?.message || '') }) })
    }
  }
  command.value = null
  minutes.value = null
  refusal.value = null
  inviteState.value = ''
  if (!invitesOn.value) {
    inviteState.value = readFailed.value || !readOk.value ? 'unread' : 'off'   // never asked where the registry hands out none
  } else {
    try {
      const inv = await chatApi.sessionInvite(token(), { agent_did: did, role: role.value, rooms: [...chosen.value] })
      command.value = runnerCommand(inv?.invite, window.location.origin)
      minutes.value = minutesLeft(inv?.expires_at)
      inviteState.value = command.value ? 'issued' : ''
    } catch (e: any) {
      refusal.value = refusalOf(e)
      inviteState.value = 'refused'
    }
  }
  done.value = true
  busy.value = false
}

onMounted(() => { void loadRooms() })
</script>

<style scoped>
.asp { display: flex; flex-direction: column; gap: 10px; padding: 10px 12px; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.14)); border-radius: 8px; }
.asp-h { margin: 0; font-size: 0.95rem; letter-spacing: 0.04em; }
.asp-muted { margin: 0; opacity: 0.75; font-size: 0.9em; }
.asp-warn { margin: 0; color: var(--nc-warning, #e0b050); font-size: 0.9em; }
.asp-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 8px 12px; }
.asp-field { display: flex; flex-direction: column; gap: 4px; font-size: 0.85em; }
.asp-field select, .asp-field input { min-height: 36px; font: inherit; color: inherit; background: transparent;
  border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.3)); border-radius: 6px; padding: 0 8px; }
.asp-rooms { border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.14)); border-radius: 6px; display: flex; flex-wrap: wrap; gap: 6px 14px; }
.asp-room { display: flex; align-items: center; gap: 6px; }
.asp-btn { align-self: flex-start; min-height: 40px; padding: 0 14px; border-radius: 8px; cursor: pointer;
  border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.3)); background: transparent; color: inherit; font: inherit; }
.asp-btn:disabled { opacity: 0.5; cursor: default; }
.asp-results { margin: 0; padding-left: 18px; font-size: 0.9em; }
.asp-end { display: flex; flex-direction: column; gap: 6px; }
.asp-code { display: block; padding: 6px 8px; border-radius: 6px; background: rgba(128, 128, 128, 0.12); overflow-wrap: anywhere; }
</style>
