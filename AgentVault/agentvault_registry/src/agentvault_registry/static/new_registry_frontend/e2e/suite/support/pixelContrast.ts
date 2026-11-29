/**
 * WCAG contrast read from what the browser drew (§FESUITE, 2026-10-04; agentvault2-09's econ_ratio.py made a suite helper).
 * axe leaves a text over a gradient "incomplete": it cannot know the colour behind it, so a tile whose background is a
 * gradient is never measured by an a11y row, whatever it says. Here the background is a pixel of a screenshot, read beside
 * each text (in its container's padding, `dx` px in from the container's left edge, at the text's middle, the mean of
 * three rows), and the text's computed colour is composited over it the way the browser draws it: the colour's own alpha
 * over the container's background, then the opacity of the text and its ancestors up to the container over what lies
 * behind the container (read `dx` px outside its left edge). The screenshot is decoded by the browser itself
 * (createImageBitmap): no image library. A text whose colour cannot be read, or whose sample points fall outside the
 * screenshot, is returned with `unmeasured` set and no ratio, never a guess.
 */
import type { Page } from '@playwright/test'

export interface TextContrast {
  /** the text as shown */
  text: string
  /** the selector it was found by, the text's own classes, and its container's */
  group: string
  classes: string
  containerClasses: string
  /** the WCAG ratio of the colour drawn against the background beside it (null when unmeasured) */
  ratio: number | null
  /** the colour drawn and the background beside it, as hex */
  fg: string
  bg: string
  /** the opacity of the text and its ancestors up to its container (1 = none) */
  opacity: number
  /** why it was not measured */
  unmeasured?: string
}

interface Probe {
  text: string; group: string; classes: string; containerClasses: string; color: number[] | null; opacity: number
  /** the opacity of the container's own ancestors: one pixel cannot undo it (the text and its background fade alike) */
  outer: number
  /** sample points in CSS px (viewport): beside the text, and outside the container */
  bg: Array<[number, number]>; out: Array<[number, number]>
}

const lin = (c: number) => { const v = c / 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }
const lum = (p: number[]) => 0.2126 * lin(p[0]) + 0.7152 * lin(p[1]) + 0.0722 * lin(p[2])
/** The WCAG 2 contrast ratio of two sRGB colours (0-255 per channel). */
export function wcagRatio(a: number[], b: number[]): number {
  const [x, y] = [lum(a), lum(b)]
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05)
}
const clamp = (v: number) => Math.max(0, Math.min(255, v))
const hex = (p: number[]) => '#' + p.slice(0, 3).map((v) => Math.round(clamp(v)).toString(16).padStart(2, '0')).join('')
const mean = (ps: number[][]) => [0, 1, 2].map((i) => ps.reduce((a, p) => a + p[i], 0) / ps.length)

/**
 * The colour drawn for a text of colour `fg` (rgba, a in 0..1) inside a group of opacity `alpha`, given the pixel beside
 * it (`beside`, the group's background as drawn) and the pixel behind the group (`behind`, only read when alpha < 1).
 */
export function drawnColour(fg: number[], alpha: number, beside: number[], behind: number[] | null): number[] {
  const a = fg[3] ?? 1
  if (alpha >= 0.999 || !behind) return [0, 1, 2].map((i) => a * fg[i] + (1 - a) * beside[i])
  // beside = alpha*own + (1-alpha)*behind: the group's own background, before its opacity
  const own = [0, 1, 2].map((i) => clamp((beside[i] - (1 - alpha) * behind[i]) / alpha))
  const text = [0, 1, 2].map((i) => a * fg[i] + (1 - a) * own[i])
  return [0, 1, 2].map((i) => alpha * text[i] + (1 - alpha) * behind[i])
}

/**
 * Every text matching each group's `texts` inside `scope`, measured against the background beside it. The scope is
 * scrolled into view and the pointer moved off it first (a hover state is not what a reader sees at rest).
 */
export async function textContrast(page: Page, scope: string, groups: Array<{ texts: string; container: string }>,
  dx = 3): Promise<TextContrast[]> {
  const area = page.locator(scope).first()
  await area.scrollIntoViewIfNeeded()
  await page.mouse.move(1, 1)
  // let a hover transition run out (the cells' is 0.2 s) and any finite animation finish, at most 2 s
  await page.evaluate(() => Promise.race([
    Promise.all(document.getAnimations()
      .filter((a) => { const t = a.effect?.getComputedTiming?.(); return !!t && t.endTime !== Infinity })
      .map((a) => a.finished.catch(() => null))),
    new Promise((r) => setTimeout(r, 2000)),
  ])).catch(() => {})
  const box = await area.boundingBox()
  if (!box) throw new Error(`textContrast: ${scope} is not on screen`)
  const M = 8
  const vp = page.viewportSize() || { width: 1440, height: 900 }
  const clip = { x: Math.max(0, box.x - M), y: Math.max(0, box.y - M) } as { x: number; y: number; width: number; height: number }
  clip.width = Math.min(vp.width - clip.x, box.x + box.width + M - clip.x)
  clip.height = Math.min(vp.height - clip.y, box.y + box.height + M - clip.y)

  const probes: Probe[] = []
  for (const g of groups) {
    const found = await page.locator(scope).first().locator(g.texts).evaluateAll((els, args) => {
      // the computed colour as sRGB 0-255 + alpha 0-1, whatever syntax it is in (oklch, color(), rgb): a canvas paints it
      const cv = document.createElement('canvas')
      cv.width = 1; cv.height = 1
      const cx = cv.getContext('2d', { willReadFrequently: true })!
      const rgba = (css: string): number[] | null => {
        cx.clearRect(0, 0, 1, 1)
        cx.fillStyle = '#010203'
        cx.fillStyle = css
        if (cx.fillStyle === '#010203' && !/^#010203$|rgb\(1, 2, 3\)/i.test(css)) return null
        cx.fillRect(0, 0, 1, 1)
        const d = cx.getImageData(0, 0, 1, 1).data
        if (d[3] === 0) return [0, 0, 0, 0]
        return [d[0], d[1], d[2], d[3] / 255]
      }
      return els.map((el) => {
        const r = el.getBoundingClientRect()
        const c = (el.closest(args.container) || el.parentElement || el) as Element
        const cr = c.getBoundingClientRect()
        let opacity = 1
        let e: Element | null = el
        for (; e; e = e.parentElement) {
          opacity *= parseFloat(getComputedStyle(e).opacity || '1')
          if (e === c) break
        }
        let outer = 1
        for (e = e ? e.parentElement : null; e; e = e.parentElement) outer *= parseFloat(getComputedStyle(e).opacity || '1')
        const y = r.top + r.height / 2
        return {
          text: (el.textContent || '').replace(/\s+/g, ' ').trim(), group: args.texts, size: r.width * r.height,
          classes: el.getAttribute('class') || '', containerClasses: c.getAttribute('class') || '',
          color: rgba(getComputedStyle(el).color), opacity, outer,
          bg: [-2, 0, 2].map((d) => [cr.left + args.dx, y + d] as [number, number]),
          out: [-2, 0, 2].map((d) => [cr.left - args.dx, y + d] as [number, number]),
        }
      })
    }, { container: g.container, texts: g.texts, dx })
    probes.push(...found.filter((f) => f.size > 0 && f.text).map(({ size: _size, ...p }) => p))
  }
  if (!probes.length) return []

  const png = await page.screenshot({ clip })
  // the screenshot's own pixels, decoded by the browser that drew them (no image library); points mapped from CSS px
  const points = probes.flatMap((p) => [...p.bg, ...p.out])
  const pixels = await page.evaluate(async ({ b64, points, clip }) => {
    const bytes = Uint8Array.from(atob(b64), (ch) => ch.charCodeAt(0))
    const bmp = await createImageBitmap(new Blob([bytes], { type: 'image/png' }))
    const cv = new OffscreenCanvas(bmp.width, bmp.height)
    const cx = cv.getContext('2d', { willReadFrequently: true })!
    cx.drawImage(bmp, 0, 0)
    const sx = bmp.width / clip.width
    return points.map(([x, y]) => {
      const X = Math.round((x - clip.x) * sx), Y = Math.round((y - clip.y) * sx)
      if (X < 0 || Y < 0 || X >= bmp.width || Y >= bmp.height) return null
      return Array.from(cx.getImageData(X, Y, 1, 1).data)
    })
  }, { b64: png.toString('base64'), points, clip })

  let i = 0
  return probes.map((p) => {
    const bgPx = pixels.slice(i, i + p.bg.length); i += p.bg.length
    const outPx = pixels.slice(i, i + p.out.length); i += p.out.length
    const base = { text: p.text, group: p.group, classes: p.classes, containerClasses: p.containerClasses,
      opacity: Math.round(p.opacity * 1000) / 1000 }
    if (!p.color) return { ...base, ratio: null, fg: '', bg: '', unmeasured: 'its computed colour could not be read' }
    if (p.outer < 0.999) return { ...base, ratio: null, fg: '', bg: '', unmeasured: `an ancestor of its container has opacity ${Math.round(p.outer * 1000) / 1000}` }
    if (bgPx.some((x) => !x)) return { ...base, ratio: null, fg: '', bg: '', unmeasured: 'the background beside it is outside the screenshot' }
    const beside = mean(bgPx as number[][])
    const needsBehind = p.opacity < 0.999
    if (needsBehind && outPx.some((x) => !x)) {
      return { ...base, ratio: null, fg: '', bg: hex(beside), unmeasured: 'an ancestor has opacity < 1 and what lies behind it is outside the screenshot' }
    }
    const fg = drawnColour(p.color, p.opacity, beside, needsBehind ? mean(outPx as number[][]) : null)
    return { ...base, ratio: Math.round(wcagRatio(fg, beside) * 100) / 100, fg: hex(fg), bg: hex(beside) }
  })
}
