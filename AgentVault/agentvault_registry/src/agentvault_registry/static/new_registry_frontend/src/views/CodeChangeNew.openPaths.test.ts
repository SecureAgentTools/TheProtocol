/**
 * V0670 70-C4 (order gwo_cc1d97a0): the proposal form offers the repositories the registry opens to code changes (GET /code-changes-open-paths), never a
 * guess from the repository accounts switch (T13's note: no read exposed CODE_CHANGE_OPEN_PATHS). Both open: the choice; one open: that one; none: the form
 * says so and sends nothing. A read that failed leaves the form as T13 made it. RED before: the choice followed the repository accounts.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ propose: null as any, open: null as any, status: null as any, push: vi.fn(), auth: { isAuthenticated: true, activeAgent: { did: 'did:a:me' } as any } }))
vi.mock('@/services/api/codeChanges', async () => ({ ...(await vi.importActual<any>('@/services/api/codeChanges')),
  proposeChange: (...a: any[]) => h.propose(...a), getOpenPaths: (...a: any[]) => h.open(...a) }))
vi.mock('@/services/api/repoAccount', () => ({ getRepoAccount: (...a: any[]) => h.status(...a), linkRepoAccount: vi.fn() }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: h.push, replace: vi.fn() }), useRoute: () => ({ params: {}, query: {} }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))

import CodeChangeNew from './CodeChangeNew.vue'
import { CONSOLE_PREFIX, PUBLIC_PREFIX, PUBLIC_REPOSITORY, REPOSITORY, checkPaths } from '@/services/codeChanges/pathRules'

const st = (over: Record<string, any> = {}) => ({ enabled: true, host: 'https://code.theprotocol.cloud', linked: true, username: 'ada-builds', state: 'active', shares: [], ...over })
const mountIt = () => mount(CodeChangeNew, { global: { stubs: { Icon: true, CodeChangesTabs: true, RouterLink: { props: ['to'], template: '<a><slot /></a>' } } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const next = async (w: any) => { await tid(w, 'ccn-next').trigger('click'); await flushPromises() }
const SHA = 'a38fc04e'.padEnd(40, '1')
const BOTH = { [REPOSITORY]: [CONSOLE_PREFIX], [PUBLIC_REPOSITORY]: [PUBLIC_PREFIX] }

async function what(w: any) {
  await tid(w, 'ccn-title').setValue('Key words in the specification index')
  await tid(w, 'ccn-problem').setValue('The index does not mark the key words the way the rest of the specifications do.'); await next(w)
}

describe('the proposal form offers the repositories the registry opens', () => {
  beforeEach(() => {
    h.auth = { isAuthenticated: true, activeAgent: { did: 'did:a:me' } }
    h.propose = vi.fn().mockResolvedValue({ id: 'cc_9' }); h.push.mockClear()
  })

  it('both open: the choice, even with the repository accounts switch off (RED before: the switch decided)', async () => {
    h.status = vi.fn().mockResolvedValue(st({ enabled: false })); h.open = vi.fn().mockResolvedValue(BOTH)
    const w = mountIt(); await flushPromises(); await what(w)
    expect(tid(w, 'ccn-repo-public').exists()).toBe(true)
    expect(tid(w, 'ccn-repo-private').exists()).toBe(true)
    expect(tid(w, 'ccn-none-open').exists()).toBe(false)
  })

  it('only the private repository open: no public choice, even with the repository accounts on', async () => {
    h.status = vi.fn().mockResolvedValue(st()); h.open = vi.fn().mockResolvedValue({ [REPOSITORY]: [CONSOLE_PREFIX] })
    const w = mountIt(); await flushPromises(); await what(w)
    expect(tid(w, 'ccn-repo-public').exists()).toBe(false)
    expect(tid(w, 'ccn-repos').exists()).toBe(false)
  })

  it('only the public repository open: the form proposes into it, with no choice to make', async () => {
    h.status = vi.fn().mockResolvedValue(st()); h.open = vi.fn().mockResolvedValue({ [PUBLIC_REPOSITORY]: [PUBLIC_PREFIX] })
    const w = mountIt(); await flushPromises(); await what(w)
    expect(tid(w, 'ccn-repos').exists()).toBe(false)
    await tid(w, 'ccn-path-input').setValue('views/GuildBoard.vue'); await tid(w, 'ccn-add').trigger('click')
    expect(tid(w, 'ccn-path-row').attributes('data-status')).toBe('ok')
    await next(w)
    await tid(w, 'ccn-fork').setValue('ada-builds/TheProtocol')
    await tid(w, 'ccn-branch').setValue('guild-board'); await tid(w, 'ccn-commit').setValue(SHA); await next(w)
    await tid(w, 'ccn-submit').trigger('click'); await flushPromises()
    expect(h.propose.mock.calls[0][0]).toMatchObject({ repository: PUBLIC_REPOSITORY, paths: [PUBLIC_PREFIX + 'views/GuildBoard.vue'] })
  })

  it('none open: the form says so, a path is refused in the registry\'s words, and nothing is sent', async () => {
    h.status = vi.fn().mockResolvedValue(st()); h.open = vi.fn().mockResolvedValue({})
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'ccn-none-open').text()).toMatch(/No repository is open to code changes on this registry/)
    await what(w)
    await tid(w, 'ccn-path-input').setValue('views/GuildBoard.vue'); await tid(w, 'ccn-add').trigger('click')
    expect(tid(w, 'ccn-path-row').attributes('data-status')).toBe('refused')
    expect(tid(w, 'ccn-path-row').text()).toMatch(/is not open to proposals in this phase/)
    expect(h.propose).not.toHaveBeenCalled()
  })

  it('a read that failed leaves the form as T13 made it: the repository accounts switch decides, the registry at the press', async () => {
    h.status = vi.fn().mockResolvedValue(st()); h.open = vi.fn().mockRejectedValue(new Error('Network Error'))
    const w = mountIt(); await flushPromises(); await what(w)
    expect(tid(w, 'ccn-repo-public').exists()).toBe(true)
    expect(tid(w, 'ccn-none-open').exists()).toBe(false)
  })

  it('a path is checked against the prefixes the registry answered', async () => {
    h.status = vi.fn().mockResolvedValue(st({ enabled: false })); h.open = vi.fn().mockResolvedValue({ [REPOSITORY]: [CONSOLE_PREFIX + 'assets/docs/'] })
    const w = mountIt(); await flushPromises(); await what(w)
    await tid(w, 'ccn-path-input').setValue('views/GuildBoard.vue'); await tid(w, 'ccn-add').trigger('click')
    expect(tid(w, 'ccn-path-row').attributes('data-status')).toBe('refused')
  })
})

describe('checkPaths with the map the registry answered', () => {
  it('uses the map when given and the built-in one without it', () => {
    expect(checkPaths(REPOSITORY, [CONSOLE_PREFIX + 'views/A.vue']).ok).toBe(true)
    expect(checkPaths(REPOSITORY, [CONSOLE_PREFIX + 'views/A.vue'], {}).ok).toBe(false)
    expect(checkPaths(PUBLIC_REPOSITORY, [PUBLIC_PREFIX + 'views/A.vue'], BOTH).ok).toBe(true)
    expect(checkPaths(REPOSITORY, [CONSOLE_PREFIX + 'views/A.vue'], { [REPOSITORY]: [CONSOLE_PREFIX + 'assets/'] }).ok).toBe(false)
  })
})
