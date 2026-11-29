/**
 * T13 (Batch B P6-9, 2026-11-20): the proposal form offers the PUBLIC repository when the code host is open (repository accounts on: the registry's own signal
 * that the public repository takes proposals), and for it the fork and the branch. What it sends is what POST /code-changes takes (the same body the code host
 * test of 2026-11-17 sent through the API). RED before: the form has no such choice and always sends the private repository.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ propose: null as any, status: null as any, push: vi.fn(), auth: { isAuthenticated: true, activeAgent: { did: 'did:a:me' } as any } }))
vi.mock('@/services/api/codeChanges', async () => ({ ...(await vi.importActual<any>('@/services/api/codeChanges')), proposeChange: (...a: any[]) => h.propose(...a) }))
vi.mock('@/services/api/repoAccount', () => ({ getRepoAccount: (...a: any[]) => h.status(...a), linkRepoAccount: vi.fn() }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: h.push, replace: vi.fn() }), useRoute: () => ({ params: {}, query: {} }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))

import CodeChangeNew from './CodeChangeNew.vue'
import { CONSOLE_PREFIX, PUBLIC_PREFIX } from '@/services/codeChanges/pathRules'

const st = (over: Record<string, any> = {}) => ({ enabled: true, host: 'https://code.theprotocol.cloud', linked: true, username: 'ada-builds', state: 'active', shares: ['Your username is public.'], ...over })
const mountIt = () => mount(CodeChangeNew, { global: { stubs: { Icon: true, CodeChangesTabs: true, RouterLink: { props: ['to'], template: '<a><slot /></a>' } } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const next = async (w: any) => { await tid(w, 'ccn-next').trigger('click'); await flushPromises() }
const SHA = 'a38fc04e'.padEnd(40, '1')

async function what(w: any) {
  await tid(w, 'ccn-title').setValue('Key words in the specification index')
  await tid(w, 'ccn-problem').setValue('The index does not mark the key words the way the rest of the specifications do.'); await next(w)
}

describe('the proposal form and the public repository', () => {
  beforeEach(() => { h.auth = { isAuthenticated: true, activeAgent: { did: 'did:a:me' } }; h.propose = vi.fn().mockResolvedValue({ id: 'cc_9' }); h.push.mockClear() })

  it('offers the public repository when the code host is open and sends the public body: fork:branch, the commit, paths under AgentVault/', async () => {
    h.status = vi.fn().mockResolvedValue(st())
    const w = mountIt(); await flushPromises(); await what(w)
    expect(tid(w, 'ccn-repo-public').exists()).toBe(true)
    expect(tid(w, 'ccn-repo-private').element.checked).toBe(true)
    await tid(w, 'ccn-repo-public').setValue(true)
    await tid(w, 'ccn-path-input').setValue('views/GuildBoard.vue'); await tid(w, 'ccn-add').trigger('click'); await next(w)
    expect(tid(w, 'ccn-mode-bounty').exists()).toBe(false)                   // a stranger's change is a fork's branch
    await tid(w, 'ccn-fork').setValue('ada-builds/TheProtocol')
    await tid(w, 'ccn-branch').setValue('guild-board'); await tid(w, 'ccn-commit').setValue(SHA); await next(w)
    expect(tid(w, 'ccn-summary').text()).toMatch(/public:theprotocol\/TheProtocol/)
    await tid(w, 'ccn-submit').trigger('click'); await flushPromises()
    expect(h.propose).toHaveBeenCalledTimes(1)
    expect(h.propose.mock.calls[0][0]).toEqual({ repository: 'public:theprotocol/TheProtocol', paths: [PUBLIC_PREFIX + 'views/GuildBoard.vue'],
      title: 'Key words in the specification index', problem: 'The index does not mark the key words the way the rest of the specifications do.',
      branch: 'ada-builds/TheProtocol:guild-board', commit: SHA })
  })

  it('names a missing fork in the how step instead of sending', async () => {
    h.status = vi.fn().mockResolvedValue(st())
    const w = mountIt(); await flushPromises(); await what(w)
    await tid(w, 'ccn-repo-public').setValue(true)
    await tid(w, 'ccn-path-input').setValue('views/GuildBoard.vue'); await tid(w, 'ccn-add').trigger('click'); await next(w)
    await tid(w, 'ccn-branch').setValue('guild-board'); await tid(w, 'ccn-commit').setValue(SHA); await next(w)
    expect(tid(w, 'ccn-problems').text()).toMatch(/owner\/name/)
    expect(h.propose).not.toHaveBeenCalled()
  })

  it('changing the repository starts the file list over (a path of one repository is not a path of the other)', async () => {
    h.status = vi.fn().mockResolvedValue(st())
    const w = mountIt(); await flushPromises(); await what(w)
    await tid(w, 'ccn-path-input').setValue('views/GuildBoard.vue'); await tid(w, 'ccn-add').trigger('click')
    expect(tid(w, 'ccn-paths').text()).toContain('GuildBoard.vue')
    await tid(w, 'ccn-repo-public').setValue(true)
    expect(tid(w, 'ccn-paths').exists()).toBe(false)
  })

  it('with the code host off, or its status unreadable, or a visitor, the form is as before: the private repository only', async () => {
    for (const status of [vi.fn().mockResolvedValue(st({ enabled: false })), vi.fn().mockRejectedValue(new Error('Network Error'))]) {
      h.status = status
      const w = mountIt(); await flushPromises(); await what(w)
      expect(tid(w, 'ccn-repo-public').exists()).toBe(false)
      expect(tid(w, 'ccn-repo-private').exists()).toBe(false)
    }
    h.auth = { isAuthenticated: false, activeAgent: null }; h.status = vi.fn().mockResolvedValue(st())
    const w = mountIt(); await flushPromises(); await what(w)
    expect(tid(w, 'ccn-repo-public').exists()).toBe(false)
  })

  it('the private path still sends the private body (the control)', async () => {
    h.status = vi.fn().mockResolvedValue(st({ enabled: false }))
    const w = mountIt(); await flushPromises(); await what(w)
    await tid(w, 'ccn-path-input').setValue('views/GuildBoard.vue'); await tid(w, 'ccn-add').trigger('click'); await next(w)
    await tid(w, 'ccn-bounty').setValue('5'); await next(w)
    await tid(w, 'ccn-submit').trigger('click'); await flushPromises()
    expect(h.propose.mock.calls[0][0]).toEqual({ repository: 'theprotocol/AgentVault', paths: [CONSOLE_PREFIX + 'views/GuildBoard.vue'],
      title: 'Key words in the specification index', problem: 'The index does not mark the key words the way the rest of the specifications do.', bounty: 5 })
  })
})
