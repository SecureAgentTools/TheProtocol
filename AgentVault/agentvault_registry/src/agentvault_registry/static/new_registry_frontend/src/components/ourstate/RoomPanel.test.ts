import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0659 (f): a cross-frame room's panel, at the top of its thread. Folded: the member count, the join rule and, on a
 * copy, where the room is hosted. Open: the address to share, the members, and for an operator on the HOST one menu
 * per member (never on the owner); a copy on another registry shows and never moderates. A failed read says so and
 * offers it again. BASE (V0657's cut): the component does not exist.
 */
const m = vi.hoisted(() => ({ info: vi.fn(), act: vi.fn(), upload: vi.fn() }))
vi.mock('@/services/api/chat', () => ({ chatApi: { roomInfo: m.info, roomAct: m.act, uploadRoomLogo: m.upload } }))

import RoomPanel from './RoomPanel.vue'

const ADDR = 'room:r1@https://a.example'
const members = [
  { key: 'dev:1', name: 'owner', remote: false, role: 'owner', state: 'active', can_post: true },
  { key: 'dev:5@https://b.example', name: 'outsider', remote: true, role: 'member', state: 'active', can_post: true },
  { key: 'dev:6@https://b.example', name: 'asker', remote: true, role: 'member', state: 'pending', can_post: true },
]
const hostInfo = { address: ADDR, join_rule: 'request', hosted_here: true, host_registry: null, i_moderate: true,
                   my_role: 'owner', member_count: 2, members }
const props = { token: 'dev-tok', conversationId: 'r1' }

describe('a cross-frame room panel', () => {
  beforeEach(() => { m.info.mockReset(); m.act.mockReset() })

  it('folded: the member count and the rule; open: the address and the members', async () => {
    m.info.mockResolvedValue(hostInfo)
    const w = mount(RoomPanel, { props })
    await flushPromises()
    expect(m.info).toHaveBeenCalledWith('dev-tok', 'r1')
    expect(w.find('[data-testid="room-member-count"]').text()).toContain('2')
    expect(w.find('[data-testid="room-rule"]').text()).toContain('asks')
    expect(w.find('[data-testid="room-address"]').exists()).toBe(false)
    await w.find('[data-testid="room-panel-toggle"]').trigger('click')
    expect(w.find('[data-testid="room-address"]').text()).toBe(ADDR)
    expect(w.findAll('[data-testid="room-members"] li')).toHaveLength(3)
  })

  it('the host operator acts on a member, never on the owner, and the list reads again', async () => {
    m.info.mockResolvedValue(hostInfo)
    m.act.mockResolvedValue({ ok: true })
    const w = mount(RoomPanel, { props })
    await flushPromises()
    await w.find('[data-testid="room-panel-toggle"]').trigger('click')
    const owner = w.find('[data-key="dev:1"]')
    expect(owner.findAll('[data-testid^="room-act-"]')).toHaveLength(0)        // no act on the owner
    // V0672 72-W2: a seated member's doors (Message, Mention) are on every row but the viewer's own; an act is the operator's
    expect(owner.findAll('button').map((b) => b.attributes('data-testid'))).toEqual(['room-member-dm-dev:1', 'room-member-mention-dev:1'])
    const asker = w.find('[data-key="dev:6@https://b.example"]')
    expect(asker.text()).toContain('asks to join')
    await asker.find('[data-testid="room-act-accept"]').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenCalledWith('dev-tok', 'r1', { action: 'accept', member: 'dev:6@https://b.example', value: undefined })
    expect(m.info).toHaveBeenCalledTimes(2)
    expect(w.emitted('acted')?.[0]).toEqual(['accept'])
  })

  it('a copy on another registry names its host and offers no menu', async () => {
    m.info.mockResolvedValue({ ...hostInfo, hosted_here: false, host_registry: 'https://a.example', i_moderate: false,
                               my_role: 'member', members: members.slice(0, 2) })
    const w = mount(RoomPanel, { props })
    await flushPromises()
    expect(w.find('[data-testid="room-hosted-elsewhere"]').text()).toContain('a.example')
    await w.find('[data-testid="room-panel-toggle"]').trigger('click')
    expect(w.find('[data-testid="room-rule-select"]').exists()).toBe(false)
    expect(w.findAll('[data-testid^="room-act-"]')).toHaveLength(0)
  })

  it('a refused act shows the server sentence and keeps the list', async () => {
    m.info.mockResolvedValue(hostInfo)
    m.act.mockRejectedValue({ detail: 'only the owner names a moderator' })
    const w = mount(RoomPanel, { props })
    await flushPromises()
    await w.find('[data-testid="room-panel-toggle"]').trigger('click')
    await w.find('[data-key="dev:5@https://b.example"] [data-testid="room-act-mute"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="room-error"]').text()).toBe('only the owner names a moderator')
    expect(w.findAll('[data-testid="room-members"] li')).toHaveLength(3)
  })

  it('a failed read says so and offers it again', async () => {
    m.info.mockRejectedValueOnce(new Error('503')).mockResolvedValueOnce(hostInfo)
    const w = mount(RoomPanel, { props })
    await flushPromises()
    expect(w.find('[data-testid="room-member-count"]').exists()).toBe(false)
    expect(w.text().length).toBeGreaterThan(0)
    await (w.vm as any).load()
    await flushPromises()
    expect(w.find('[data-testid="room-member-count"]').exists()).toBe(true)
  })
})

// V0669 T15 (order gwo_1023a4e5): the agent mTLS rule, shown. The server (C4) gives agent_mtls_required, agent_mtls_allowed, per member mtls and held_for_mtls.
describe('the agent mTLS rule in a room panel', () => {
  const ruled = { ...hostInfo, agent_mtls_required: true, agent_mtls_allowed: true, members: [
    ...members.slice(0, 1),
    { key: 'agt:did:a1', name: 'Scout', remote: false, role: 'member', state: 'active', can_post: true, mtls: 'active' },
    { key: 'agt:did:a2', name: 'Courier', remote: false, role: 'member', state: 'active', can_post: true, mtls: 'lapsed' },
    { key: 'agt:did:r1@https://b.example', name: 'Far agent', remote: true, role: 'member', state: 'pending', can_post: true, held_for_mtls: true },
    { key: 'dev:9', name: 'Invitee', remote: false, role: 'invited', state: 'pending', can_post: true },
    members[2],
  ] }
  beforeEach(() => { m.info.mockReset(); m.act.mockReset() })

  it('RED before: a ruled room shows a lock badge in the head, on the host and on a copy', async () => {
    m.info.mockResolvedValue(ruled)
    let w = mount(RoomPanel, { props })
    await flushPromises()
    expect(w.get('[data-testid="room-mtls-badge"]').text()).toContain('mTLS')
    m.info.mockResolvedValue({ ...ruled, hosted_here: false, host_registry: 'https://a.example', i_moderate: false, my_role: 'member', agent_mtls_allowed: false })
    w = mount(RoomPanel, { props })
    await flushPromises()
    expect(w.find('[data-testid="room-mtls-badge"]').exists()).toBe(true)
  })

  it('no badge in a room without the rule (the control)', async () => {
    m.info.mockResolvedValue({ ...hostInfo, agent_mtls_required: false, agent_mtls_allowed: true })
    const w = mount(RoomPanel, { props })
    await flushPromises()
    expect(w.find('[data-testid="room-mtls-badge"]').exists()).toBe(false)
  })

  it('the owner on the host asks, and stops asking, through the act', async () => {
    m.info.mockResolvedValue({ ...hostInfo, agent_mtls_required: false, agent_mtls_allowed: true })
    m.act.mockResolvedValue({ ok: true })
    let w = mount(RoomPanel, { props })
    await flushPromises()
    await w.get('[data-testid="room-panel-toggle"]').trigger('click')
    await w.get('[data-testid="room-mtls-on"]').trigger('click')
    expect(m.act).not.toHaveBeenCalled()                          // V0675: the press opens what it would do; the confirmation sends it
    await w.get('[data-testid="room-mtls-confirm-on"]').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenCalledWith('dev-tok', 'r1', { action: 'mtls', member: undefined, value: 'on' })
    m.act.mockClear()
    m.info.mockResolvedValue(ruled)
    w = mount(RoomPanel, { props })
    await flushPromises()
    await w.get('[data-testid="room-panel-toggle"]').trigger('click')
    await w.get('[data-testid="room-mtls-off"]').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenCalledWith('dev-tok', 'r1', { action: 'mtls', member: undefined, value: 'off' })
  })

  it('the ask is disabled with its reason where this registry does not allow the rule; stopping is always offered', async () => {
    m.info.mockResolvedValue({ ...hostInfo, agent_mtls_required: false, agent_mtls_allowed: false })
    let w = mount(RoomPanel, { props })
    await flushPromises()
    await w.get('[data-testid="room-panel-toggle"]').trigger('click')
    expect(w.get('[data-testid="room-mtls-on"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="room-mtls-reason"]').text().length).toBeGreaterThan(10)
    m.info.mockResolvedValue({ ...ruled, agent_mtls_allowed: false })
    w = mount(RoomPanel, { props })
    await flushPromises()
    await w.get('[data-testid="room-panel-toggle"]').trigger('click')
    expect(w.get('[data-testid="room-mtls-off"]').attributes('disabled')).toBeUndefined()
  })

  it('a member who is not the operator sees no control, and a copy none', async () => {
    m.info.mockResolvedValue({ ...ruled, i_moderate: false, my_role: 'member' })
    const w = mount(RoomPanel, { props })
    await flushPromises()
    await w.get('[data-testid="room-panel-toggle"]').trigger('click')
    expect(w.find('[data-testid="room-mtls-on"]').exists() || w.find('[data-testid="room-mtls-off"]').exists()).toBe(false)
  })

  it("a refusal shows the server's sentence", async () => {
    m.info.mockResolvedValue({ ...hostInfo, agent_mtls_required: false, agent_mtls_allowed: true })
    m.act.mockRejectedValue({ detail: 'your own agent has no active mTLS identity: it would be locked out' })
    const w = mount(RoomPanel, { props })
    await flushPromises()
    await w.get('[data-testid="room-panel-toggle"]').trigger('click')
    await w.get('[data-testid="room-mtls-on"]').trigger('click')
    await w.get('[data-testid="room-mtls-confirm-on"]').trigger('click')          // V0675: the press opens what it would do, the confirmation sends it
    await flushPromises()
    expect(w.get('[data-testid="room-error"]').text()).toContain('locked out')
  })

  it('the members: lapsed marked, active quiet, held and invited named, asks-to-join as before', async () => {
    m.info.mockResolvedValue(ruled)
    const w = mount(RoomPanel, { props })
    await flushPromises()
    await w.get('[data-testid="room-panel-toggle"]').trigger('click')
    expect(w.get('[data-key="agt:did:a2"]').text()).toContain('no active mTLS identity')
    expect(w.get('[data-key="agt:did:a1"]').text()).not.toContain('mTLS')
    expect(w.get('[data-key="agt:did:r1@https://b.example"]').text()).toContain('waits for its registry to vouch')
    expect(w.get('[data-key="agt:did:r1@https://b.example"]').text()).not.toContain('asks to join')
    expect(w.get('[data-key="dev:9"]').text()).toContain('invited')
    expect(w.get('[data-key="dev:9"]').text()).not.toContain('asks to join')
    expect(w.get('[data-key="dev:6@https://b.example"]').text()).toContain('asks to join')
  })

  it('an invited or held seat has no accept button, but remove and ban', async () => {
    m.info.mockResolvedValue(ruled)
    const w = mount(RoomPanel, { props })
    await flushPromises()
    await w.get('[data-testid="room-panel-toggle"]').trigger('click')
    for (const key of ['dev:9', 'agt:did:r1@https://b.example']) {
      const row = w.get(`[data-key="${key}"]`)
      expect(row.find('[data-testid="room-act-accept"]').exists(), key).toBe(false)
      expect(row.find('[data-testid="room-act-remove"]').exists(), key).toBe(true)
    }
  })
})

/**
 * V0670 70-C1 (design B0b R6-a): the organization that owns a room. Its owner, on the host, names one of its own
 * organizations (or none) through the act; everyone sees which organization owns the room, and what that means.
 * BASE (main 5d5169dcb): no badge, no control, the act unknown.
 */
describe('the organization that owns a room', () => {
  beforeEach(() => { m.info.mockReset(); m.act.mockReset() })
  const sessions = { id: 'org-a', name: 'TheProtocol Sessions' }

  it('RED before: the owner on the host names its organization through the act', async () => {
    m.info.mockResolvedValueOnce({ ...hostInfo, org: null, org_choices: [sessions, { id: 'org-b', name: 'Another Firm' }] })
      .mockResolvedValueOnce({ ...hostInfo, org: sessions, org_choices: [sessions] })
    m.act.mockResolvedValue({ ok: true })
    const w = mount(RoomPanel, { props })
    await flushPromises()
    expect(w.find('[data-testid="room-org-badge"]').exists()).toBe(false)
    await w.find('[data-testid="room-panel-toggle"]').trigger('click')
    const pick = w.find('[data-testid="room-org-select"]')
    expect(pick.findAll('option').map((o) => o.text())).toEqual(['TheProtocol Sessions', 'Another Firm'])
    await pick.setValue('org-b')
    await w.find('[data-testid="room-org-set"]').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenCalledWith('dev-tok', 'r1', { action: 'set_org', member: undefined, value: 'org-b' })
    expect(w.find('[data-testid="room-org-badge"]').text()).toContain('TheProtocol Sessions')
    expect(w.find('[data-testid="room-org-note"]').text()).toContain('TheProtocol Sessions')
  })

  it('the owner says the room belongs to no organization', async () => {
    m.info.mockResolvedValue({ ...hostInfo, org: sessions, org_choices: [sessions] })
    m.act.mockResolvedValue({ ok: true })
    const w = mount(RoomPanel, { props })
    await flushPromises()
    await w.find('[data-testid="room-panel-toggle"]').trigger('click')
    expect(w.find('[data-testid="room-org-select"]').exists()).toBe(false)
    await w.find('[data-testid="room-org-clear"]').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenCalledWith('dev-tok', 'r1', { action: 'clear_org', member: undefined, value: undefined })
  })

  it('a member, and a copy on another registry, see which organization owns the room and no control', async () => {
    for (const info of [{ ...hostInfo, my_role: 'member', i_moderate: false, org: sessions },
                        { ...hostInfo, hosted_here: false, host_registry: 'https://a.example', i_moderate: false,
                          my_role: 'owner', org: sessions }]) {
      m.info.mockResolvedValue(info)
      const w = mount(RoomPanel, { props })
      await flushPromises()
      await w.find('[data-testid="room-panel-toggle"]').trigger('click')
      expect(w.find('[data-testid="room-org-badge"]').text()).toContain('TheProtocol Sessions')
      expect(w.find('[data-testid="room-org-select"]').exists()).toBe(false)
      expect(w.find('[data-testid="room-org-clear"]').exists()).toBe(false)
    }
  })

  it('an owner with no organization of its own is told so (the control)', async () => {
    m.info.mockResolvedValue({ ...hostInfo, org: null, org_choices: [] })
    const w = mount(RoomPanel, { props })
    await flushPromises()
    await w.find('[data-testid="room-panel-toggle"]').trigger('click')
    expect(w.find('[data-testid="room-org-none"]').exists()).toBe(true)
    expect(w.find('[data-testid="room-org-set"]').exists()).toBe(false)
  })
})


describe("a room's own logo (V0670 70-C6)", () => {
  const LOGO = '/api/v1/chat/rooms/r1/logo?v=abcdef012345'
  beforeEach(() => { m.info.mockReset(); m.act.mockReset(); m.upload.mockReset() })

  it('the head wears the logo the room shows, and a room without one keeps the room icon', async () => {
    m.info.mockResolvedValue({ ...hostInfo, logo: LOGO, own_logo: true })
    const w = mount(RoomPanel, { props })
    await flushPromises()
    expect(w.find('[data-testid="room-logo"]').attributes('src')).toBe(LOGO)
    m.info.mockResolvedValue({ ...hostInfo, logo: null })
    const w2 = mount(RoomPanel, { props })
    await flushPromises()
    expect(w2.find('[data-testid="room-logo"]').exists()).toBe(false)
    m.info.mockResolvedValue({ ...hostInfo, logo: 'https://tracker.example/pixel.png' })
    const w3 = mount(RoomPanel, { props })
    await flushPromises()
    expect(w3.find('[data-testid="room-logo"]').exists()).toBe(false)            // never another host's image
  })

  it('RED before: the owner on the host uploads the logo, then reads the room again', async () => {
    m.info.mockResolvedValue({ ...hostInfo, logo: null, own_logo: false })
    m.upload.mockResolvedValue({ ok: true, logo: LOGO })
    const w = mount(RoomPanel, { props })
    await flushPromises()
    await w.find('[data-testid="room-panel-toggle"]').trigger('click')
    expect(w.find('[data-testid="room-logo-clear"]').exists()).toBe(false)
    const file = new File([new Uint8Array([137, 80, 78, 71])], 'mark.png', { type: 'image/png' })
    const input = w.find('[data-testid="room-logo-file"]')
    Object.defineProperty(input.element, 'files', { value: [file] })
    await input.trigger('change')
    await flushPromises()
    expect(m.upload).toHaveBeenCalledWith('dev-tok', 'r1', file)
    expect(m.info).toHaveBeenCalledTimes(2)
    expect(w.emitted('acted')?.[0]).toEqual(['set_logo'])
  })

  it("the owner removes the room's own logo; a refused upload shows the registry's sentence", async () => {
    m.info.mockResolvedValue({ ...hostInfo, logo: LOGO, own_logo: true })
    m.upload.mockRejectedValue(Object.assign(new Error('x'), { detail: "a room's logo is a PNG or a JPEG (this file reads as gif)" }))
    const w = mount(RoomPanel, { props })
    await flushPromises()
    await w.find('[data-testid="room-panel-toggle"]').trigger('click')
    await w.find('[data-testid="room-logo-clear"]').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenCalledWith('dev-tok', 'r1', { action: 'clear_logo', member: undefined, value: undefined })
    const input = w.find('[data-testid="room-logo-file"]')
    Object.defineProperty(input.element, 'files', { value: [new File([new Uint8Array([71, 73, 70])], 'x.gif', { type: 'image/gif' })] })
    await input.trigger('change')
    await flushPromises()
    expect(w.find('[data-testid="room-error"]').text()).toContain('PNG or a JPEG')
  })

  it('a member, and a copy on another registry, see the logo and no control', async () => {
    for (const info of [{ ...hostInfo, my_role: 'member', i_moderate: false, logo: LOGO, own_logo: true },
                        { ...hostInfo, hosted_here: false, host_registry: 'https://a.example', i_moderate: false, my_role: 'owner',
                          logo: 'https://a.example/api/v1/chat/rooms/r1/logo?v=1' }]) {
      m.info.mockResolvedValue(info)
      const w = mount(RoomPanel, { props })
      await flushPromises()
      expect(w.find('[data-testid="room-logo"]').exists()).toBe(true)
      await w.find('[data-testid="room-panel-toggle"]').trigger('click')
      expect(w.find('[data-testid="room-logo-ctl"]').exists()).toBe(false)
    }
  })

  it('says "1 member" for one and "N members" for more', async () => {
    m.info.mockResolvedValue({ ...hostInfo, member_count: 1 })
    let w = mount(RoomPanel, { props }); await flushPromises()
    expect(w.find('[data-testid="room-member-count"]').text()).toBe('1 member')
    m.info.mockResolvedValue({ ...hostInfo, member_count: 3 })
    w = mount(RoomPanel, { props }); await flushPromises()
    expect(w.find('[data-testid="room-member-count"]').text()).toBe('3 members')
  })
})

// V0674 74-AT (order gwo_f2b9341b): where a room's files are kept. The server gives files_stay_on_host on the host and on every copy; the owner sets
// it on the host with the `files` act (`host` keeps them there, `copies` lets the copies fetch a file when a member opens it).
describe('where a room keeps its files', () => {
  beforeEach(() => { m.info.mockReset(); m.act.mockReset() })

  it('a room that keeps its files on its host says so, on the host and on a copy', async () => {
    m.info.mockResolvedValue({ ...hostInfo, files_stay_on_host: true })
    let w = mount(RoomPanel, { props })
    await flushPromises()
    expect(w.get('[data-testid="room-files-badge"]').text()).toContain('files stay on the host')
    m.info.mockResolvedValue({ ...hostInfo, files_stay_on_host: true, hosted_here: false, host_registry: 'https://a.example', i_moderate: false, my_role: 'member' })
    w = mount(RoomPanel, { props })
    await flushPromises()
    expect(w.find('[data-testid="room-files-badge"]').exists()).toBe(true)
    m.info.mockResolvedValue({ ...hostInfo, files_stay_on_host: false })
    w = mount(RoomPanel, { props })
    await flushPromises()
    expect(w.find('[data-testid="room-files-badge"]').exists()).toBe(false)   // the control
  })

  it('the owner on the host keeps the files there, and lets the copies fetch them again, through the act', async () => {
    m.info.mockResolvedValue({ ...hostInfo, files_stay_on_host: false })
    m.act.mockResolvedValue({ ok: true })
    let w = mount(RoomPanel, { props })
    await flushPromises()
    await w.get('[data-testid="room-panel-toggle"]').trigger('click')
    await w.get('[data-testid="room-files-host"]').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenCalledWith('dev-tok', 'r1', { action: 'files', member: undefined, value: 'host' })
    m.act.mockClear()
    m.info.mockResolvedValue({ ...hostInfo, files_stay_on_host: true })
    w = mount(RoomPanel, { props })
    await flushPromises()
    await w.get('[data-testid="room-panel-toggle"]').trigger('click')
    await w.get('[data-testid="room-files-copies"]').trigger('click')
    await flushPromises()
    expect(m.act).toHaveBeenCalledWith('dev-tok', 'r1', { action: 'files', member: undefined, value: 'copies' })
  })

  it('a moderator, a member and a copy see no control', async () => {
    for (const info of [{ ...hostInfo, my_role: 'moderator' }, { ...hostInfo, i_moderate: false, my_role: 'member' },
                        { ...hostInfo, hosted_here: false, host_registry: 'https://a.example', i_moderate: false, my_role: 'owner' }]) {
      m.info.mockResolvedValue(info)
      const w = mount(RoomPanel, { props })
      await flushPromises()
      await w.get('[data-testid="room-panel-toggle"]').trigger('click')
      expect(w.find('[data-testid="room-files-ctl"]').exists()).toBe(false)
    }
  })
})

describe("the room's logo is chosen with the console's own button", () => {
  it("the browser's file button stays unseen inside it, in reach of the keyboard, and still uploads", async () => {
    m.info.mockReset(); m.upload.mockReset()
    m.info.mockResolvedValue({ ...hostInfo })
    m.upload.mockResolvedValue({})
    const w = mount(RoomPanel, { props, global: { stubs: { Icon: true, RoomOwnerControls: true } } })
    await flushPromises()
    await w.find('.rp-head').trigger('click')
    await flushPromises()
    const input = w.find('[data-testid="room-logo-file"]')
    const button = input.element.closest('label')!
    expect(button.textContent?.trim()).toBe('Choose a picture')
    expect(input.classes()).toContain('rp-file')
    expect(input.attributes('style') || '').not.toContain('display: none')
    expect(w.find('#' + input.attributes('aria-describedby')).text()).toContain('256 KB')
    Object.defineProperty(input.element, 'files', { value: [new File(['x'], 'logo.png', { type: 'image/png' })] })
    await input.trigger('change')
    expect(m.upload).toHaveBeenCalledTimes(1)
  })
})
