import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { ref } from 'vue'

/**
 * V0672 72-W2 (order gwo_a420167ad4815d2fdf12bdd0; the report in the work room, seq 627, two screenshots): a room's members in the side panel wear the face they wear
 * everywhere else, say who is homed on another registry (and link to it there), show an agent's status where the room's organization reads one, and
 * have Message, Mention and Profile, here and elsewhere, people and agents. BASE (V0671): the rows are plain names; the only mark of a foreign member is
 * the text "on <host>"; no face, no status, no door.
 */
const h = vi.hoisted(() => ({ roomInfo: vi.fn(), resolve: vi.fn(), manifest: null as any }))
vi.mock('@/services/api/chat', () => ({ chatApi: { roomInfo: h.roomInfo } }))
vi.mock('@/services/api/organizationService', () => ({ organizationService: { getOrgPresence: vi.fn() } }))
vi.mock('@/services/chat/participants', () => ({
  principalKey: (p: string, id: string | number) => `${p === 'developer' ? 'dev' : 'agt'}:${String(id).toLowerCase()}`,
  peekIdentity: () => null,
  resolveIdentity: h.resolve,
}))
vi.mock('@/composables/useFrameManifest', () => ({ useFrameManifest: () => ({ manifest: ref(h.manifest) }) }))

import ChatSidePanel from './ChatSidePanel.vue'
import RoomPanel from './RoomPanel.vue'
import OurStateIdentity from './OurStateIdentity.vue'
import UserAvatar from '@/components/common/UserAvatar.vue'

const LEAD = 'did:theprotocol:eu.theprotocol.cloud:8db7b75e-6d87-4a1e-b530-42effe5787ab'
const CODE_SZ = 'did:theprotocol:shenzhen.op.theprotocol.cloud:0000000c-0000-4000-8000-00000000c0de'
const SZ = 'https://shenzhen.op.theprotocol.cloud'
const entry = (key: string, display: string, url: string, role: 'frame' | 'operator') => ({
  key, name: key, display_name: display, trust_domain: null, role, parent: null, public_url: url, console_url: url, currency: null,
  currency_name: null, theme: null, icon_url: null, ledger_ws: null, tier: null, verified: true })
const MANIFEST = { manifest_version: 1, multi_frame: true, self: entry('eu', 'EU', 'https://eu.theprotocol.cloud', 'frame'),
  peers: [entry('shenzhen', 'Shenzhen', SZ, 'operator')] }

const lead = { key: `agt:${LEAD}`, name: 'session-lead', role: 'owner', state: 'active', remote: false, ptype: 'agent', pid: LEAD,
  presence: { status: { text: 'reviewing 72-W2', expires_at: '2099-01-01T00:00:00Z' }, last_active_at: '2026-11-22T11:00:00Z' } }
const watch = { key: 'agt:did:theprotocol:eu.theprotocol.cloud:5e55-0000', name: 'session-watch', role: 'member', state: 'active', remote: false,
  ptype: 'agent', pid: 'did:theprotocol:eu.theprotocol.cloud:5e55-0000', presence: { status: null, last_active_at: null } }
const commander = { key: 'dev:6', name: 'Commander', role: 'member', state: 'active', remote: false, ptype: 'developer', pid: 6, handle: 'commander' }
const codeSz = { key: `${CODE_SZ}@${SZ}`, name: 'session-code-sz', role: 'member', state: 'active', remote: true, ptype: 'remote',
  pid: `${CODE_SZ}@${SZ}`, home: SZ }
const szAdmin = { key: `cloud-op-shenzhen-admin@${SZ}`, name: 'cloud-op-shenzhen-admin', role: 'member', state: 'active', remote: true,
  ptype: 'remote', pid: `cloud-op-shenzhen-admin@${SZ}`, home: SZ, identity: { flare_tier: 'sovereign' } }
const plain = { key: 'agt:did:theprotocol:eu.theprotocol.cloud:fade-0000', name: 'no-face', role: 'member', state: 'active', remote: false }
const info = (members: unknown[]) => ({ join_rule: 'invited', hosted_here: true, host_registry: null, org: { id: 'org1', name: 'TheProtocol Sessions' },
  members, member_count: members.length })

async function panel(members: unknown[], viewerKey = 'dev:6') {
  h.roomInfo.mockResolvedValue(info(members))
  const w = mount(ChatSidePanel, { props: { orgId: '', viewerKey, roomId: 'room1', token: 'tok', showApprovals: false },
    global: { stubs: { Icon: true } } })
  await flushPromises()
  if (!w.find('[data-testid="csp-room-members"]').exists()) {
    const toggle = w.find('[data-testid="csp-room-toggle"]')
    if (toggle.exists()) { await toggle.trigger('click'); await flushPromises() }
  }
  return w
}
async function roomPanel(members: unknown[]) {
  h.roomInfo.mockResolvedValue({ ...info(members), address: 'room:room1@https://eu.theprotocol.cloud', i_moderate: false, my_role: 'member' })
  const w = mount(RoomPanel, { props: { conversationId: 'room1', token: 'tok', viewerKey: 'dev:6' }, global: { stubs: { Icon: true } } })
  await flushPromises()
  await w.find('[data-testid="room-panel-toggle"]').trigger('click')
  return w
}
const row = (w: ReturnType<typeof mount>, key: string) => w.find(`[data-testid="csp-member-${key}"]`)
const faceOf = (w: ReturnType<typeof mount>, key: string) =>
  w.findAllComponents(OurStateIdentity).find((c) => c.attributes('data-testid') === `csp-member-face-${key}`)

describe("a room's members in the side panel", () => {
  beforeEach(() => {
    localStorage.clear()
    h.roomInfo.mockReset(); h.resolve.mockReset()
    h.manifest = MANIFEST
    h.resolve.mockImplementation(async (ptype: string, id: string | number, name: string) => ({
      key: `${ptype}:${id}`, ptype, name, resolved: true, trackRecord: null,
      avatarUrl: String(id) === LEAD ? '/static/logos/lead.png' : null,
      user: String(id) === LEAD ? { flare_tier: 'sovereign' } : null }))
  })

  it('a member homed here wears its face, its status, and Message, Mention and Profile here', async () => {
    const w = await panel([lead, watch, commander])
    const r = row(w, lead.key)
    expect(r.attributes('data-homed')).toBe('here')
    const face = faceOf(w, lead.key)
    expect(face?.props()).toMatchObject({ ptype: 'agent', pid: LEAD, fallbackName: 'session-lead' })
    expect(face?.findComponent(UserAvatar).props()).toMatchObject({ avatarUrl: '/static/logos/lead.png', user: { flare_tier: 'sovereign' } })
    expect(r.find('[data-testid^="csp-member-home-"]').exists()).toBe(false)
    expect(r.find(`[data-testid="csp-member-status-${lead.key}"]`).text()).toBe('reviewing 72-W2')
    expect(row(w, watch.key).find(`[data-testid="csp-member-status-${watch.key}"]`).text()).toBe('away')
    expect(row(w, commander.key).find('[data-testid^="csp-member-status-"]').exists()).toBe(false)   // a person: no status is invented
    expect(r.find(`[data-testid="csp-member-profile-${lead.key}"]`).attributes('href')).toBe(`#/agent-profile/${encodeURIComponent(LEAD)}`)
    await r.find(`[data-testid="csp-member-dm-${lead.key}"]`).trigger('click')
    await r.find(`[data-testid="csp-member-mention-${lead.key}"]`).trigger('click')
    expect(w.emitted('message')?.[0]?.[0]).toEqual({ did: LEAD, name: 'session-lead', spec: { ptype: 'agent', agent_did: LEAD } })
    expect(w.emitted('mention')?.[0]?.[0]).toBe('session-lead')
    // a person here: the profile by handle, a mention by handle, and no Message or Mention on the viewer's own row
    const me = row(w, commander.key)
    expect(me.find(`[data-testid="csp-member-profile-${commander.key}"]`).attributes('href')).toBe('#/ourchat?profile=commander')
    expect(me.find('[data-testid^="csp-member-dm-"]').exists()).toBe(false)
    expect(me.find('[data-testid^="csp-member-mention-"]').exists()).toBe(false)
  })

  it('a member homed elsewhere is marked with its registry, links to itself there, and has the same doors', async () => {
    const w = await panel([codeSz, szAdmin, commander], 'agt:someone-else')
    const r = row(w, codeSz.key)
    expect(r.attributes('data-homed')).toBe('elsewhere')
    expect(faceOf(w, codeSz.key)?.props()).toMatchObject({ ptype: 'remote', pid: codeSz.key })
    expect(h.resolve).toHaveBeenCalledWith('agent', CODE_SZ, 'session-code-sz')                    // its mirrored card's face
    const home = r.find(`[data-testid="csp-member-home-${codeSz.key}"]`)
    expect(home.text()).toBe('homed on Shenzhen')
    expect(home.attributes('href')).toBe(`${SZ}/#/agent-profile/${encodeURIComponent(CODE_SZ)}`)
    expect(home.attributes('target')).toBe('_blank')
    const profile = r.find(`[data-testid="csp-member-profile-${codeSz.key}"]`)
    expect(profile.attributes('href')).toBe(home.attributes('href'))
    expect(r.find('[data-testid^="csp-member-status-"]').exists()).toBe(false)                    // its home publishes none
    await r.find(`[data-testid="csp-member-dm-${codeSz.key}"]`).trigger('click')
    expect(w.emitted('message')?.[0]?.[0]).toEqual({ did: codeSz.key, name: 'session-code-sz', spec: { ptype: 'agent', remote_key: codeSz.key } })
    await r.find(`[data-testid="csp-member-mention-${codeSz.key}"]`).trigger('click')
    expect(w.emitted('mention')?.[0]?.[0]).toBe('session-code-sz')
    // a person homed elsewhere: the identity their home states, their profile there, a thread by their address, a mention by their handle
    const p = row(w, szAdmin.key)
    expect(faceOf(w, szAdmin.key)?.props()).toMatchObject({ ptype: 'remote', statedIdentity: { flare_tier: 'sovereign' } })
    expect(p.find(`[data-testid="csp-member-profile-${szAdmin.key}"]`).attributes('href')).toBe(`${SZ}/#/ourchat?profile=cloud-op-shenzhen-admin`)
    await p.find(`[data-testid="csp-member-dm-${szAdmin.key}"]`).trigger('click')
    expect(w.emitted('message')?.[1]?.[0]).toEqual({ did: szAdmin.key, name: 'cloud-op-shenzhen-admin',
                                                    spec: { ptype: 'developer', remote_key: szAdmin.key } })
    await p.find(`[data-testid="csp-member-mention-${szAdmin.key}"]`).trigger('click')
    expect(w.emitted('mention')?.[1]?.[0]).toBe('cloud-op-shenzhen-admin')
  })

  it('a home the manifest does not know is named by its host and linked at its own origin', async () => {
    h.manifest = null
    const w = await panel([codeSz])
    const home = row(w, codeSz.key).find(`[data-testid="csp-member-home-${codeSz.key}"]`)
    expect(home.text()).toBe('homed on shenzhen.op.theprotocol.cloud')
    expect(home.attributes('href')).toBe(`${SZ}/#/agent-profile/${encodeURIComponent(CODE_SZ)}`)
  })

  it('the control: a member with no face data and no kind from the server still shows the plain face, never a blank', async () => {
    const w = await panel([plain])
    const r = row(w, plain.key)
    expect(faceOf(w, plain.key)?.props()).toMatchObject({ ptype: 'agent', pid: 'did:theprotocol:eu.theprotocol.cloud:fade-0000' })
    expect(faceOf(w, plain.key)?.findComponent(UserAvatar).props()).toMatchObject({ avatarUrl: null, user: null, displayName: 'no-face' })
    expect(r.find('img.ua-img').exists()).toBe(false)
    expect(r.find('.ua-initials').text()).toBe('N')                                  // the initial: the plain face
    expect(r.find(`[data-testid="csp-member-profile-${plain.key}"]`).exists()).toBe(true)
    expect(r.find(`[data-testid="csp-member-dm-${plain.key}"]`).exists()).toBe(true)
  })

  // V0672 72-W2F (order gwo_ac0080017f86e67518bba65d): a home is an address another registry wrote, so a javascript: or data: one becomes no link at all
  it('a member whose home is a javascript: or data: address gets no home link and no Profile, never a dead button', async () => {
    const js = { ...codeSz, key: `${CODE_SZ}@javascript:alert(1)`, pid: `${CODE_SZ}@javascript:alert(1)`, home: 'javascript:alert(1)', name: 'js-home' }
    const data = { ...szAdmin, key: 'someone@data:text/html,x', pid: 'someone@data:text/html,x', home: 'data:text/html,x', name: 'data-home' }
    for (const mountIt of [() => panel([js, data, codeSz], 'agt:someone-else'), () => roomPanel([js, data, codeSz])]) {
      const w = await mountIt()
      for (const m of [js, data]) {
        expect(w.find(`[data-testid="csp-member-${m.key}"], [data-testid="room-member-${m.key}"]`).exists()).toBe(true)        // the member is still listed
        for (const id of ['csp-member-profile', 'csp-member-home', 'room-member-profile', 'room-member-home']) {
          expect(w.find(`[data-testid="${id}-${m.key}"]`).exists()).toBe(false)
        }
      }
      expect(w.findAll('a').map((a) => a.attributes('href') || '').filter((h) => /^(javascript|data):/i.test(h))).toEqual([])
      // the control: an https home keeps its link
      expect(w.find(`[data-testid="csp-member-profile-${codeSz.key}"], [data-testid="room-member-profile-${codeSz.key}"]`).attributes('href'))
        .toBe(`${SZ}/#/agent-profile/${encodeURIComponent(CODE_SZ)}`)
    }
  })

  it('two members with one name: a mention names the agent by its DID', async () => {
    const twin = { ...watch, name: 'session-lead' }
    const w = await panel([lead, twin])
    await row(w, lead.key).find(`[data-testid="csp-member-mention-${lead.key}"]`).trigger('click')
    expect(w.emitted('mention')?.[0]?.[0]).toBe(LEAD)
  })
})

describe("a room's members in the room's own panel (what a phone shows: it has no side panel)", () => {
  beforeEach(() => {
    localStorage.clear()
    h.roomInfo.mockReset(); h.resolve.mockReset()
    h.manifest = MANIFEST
    h.resolve.mockImplementation(async (ptype: string, id: string | number, name: string) => ({
      key: `${ptype}:${id}`, ptype, name, resolved: true, trackRecord: null, avatarUrl: null, user: null }))
  })

  it('each row wears the face, a member homed elsewhere links to itself there, and the doors are the same', async () => {
    h.roomInfo.mockResolvedValue({ ...info([commander, lead, codeSz]), address: 'room:room1@https://eu.theprotocol.cloud', i_moderate: false,
                                   my_role: 'member' })
    const w = mount(RoomPanel, { props: { conversationId: 'room1', token: 'tok', viewerKey: 'dev:6' }, global: { stubs: { Icon: true } } })
    await flushPromises()
    await w.find('[data-testid="room-panel-toggle"]').trigger('click')
    const faces = w.findAllComponents(OurStateIdentity)
    expect(faces.map((f) => [f.props('ptype'), f.props('pid')])).toEqual([['developer', 6], ['agent', LEAD], ['remote', codeSz.key]])
    const home = w.find(`[data-testid="room-member-home-${codeSz.key}"]`)
    expect(home.text()).toBe('homed on Shenzhen')
    expect(home.attributes('href')).toBe(`${SZ}/#/agent-profile/${encodeURIComponent(CODE_SZ)}`)
    expect(w.find(`[data-testid="room-member-home-${lead.key}"]`).exists()).toBe(false)
    expect(w.find('[data-testid="room-member-dm-dev:6"]').exists()).toBe(false)                    // the viewer's own row
    await w.find(`[data-testid="room-member-dm-${codeSz.key}"]`).trigger('click')
    await w.find(`[data-testid="room-member-mention-${lead.key}"]`).trigger('click')
    expect(w.emitted('message')?.[0]?.[0]).toEqual({ did: codeSz.key, name: 'session-code-sz', spec: { ptype: 'agent', remote_key: codeSz.key } })
    expect(w.emitted('mention')?.[0]?.[0]).toBe('session-lead')
    expect(w.find('[data-testid="room-member-profile-dev:6"]').attributes('href')).toBe('#/ourchat?profile=commander')
  })
})
