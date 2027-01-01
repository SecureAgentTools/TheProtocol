/** V0692 92-M5: the version form and an agent's roles. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, DOMWrapper } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createI18n } from 'vue-i18n'
import { ref } from 'vue'
import en from '@/i18n/locales/en.json'
import CreateVersionModal from './CreateVersionModal.vue'
import { useCICDStore } from '@/stores/cicd'
import { cicdService } from '@/services/api/cicdService'
import { rolesOf, rowsOf, namesAreOwn } from './roleRows'

const memory = ref('on')
vi.mock('@/composables/useRegistryConfig', () => ({
  useRegistryConfig: () => ({ config: { get value() { return { memory_mode: memory.value } } } }),
}))
vi.mock('@/services/api/cicdService', () => ({
  cicdService: { createVersion: vi.fn(), listVersions: vi.fn(), getVersion: vi.fn(), activateVersion: vi.fn() },
}))
vi.mock('@/composables/useToast', () => ({ useToast: () => ({ success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() }) }))

const WRITER = { for: 'writes', text: 'You write.', model: 'small', effort: 'medium', brief: 8000, lanes: ['catalogue', 'atlas/researcher'] }
const body = () => new DOMWrapper(document.body)
let shown: ReturnType<typeof mount> | null = null

async function open(versions: any[] = []) {
  const store = useCICDStore()
  store.versions = versions
  shown = mount(CreateVersionModal, {
    props: { agentDid: 'did:x' },
    global: { plugins: [createI18n({ legacy: false, locale: 'en', messages: { en } })] },
    attachTo: document.body,
  })
  await flushPromises()
  await body().find('#cicd-version-number').setValue('2.0.0')
}
const create = () => body().find('.cicd-btn-primary')
const sent = () => vi.mocked(cicdService.createVersion).mock.calls[0][1] as any

beforeEach(() => {
  setActivePinia(createPinia())
  memory.value = 'on'
  vi.clearAllMocks()
  vi.mocked(cicdService.createVersion).mockResolvedValue({ version_id: 'v2', message: 'ok' })
  vi.mocked(cicdService.listVersions).mockResolvedValue([])
})
afterEach(() => { shown?.unmount(); shown = null; document.body.innerHTML = '' })

describe('the roles of a version', () => {
  it('goes into the new version as it was filled in', async () => {
    await open()
    await body().find('[data-action="add-role"]').trigger('click')
    await body().find('[data-field="name"]').setValue('writer')
    await body().find('[data-field="text"]').setValue('You write.')
    await body().find('[data-field="model"]').setValue('large')
    const brief = body().find('[data-field="brief"]')            // as a browser does it: the option chosen, then "change"
    ;(brief.element as HTMLSelectElement).selectedIndex = 1
    await brief.trigger('change')
    await body().find('[data-field="lanes"]').setValue('catalogue, atlas/researcher,')
    await create().trigger('click')
    await flushPromises()
    expect(sent().artifacts).toEqual({ roles: { writer: { text: 'You write.', model: 'large', brief: 3000, lanes: ['catalogue', 'atlas/researcher'] } } })
  })

  it('takes along the roles of the version in force, unchanged', async () => {
    vi.mocked(cicdService.getVersion).mockResolvedValue({ id: 'v1', version: '1.0.0', artifacts: { roles: { writer: WRITER } } })
    await open([{ id: 'v1', version: '1.0.0', is_active: true, artifacts: { roles: { writer: { text_chars: 10 } } } }])
    expect(cicdService.getVersion).toHaveBeenCalledWith('did:x', 'v1')
    await create().trigger('click')
    await flushPromises()
    expect(sent().artifacts).toEqual({ roles: { writer: WRITER } })
  })

  it('creates nothing while the roles in force could not be read', async () => {
    vi.mocked(cicdService.getVersion).mockRejectedValueOnce(new Error('down'))
    await open([{ id: 'v1', version: '1.0.0', is_active: true, artifacts: { roles: { writer: { text_chars: 10 } } } }])
    expect(body().find('[data-testid="version-roles-unread"]').exists()).toBe(true)
    expect(create().attributes('disabled')).toBeDefined()
    vi.mocked(cicdService.getVersion).mockResolvedValue({ id: 'v1', version: '1.0.0', artifacts: { roles: { writer: WRITER } } })
    await body().find('[data-action="read-roles"]').trigger('click')
    await flushPromises()
    expect(create().attributes('disabled')).toBeUndefined()
  })

  it('wants a name of its own for each role', async () => {
    await open()
    await body().find('[data-action="add-role"]').trigger('click')
    expect(create().attributes('disabled')).toBeDefined()
    await body().find('[data-field="name"]').setValue('writer')
    expect(create().attributes('disabled')).toBeUndefined()
  })

  it('is left out where the registry has no memory and the version in force no role', async () => {
    memory.value = 'off'
    await open([{ id: 'v1', version: '1.0.0', is_active: true, artifacts: {} }])
    expect(body().find('[data-testid="version-roles"]').exists()).toBe(false)
    await create().trigger('click')
    await flushPromises()
    expect('artifacts' in sent()).toBe(false)
  })

  it('reads and writes a role without losing a field', () => {
    const full = { ...WRITER, tools: ['memory'], boards: ['work room'] }
    expect(rolesOf(rowsOf({ writer: full }))).toEqual({ writer: full })
    expect(namesAreOwn(rowsOf({ a: {} }).concat(rowsOf({ a: {} })))).toBe(false)
  })
})
