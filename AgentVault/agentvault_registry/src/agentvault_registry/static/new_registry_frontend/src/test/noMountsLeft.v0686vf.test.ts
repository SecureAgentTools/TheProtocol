// V0686 86-VF: the check that a test leaves nothing mounted, with its controls, and what the landing hero's test files owe:
// each file that mounts the hero runs the check (a mounted hero holds a timer, two polls and the globe's async load), and
// each stand-in for the globe is an ES module, as the globe itself is.
import fs from 'node:fs'
import path from 'node:path'
import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, onMounted, onUnmounted } from 'vue'
import { requireNoMountsLeft, trackMounts } from './noMountsLeft'

describe('what a test leaves mounted (V0686 86-VF)', () => {
  const life: string[] = []
  const Timed = defineComponent({
    setup() {
      let timer: ReturnType<typeof setTimeout> | undefined
      onMounted(() => { timer = setTimeout(() => life.push('fired'), 800) })
      onUnmounted(() => { clearTimeout(timer); life.push('unmounted') })
      return () => h('p')
    },
  })
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })

  describe('trackMounts', () => {
    const unmountLeft = trackMounts()
    beforeEach(() => { life.length = 0 })

    it('counts it and unmounts it, so its timer never fires', () => {
      mount(Timed)
      mount(Timed, { attachTo: document.body })
      expect(unmountLeft()).toBe(2)
      vi.advanceTimersByTime(2000)
      expect(life).toEqual(['unmounted', 'unmounted'])
      expect(unmountLeft(), 'the next test starts clean').toBe(0)
    })

    it('its control: a mount nobody unmounts does fire its timer', () => {
      mount(Timed)
      vi.advanceTimersByTime(2000)
      expect(life).toEqual(['fired'])
      expect(unmountLeft()).toBe(1)
    })

    it('does not count what the test unmounted itself', () => {
      const first = mount(Timed)
      mount(Timed).unmount()
      first.unmount()
      expect(life).toEqual(['unmounted', 'unmounted'])
      expect(unmountLeft()).toBe(0)
    })
  })

  describe('requireNoMountsLeft', () => {
    const after: Array<() => void> = []
    requireNoMountsLeft((check) => { after.push(check) })

    it('fails the test that left a mount behind and unmounts it, so the next test starts clean', () => {
      life.length = 0
      mount(Timed)
      expect(after[0]).toThrow(/mounts this test left behind/)
      expect(life).toEqual(['unmounted'])
      expect(after[0]).not.toThrow()
    })
  })
})

describe("the landing hero's test files (V0686 86-VF)", () => {
  const SRC = path.resolve(__dirname, '..')
  const testFiles = (dir: string): string[] => fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = path.join(dir, e.name)
    return e.isDirectory() ? testFiles(p) : /\.(test|spec)\.ts$/.test(e.name) ? [p] : []
  })
  const texts = testFiles(SRC).map((f) => ({ file: path.relative(SRC, f), text: fs.readFileSync(f, 'utf8') }))

  it('each file that mounts the hero requires that its tests leave nothing mounted', () => {
    const hero = texts.filter((f) => /\b(?:shallowMount|mount)\(\s*StoryHero\b/.test(f.text))
    expect(hero.length, 'the control: the scan finds the files that mount the hero').toBeGreaterThanOrEqual(4)
    expect(hero.filter((f) => !/^requireNoMountsLeft\(afterEach\)/m.test(f.text)).map((f) => f.file)).toEqual([])
  })

  it("each stand-in for the globe is an ES module, so the hero's async loader takes its default export", () => {
    // the whole vi.mock call: up to the next line that starts a statement
    const globes = texts.flatMap((f) => [...f.text.matchAll(/^vi\.mock\('@\/views\/AgentWorldCesium\.vue',[\s\S]*?\n(?=\S)/gm)]
      .map((m) => ({ file: f.file, call: m[0] })))
    expect(globes.length, 'the control: the scan finds the stand-ins').toBeGreaterThanOrEqual(4)
    expect(globes.filter((g) => !/\b__esModule: true\b/.test(g.call)).map((g) => g.file)).toEqual([])
  })
})
