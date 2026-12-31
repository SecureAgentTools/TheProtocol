/**
 * V0691: a refused template call is said by the form that made it. The request raises no notice of its own beside it, which would now
 * stay until closed.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { AxiosError } from 'axios'

vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ agentToken: 'agent.jwt', activeAgent: null }) }))
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  registryConfigWithin: async () => ({ contract_templates_enabled: true }),
}))

import { apiClient } from './client'
import { contractsV2Api } from './contractsV2'
import { errorHandler } from '@/utils/errorHandler'

let general: ReturnType<typeof vi.spyOn>
const refuse = (status: number) => {
  apiClient.defaults.adapter = async (config) => {
    throw new AxiosError('Request failed', 'ERR_BAD_REQUEST', config, {}, { status, data: { detail: 'no' }, headers: {}, config, statusText: '' })
  }
}

beforeEach(() => { setActivePinia(createPinia()); general = vi.spyOn(errorHandler, 'handleError').mockImplementation(() => undefined as never) })

describe('the template forms say their own refusals', () => {
  it('a request that says nothing of its own does raise one (the probe sees)', async () => {
    refuse(403)
    await expect(apiClient.post('/anything', {})).rejects.toMatchObject({ response: { status: 403 } })
    expect(general).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['create', 403, () => contractsV2Api.createTemplate({ slug: 's', title: 't' })],
    ['create, slug taken', 409, () => contractsV2Api.createTemplate({ slug: 's', title: 't' })],
    ['new version', 403, () => contractsV2Api.createTemplateVersion('t1', {})],
    ['publish', 409, () => contractsV2Api.publishTemplateVersion('t1', 1)],
    ['change', 403, () => contractsV2Api.patchTemplate('t1', {})],
    ['fork', 403, () => contractsV2Api.forkTemplate('t1', { slug: 's' })],
  ])('%s refused with %i: no second notice', async (_what, status, call) => {
    refuse(status)
    await expect(call()).rejects.toMatchObject({ response: { status } })
    expect(general).not.toHaveBeenCalled()
  })
})
