/**
 * V0691: an error notice stays until it is closed, so one refusal gets one notice. A refused website raised three: the request's own,
 * the store's and the page's, and they covered the tabs.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { AxiosError } from 'axios'
import { apiClient } from '@/services/api/client'
import { errorHandler } from '@/utils/errorHandler'
import { useOrganizationStore } from './organizations'
import { useUIStore } from './ui'

const SAID = 'Value error, website must be an http(s) address'

beforeEach(() => { setActivePinia(createPinia()) })

describe('a refused change of an organization', () => {
  it.each([
    [422, { detail: [{ loc: ['body', 'website'], msg: SAID }] }],
    [403, { detail: SAID }],
  ])('answer %i: one notice, in the server\'s words', async (status, data) => {
    apiClient.defaults.adapter = async (config) => {
      throw new AxiosError('Request failed', 'ERR_BAD_REQUEST', config, {}, { status, data, headers: {}, config, statusText: '' })
    }
    const general = vi.spyOn(errorHandler, 'handleError').mockImplementation(() => undefined as never)
    const store = useOrganizationStore()
    store.currentOrganization = { id: 'o1' } as never
    const notice = vi.spyOn(useUIStore(), 'showError')

    await expect(store.updateOrganization({ website: 'javascript:x' })).rejects.toBeTruthy()

    expect(general, 'the request raised a notice of its own').not.toHaveBeenCalled()
    expect(notice).toHaveBeenCalledTimes(1)
    expect(notice.mock.calls[0]![1]).toBe(SAID)
    general.mockRestore()
  })
})
