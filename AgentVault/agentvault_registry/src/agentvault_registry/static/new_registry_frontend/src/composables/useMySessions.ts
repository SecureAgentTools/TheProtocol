/**
 * V0692 92-SP3: the owner's own sessions for the chat: read once, then the pushes of the chat's socket, read again after a
 * reconnect, when the window comes back and every two minutes (the status lines are not pushed). Ages are counted on the
 * registry's clock. A read that fails leaves what stands: it ages into "no report since" and never reads as "none".
 */
import { computed, onBeforeUnmount, onMounted, ref, watch, type Ref } from 'vue'
import { readMySessions, type SessionAgent, type SessionsChanged } from '@/services/api/agentSessions'
import { buildSessions } from '@/services/chat/sessionsView'

const READ_EVERY_MS = 120_000
const TICK_MS = 15_000

export function useMySessions(token: Ref<string>) {
  const agents = ref<SessionAgent[]>([])
  const offset = ref(0)                   // the registry's clock minus this device's
  const tick = ref(Date.now())
  let seq = 0

  async function load() {
    const t = token.value
    if (!t) return
    const mine = ++seq
    try {
      const r = await readMySessions(t)
      if (mine !== seq || t !== token.value) return
      offset.value = (Date.parse(r.now) || Date.now()) - Date.now()
      tick.value = Date.now()
      agents.value = Array.isArray(r.agents) ? r.agents : []
    } catch { /* what stands stays */ }
  }

  /** One role's new form (the push `sessions.changed`). */
  function apply(data: SessionsChanged | null | undefined) {
    const role = data?.role
    if (!data?.did || !role?.form) return
    const list = agents.value.slice()
    const at = list.findIndex((a) => a.did === data.did)
    if (at < 0) {
      list.push({ did: data.did, name: data.name ?? null, icon_url: data.icon_url ?? null, status: null, roles: [role] })
    } else {
      const agent = { ...list[at] }
      if (data.name) agent.name = data.name
      const i = agent.roles.findIndex((r) => r.role === role.role)
      agent.roles = i < 0 ? [...agent.roles, role] : agent.roles.map((r, n) => (n === i ? role : r))
      list[at] = agent
    }
    tick.value = Date.now()
    agents.value = list
  }

  const view = computed(() => buildSessions(agents.value, tick.value + offset.value))
  const names = computed(() => new Map(agents.value.map((a) => [a.did, String(a.name || '')])))
  const now = computed(() => tick.value + offset.value)

  let ticker: ReturnType<typeof setInterval> | null = null
  let reader: ReturnType<typeof setInterval> | null = null
  const onFocus = () => { void load() }
  onMounted(() => {
    void load()
    ticker = setInterval(() => { tick.value = Date.now() }, TICK_MS)
    reader = setInterval(() => { void load() }, READ_EVERY_MS)
    window.addEventListener('focus', onFocus)
  })
  onBeforeUnmount(() => {
    seq++
    if (ticker) clearInterval(ticker)
    if (reader) clearInterval(reader)
    window.removeEventListener('focus', onFocus)
  })
  watch(token, () => { agents.value = []; void load() })

  return { view, names, now, agents, apply, reload: load }
}
