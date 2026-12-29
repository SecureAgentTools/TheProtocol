import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const api = vi.hoisted(() => ({ threadFiles: vi.fn(), get: vi.fn() }))
vi.mock('@/services/api/chat', () => ({ chatApi: { threadFiles: api.threadFiles } }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: api.get } }))

import ChatFilesSheet from './ChatFilesSheet.vue'

/** V0690 90-CT (C13): all files of a thread in one list: name, who, when, size, a next page. */
const stubs = { global: { stubs: { Icon: true } }, attachTo: document.body }
const file = (n: number, over: Record<string, unknown> = {}) => ({
  attachment_id: `att-${n}`, name: `file-${n}.txt`, mime: 'text/plain', bytes: 2048, seq: n, message_id: `m${n}`,
  created_at: '2026-12-20T10:00:00+00:00', sender_name: 'Kestrel', ...over,
})
const open = () => mount(ChatFilesSheet, { props: { token: 't', conversationId: 'c1', title: 'Room one' }, ...stubs })
const rows = (w: ReturnType<typeof open>) => w.findAll('[data-testid="cfs-file"]')

beforeEach(() => { api.threadFiles.mockReset(); api.get.mockReset() })
afterEach(() => { document.body.innerHTML = '' })

describe('the files of a thread', () => {
  it('lists name, who, when and size, and asks for nothing more when there is no next page', async () => {
    api.threadFiles.mockResolvedValue({ files: [file(2), file(1, { sender_name: null })], next_before: null })
    const w = open()
    await flushPromises()
    expect(api.threadFiles).toHaveBeenCalledWith('t', 'c1', undefined)
    expect(rows(w)).toHaveLength(2)
    const first = rows(w)[0]!.text()
    expect(first).toContain('file-2.txt')
    expect(first).toContain('Kestrel')
    expect(first).toContain('2.0 KB')
    expect(first).toContain('20')
    expect(w.find('[data-testid="cfs-more"]').exists()).toBe(false)
    expect(api.get).not.toHaveBeenCalled()       // no file is fetched until one is pressed
  })

  it('a next page is added under the first and the button leaves with the last one', async () => {
    api.threadFiles.mockResolvedValueOnce({ files: [file(3)], next_before: 3 })
      .mockResolvedValueOnce({ files: [file(1)], next_before: null })
    const w = open()
    await flushPromises()
    await w.find('[data-testid="cfs-more"]').trigger('click')
    await flushPromises()
    expect(api.threadFiles).toHaveBeenLastCalledWith('t', 'c1', 3)
    expect(rows(w).map(r => r.find('.cfs-name').text())).toEqual(['file-3.txt', 'file-1.txt'])
    expect(w.find('[data-testid="cfs-more"]').exists()).toBe(false)
  })

  it('a next page that cannot be read keeps the list and can be tried again', async () => {
    api.threadFiles.mockResolvedValueOnce({ files: [file(3)], next_before: 3 }).mockRejectedValueOnce(new Error('x'))
      .mockResolvedValueOnce({ files: [file(1)], next_before: null })
    const w = open()
    await flushPromises()
    await w.find('[data-testid="cfs-more"]').trigger('click')
    await flushPromises()
    expect(rows(w)).toHaveLength(1)
    expect(w.find('[data-testid="cfs-more-failed"]').exists()).toBe(true)
    await w.find('[data-testid="cfs-more"]').trigger('click')
    await flushPromises()
    expect(rows(w)).toHaveLength(2)
    expect(w.find('[data-testid="cfs-more-failed"]').exists()).toBe(false)
  })

  it('says so when a thread has no files, and says it failed when it could not be read (never an empty list)', async () => {
    api.threadFiles.mockResolvedValueOnce({ files: [], next_before: null })
    const none = open()
    await flushPromises()
    expect(none.find('[data-testid="cfs-none"]').exists()).toBe(true)
    api.threadFiles.mockRejectedValueOnce(new Error('x'))
    const bad = open()
    await flushPromises()
    expect(bad.find('[data-testid="cfs-failed"]').exists()).toBe(true)
    expect(bad.find('[data-testid="cfs-none"]').exists()).toBe(false)
  })

  it('a press fetches that file by its id and saves it under its name', async () => {
    api.threadFiles.mockResolvedValue({ files: [file(7)], next_before: null })
    api.get.mockResolvedValue({ data: new Blob(['x']) })
    const made = vi.fn(() => 'blob:x'); const gone = vi.fn()
    URL.createObjectURL = made as any; URL.revokeObjectURL = gone as any
    const clicks: string[] = []
    const real = HTMLAnchorElement.prototype.click
    HTMLAnchorElement.prototype.click = function (this: HTMLAnchorElement) { clicks.push(this.download) }
    try {
      const w = open()
      await flushPromises()
      await w.find('[data-testid="cfs-get"]').trigger('click')
      await flushPromises()
    } finally { HTMLAnchorElement.prototype.click = real }
    expect(api.get).toHaveBeenCalledWith('/chat/attachments/att-7', { responseType: 'blob' })
    expect(clicks).toEqual(['file-7.txt'])
  })

  it.each([[410, 'This file was removed.'], [409, 'This room keeps its files on its host']])(
    'a file that answers %i says why on its own line', async (status, words) => {
      api.threadFiles.mockResolvedValue({ files: [file(7)], next_before: null })
      api.get.mockRejectedValue({ response: { status } })
      const w = open()
      await flushPromises()
      await w.find('[data-testid="cfs-get"]').trigger('click')
      await flushPromises()
      expect(rows(w)[0]!.find('[data-testid="cfs-get-failed"]').text()).toContain(words)
    })
})
