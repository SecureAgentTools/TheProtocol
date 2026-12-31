// The two guards of tests/unit/setup.ts, each asked here: no request leaves a test, and no mounted page outlives its test.
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import { defineComponent, onUnmounted, h } from 'vue'
import axios from 'axios'

describe('a request nobody stands in for', () => {
  it('fails at once and names its address: fetch', async () => {
    await expect(fetch('/api/v1/nobody')).rejects.toThrow('no stand-in for GET /api/v1/nobody')
  })

  it('fails at once and names its address: axios, as a network error that keeps its request', async () => {
    const failed: any = await axios.create({ baseURL: '/api/v1' }).post('/nobody', {}).catch((e) => e)
    expect(failed.message).toContain('no stand-in for POST')
    expect(failed.message).toContain('/api/v1/nobody')
    expect(failed.config?.url).toBe('/nobody')
    expect(failed.response).toBeUndefined()
  })
})

describe('what a test leaves mounted', () => {
  let gone = 0
  const Page = defineComponent({ setup() { onUnmounted(() => { gone++ }); return () => h('div') } })

  it('is mounted and left there', () => {
    mount(Page)
    expect(gone).toBe(0)
  })

  it('is taken down before the next test', () => {
    expect(gone).toBe(1)
  })
})
