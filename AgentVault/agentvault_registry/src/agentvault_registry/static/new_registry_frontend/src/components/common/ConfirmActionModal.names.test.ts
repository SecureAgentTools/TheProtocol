import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import DOMPurify from 'dompurify'
import ConfirmActionModal from './ConfirmActionModal.vue'

/**
 * The confirm dialog shows names as text: its message goes through DOMPurify with the emphasis tags the callers use and
 * nothing else (orders_v0691/CUT6_V0691.md point 1).
 *
 * What the cleaner takes out cannot be seen here: the tests' DOM (happy-dom) stops DOMPurify's node iterator at its first
 * removal, so it hands every input back unchanged. These tests hold the dialog to the cleaner and to its settings, which
 * were run in Chromium.
 */
let mounted: VueWrapper | null = null
afterEach(() => { mounted?.unmount(); mounted = null; document.body.innerHTML = ''; vi.restoreAllMocks() })

function show(message: string): HTMLElement {
  mounted = mount(ConfirmActionModal, { attachTo: document.body, props: { show: true, title: 't', message }, global: { stubs: { Icon: true } } })
  return document.body.querySelector('.ca-modal-message') as HTMLElement
}

const SETTINGS = {
  ALLOWED_TAGS: ['strong', 'b', 'em', 'i', 'code', 'br'], ALLOWED_ATTR: ['class'], ALLOW_DATA_ATTR: true, ALLOW_ARIA_ATTR: false,
}

describe('a name in the confirm dialog', () => {
  const NAMES = {
    'an image': '<img src="x" onerror="window.__named = 1">',
    'a link': '<a href="javascript:window.__named = 1">open</a>',
    'a script': '<script>window.__named = 1</script>',
    'a style': '<style>.ca-modal { display: none }</style>',
  }
  for (const [what, name] of Object.entries(NAMES)) {
    it(`that is ${what} is shown only as the cleaner returns it, with these settings`, () => {
      const clean = vi.spyOn(DOMPurify, 'sanitize').mockReturnValue('\n<strong>cleaned</strong>' as never)
      const box = show(`Remove <strong>${name}</strong>?`)
      expect(box.innerHTML).toBe('<strong>cleaned</strong>')
      expect(clean).toHaveBeenCalledWith(`\nRemove <strong>${name}</strong>?`, SETTINGS)
    })
  }

  it('is cleaned again when the message changes', async () => {
    const clean = vi.spyOn(DOMPurify, 'sanitize')
    show('one')
    await mounted!.setProps({ message: 'two' })
    expect(clean.mock.calls.map((c) => c[0])).toEqual(['\none', '\ntwo'])
  })

  it('keeps every form the callers use today', () => {
    const box = show('<strong>Acme</strong> <b>2</b> <em>new</em> <i>old</i> <code class="ca-id">did:x:1</code><br>'
      + 'Move from <strong data-testid="org-move-from">North</strong><br/>to <code>South</code>.')
    expect(box.innerHTML).toBe('<strong>Acme</strong> <b>2</b> <em>new</em> <i>old</i> <code class="ca-id">did:x:1</code><br>'
      + 'Move from <strong data-testid="org-move-from">North</strong><br>to <code>South</code>.')
  })

  it('a name a caller already escaped is not escaped twice, and a plain one stays as typed', () => {
    expect(show("Remove <strong>O&#39;Brien &amp; Co &lt;x&gt;</strong>?").textContent).toBe("Remove O'Brien & Co <x>?")
    mounted?.unmount()
    document.body.innerHTML = ''
    expect(show("Remove <strong>O'Brien & Co</strong>?").textContent).toBe("Remove O'Brien & Co?")
  })
})
