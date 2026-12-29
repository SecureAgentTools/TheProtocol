import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0690 90-CT (C19): pictures in a support thread, on the desk's two screens: each ticket message shows its pictures (read
 * by the ticket), and the desk sends pictures with a reply: uploaded first, then named in that one reply.
 */
const h = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), admin: true, developerId: 1 }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: h.post, patch: vi.fn() } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAdmin: h.admin, user: { developer_id: h.developerId, is_admin: h.admin } }) }))
vi.mock('@/composables/useSupportStream', () => ({ useSupportStream: () => ({}) }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {}, params: {} }), useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }))

import AdminChatDesk from './AdminChatDesk.vue'
import SupportView from './SupportView.vue'
import DeskPictures from '@/components/support/DeskPictures.vue'

const opts = { global: { stubs: { Icon: true, RouterLink: true, 'router-link': true, ChatPicture: true } }, attachTo: document.body }
const PICTURE = { attachment_id: 'att-1', name: 'shot.png', mime: 'image/png', bytes: 40 }
const ticket = (over: Record<string, unknown> = {}) => ({ id: 7, developer_id: 6, subject: 'Help', status: 'open', priority: 'normal',
  category: 'bug', created_at: '2026-12-20T12:00:00Z', updated_at: '2026-12-20T12:00:00Z', developer_email: 'a@example.com',
  messages: [{ id: 5, ticket_id: 7, sender_type: 'user', sender_name: 'P', message: 'see', created_at: '2026-12-20T12:00:00Z',
    pictures: [PICTURE] }], ...over })
const png = (name = 'a.png') => new File([new Uint8Array([1, 2, 3])], name, { type: 'image/png' })
async function choose(w: ReturnType<typeof mount>, files: File[]) {
  const input = w.find('[data-testid="dp-file"]')
  Object.defineProperty(input.element, 'files', { value: files, configurable: true })
  await input.trigger('change')
}

beforeEach(() => {
  h.get.mockReset(); h.post.mockReset(); h.admin = true; h.developerId = 1
  h.get.mockImplementation(async (url: string) => {
    if (url.endsWith('/stats')) return { data: { open: 0, in_progress: 0, resolved: 0, closed: 0 } }
    if (url.endsWith('/review-grants')) return { data: { grants: [] } }
    if (url.endsWith('/tickets/7')) return { data: ticket() }
    if (url.endsWith('/tickets')) return { data: [ticket()] }
    return { data: {} }
  })
})
afterEach(() => { document.body.innerHTML = '' })

describe('the picker of the desk', () => {
  it('takes pictures only, and says why it left a file out', async () => {
    const w = mount(DeskPictures, { props: { ticketId: 7 }, ...opts })
    await choose(w, [png(), new File(['x'], 'notes.txt', { type: 'text/plain' })])
    expect(w.findAll('[data-testid="dp-chip"]').map(c => c.text())).toEqual(['a.png'])
    expect(w.find('[data-testid="dp-note"]').text()).toContain('notes.txt: a support thread takes pictures only.')
    expect(w.emitted('count')!.slice(-1)).toEqual([[1]])
  })

  it('takes five at most, a cross takes one back, and another ticket starts empty', async () => {
    const w = mount(DeskPictures, { props: { ticketId: 7 }, ...opts })
    await choose(w, [1, 2, 3, 4, 5, 6].map(n => png(`${n}.png`)))
    expect(w.findAll('[data-testid="dp-chip"]')).toHaveLength(5)
    await w.find('[data-testid="dp-chip"] button').trigger('click')
    expect(w.findAll('[data-testid="dp-chip"]')).toHaveLength(4)
    await w.setProps({ ticketId: 8 })
    expect(w.findAll('[data-testid="dp-chip"]')).toHaveLength(0)
    expect(w.emitted('count')!.slice(-1)).toEqual([[0]])
  })
})

describe('the chat desk', () => {
  it('shows a message\'s pictures, read by the ticket, and sends a picture-only reply', async () => {
    h.post.mockImplementation(async (url: string) => url.endsWith('/pictures')
      ? { data: { attachment_id: 'att-9' } } : { data: ticket() })
    const w = mount(AdminChatDesk, opts)
    await flushPromises()
    await (w.vm as any).openTicket(7)
    await flushPromises()
    const shown = w.findComponent({ name: 'ChatPicture' })
    expect(shown.props('path')).toBe('/admin/support/tickets/7/pictures/att-1')
    const send = () => w.find('[data-testid="acd-reply-send"]')
    expect(send().attributes('disabled')).toBeDefined()
    await choose(w, [png()])
    expect(send().attributes('disabled')).toBeUndefined()
    await send().trigger('click')
    await flushPromises()
    expect(h.post.mock.calls.map(c => c[0])).toEqual(['/admin/support/tickets/7/pictures', '/admin/support/tickets/7/reply'])
    expect(h.post.mock.calls[0]![1]).toBeInstanceOf(FormData)
    expect(h.post.mock.calls[1]![1]).toEqual({ message: '', attachment_ids: ['att-9'] })
    expect(w.findAll('[data-testid="dp-chip"]')).toHaveLength(0)
  })

  it('a picture that does not upload keeps the reply and the picture: nothing half is sent', async () => {
    h.post.mockRejectedValue({ response: { data: { detail: 'a support thread takes pictures only (PNG, JPEG, WebP or GIF)' } } })
    const w = mount(AdminChatDesk, opts)
    await flushPromises()
    await (w.vm as any).openTicket(7)
    await flushPromises()
    await w.find('[data-testid="acd-reply-input"]').setValue('look')
    await choose(w, [png()])
    await w.find('[data-testid="acd-reply-send"]').trigger('click')
    await flushPromises()
    expect(h.post.mock.calls).toHaveLength(1)
    expect(w.find('[data-testid="acd-err"]').text()).toContain('pictures only')
    expect((w.find('[data-testid="acd-reply-input"]').element as HTMLTextAreaElement).value).toBe('look')
    expect(w.findAll('[data-testid="dp-chip"]')).toHaveLength(1)
  })

  it('a reply without pictures is sent as before', async () => {
    h.post.mockResolvedValue({ data: ticket() })
    const w = mount(AdminChatDesk, opts)
    await flushPromises()
    await (w.vm as any).openTicket(7)
    await flushPromises()
    await w.find('[data-testid="acd-reply-input"]').setValue('hello')
    await w.find('[data-testid="acd-reply-send"]').trigger('click')
    await flushPromises()
    expect(h.post.mock.calls).toEqual([['/admin/support/tickets/7/reply', { message: 'hello' }]])
  })
})

describe('the support page', () => {
  async function opened() {
    const w = mount(SupportView, opts)
    await flushPromises()
    await (w.vm as any).loadTicketDetail(7)
    await flushPromises()
    return w
  }

  it('the desk on a person\'s ticket reads by the ticket and can attach', async () => {
    h.post.mockImplementation(async (url: string) => url.endsWith('/pictures')
      ? { data: { attachment_id: 'att-9' } } : { data: ticket() })
    const w = await opened()
    expect(w.findComponent({ name: 'ChatPicture' }).props('path')).toBe('/admin/support/tickets/7/pictures/att-1')
    await choose(w, [png()])
    await w.find('[data-testid="sp-reply-send"]').trigger('click')
    await flushPromises()
    expect(h.post.mock.calls[1]).toEqual(['/admin/support/tickets/7/reply', { message: '', attachment_ids: ['att-9'] }])
  })

  it('a person on their own ticket reads from their thread and attaches there, not here', async () => {
    h.admin = false; h.developerId = 6
    const w = await opened()
    expect(w.findComponent({ name: 'ChatPicture' }).props('path')).toBe('')
    expect(w.find('[data-testid="dp-attach"]').exists()).toBe(false)
  })
})
