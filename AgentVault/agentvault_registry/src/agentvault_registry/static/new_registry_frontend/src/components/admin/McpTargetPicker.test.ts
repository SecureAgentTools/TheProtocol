import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0677 77-RT: the MCP tester's target picker. The server classifies each target (GET /admin/mcp-tester/targets); the picker shows every
 * target, disables the ones that do not fit the chosen suite with the reason, moves to a fitting one when the suite changes, says why a
 * misfit is not offered, and names both halves of the regulator gate on the regulator suite. A registry before V0677 (404) shows nothing
 * and blocks nothing: the server decides.
 */
const h = vi.hoisted(() => ({ listTargets: vi.fn() }))
vi.mock('@/services/api/mcpTester', () => ({ mcpTesterApi: { listTargets: h.listTargets } }))

import McpTargetPicker from './McpTargetPicker.vue'

const last = <T>(xs: T[] | undefined): T | undefined => (xs && xs.length ? xs[xs.length - 1] : undefined)

const REG = 'flow_regulator_frame_complete'
const MCP = 'flow_mcp_lifecycle_complete'
const target = (key: string, name: string, offers: Record<string, { fits: boolean; why: string }>, over = {}) => ({
  key, name, url: `https://${key}.example.org`, trust_domain: null, kind: 'frame', source: 'peer', parent: null, sandbox: true, sandbox_why: '',
  regulator: false, regulator_why: '', reachable: true, operators: [], offers, ...over })
const ANSWER = {
  default_target: 'sandbox-alpha', test_genesis: ['sandbox-a.example.org'],
  targets: [
    target('sandbox-alpha', 'Sandbox Alpha', { [MCP]: { fits: true, why: '' }, [REG]: { fits: false, why: 'Sandbox Alpha is not a regulator frame: its licence carries no regulator role' } }, { source: 'configured' }),
    target('sandbox-regulator', 'Sandbox Regulator', { [MCP]: { fits: true, why: '' }, [REG]: { fits: true, why: '' } }, { regulator: true }),
    target('eu', 'EU', { [MCP]: { fits: false, why: 'EU is not proven sandbox: its licence does not verify to a test genesis' }, [REG]: { fits: false, why: 'EU is not proven sandbox: its licence does not verify to a test genesis' } }, { sandbox: false }),
  ],
}

describe('the MCP tester\'s target picker (V0677 77-RT)', () => {
  beforeEach(() => { h.listTargets.mockReset() })

  it('offers the configured target for a suite it fits, and shows the misfits disabled with their reasons', async () => {
    h.listTargets.mockResolvedValue(ANSWER)
    const w = mount(McpTargetPicker, { props: { flowName: MCP, modelValue: '' } })
    await flushPromises()
    expect(last(w.emitted('update:modelValue'))).toEqual(['sandbox-alpha'])
    await w.setProps({ modelValue: 'sandbox-alpha' })
    const opts = w.findAll('[data-testid="mcp-target-select"] option')
    expect(opts.map((o) => [o.attributes('value'), o.attributes('disabled') !== undefined])).toEqual([
      ['sandbox-alpha', false], ['sandbox-regulator', false], ['eu', true]])
    expect(opts[2]?.text()).toContain('not offered')
    expect(w.find('[data-testid="mcp-target-why"]').exists()).toBe(false)
    expect(w.findAll('[data-testid="mcp-target-other"]').map((x) => x.text())).toEqual([
      'EU: EU is not proven sandbox: its licence does not verify to a test genesis'])
    expect(last(w.emitted('fit'))).toEqual([{ fits: true, why: '', read: true }])
    expect(w.find('[data-testid="mcp-regulator-note"]').exists()).toBe(false)
  })

  it('moves to the regulator frame for the regulator suite and names both halves of the gate', async () => {
    h.listTargets.mockResolvedValue(ANSWER)
    const w = mount(McpTargetPicker, { props: { flowName: MCP, modelValue: 'sandbox-alpha' } })
    await flushPromises()
    await w.setProps({ flowName: REG })
    expect(last(w.emitted('update:modelValue'))).toEqual(['sandbox-regulator'])
    await w.setProps({ modelValue: 'sandbox-regulator' })
    expect(last(w.emitted('fit'))).toEqual([{ fits: true, why: '', read: true }])
    const note = w.find('[data-testid="mcp-regulator-note"]').text()
    expect(note).toContain('two-person certificate writes')
    expect(note).toContain('regulator gate script, which runs this suite')
    expect(w.findAll('[data-testid="mcp-target-other"]').map((x) => x.text())[0]).toContain('Sandbox Alpha: Sandbox Alpha is not a regulator frame')
  })

  it('with no target fitting, it stays on the configured one, says why, and reports the misfit so Run stays off', async () => {
    h.listTargets.mockResolvedValue({ ...ANSWER, default_target: 'eu', targets: [ANSWER.targets[2]] })
    const w = mount(McpTargetPicker, { props: { flowName: MCP, modelValue: '' } })
    await flushPromises()
    await w.setProps({ modelValue: 'eu' })
    expect(w.find('[data-testid="mcp-target-why"]').text()).toBe('Not offered for this suite: EU is not proven sandbox: its licence does not verify to a test genesis')
    expect(last(w.emitted('fit'))).toEqual([{ fits: false, why: 'EU is not proven sandbox: its licence does not verify to a test genesis', read: true }])
  })

  it('a registry before V0677 (no /targets) shows nothing and blocks nothing', async () => {
    h.listTargets.mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } }))
    const w = mount(McpTargetPicker, { props: { flowName: MCP, modelValue: '' } })
    await flushPromises()
    expect(w.find('[data-testid="mcp-target-picker"]').exists()).toBe(false)
    expect(last(w.emitted('fit'))).toEqual([{ fits: true, why: '', read: false }])
  })

  it('a failed read says so with Read again, and leaves the decision to the server', async () => {
    h.listTargets.mockRejectedValueOnce(Object.assign(new Error('502'), { response: { status: 502 } })).mockResolvedValueOnce(ANSWER)
    const w = mount(McpTargetPicker, { props: { flowName: MCP, modelValue: '' } })
    await flushPromises()
    expect(w.find('[data-read-failed]').exists()).toBe(true)
    expect(last(w.emitted('fit'))).toEqual([{ fits: true, why: '', read: false }])
    await w.find('[data-testid="read-failed-retry"]').trigger('click')
    await flushPromises()
    expect(h.listTargets).toHaveBeenLastCalledWith(true)
    expect(w.find('[data-read-failed]').exists()).toBe(false)
  })
})
