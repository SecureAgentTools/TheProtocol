/** V0689 89-OC: whether a colour reads as small text on a background (WCAG contrast, 4.5 to 1). A colour this cannot read counts
 *  as readable: the page then draws it as it would without this check. */
function channels(colour: string): [number, number, number] | null {
  const c = String(colour || '').trim()
  const hex = /^#([0-9a-f]{6})$/i.exec(c)
  if (hex) return [0, 2, 4].map((i) => parseInt(hex[1].slice(i, i + 2), 16)) as [number, number, number]
  const rgb = /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)/i.exec(c)
  return rgb ? [Number(rgb[1]), Number(rgb[2]), Number(rgb[3])] : null
}

const luminance = ([r, g, b]: [number, number, number]) => [r, g, b]
  .map((v) => v / 255)
  .map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
  .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0)

export function readsOn(fg: string, bg: string, min = 4.5): boolean {
  const a = channels(fg), b = channels(bg)
  if (!a || !b) return true
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05) >= min
}

/** The first painted background behind an element; empty when there is none to read. */
export function backgroundOf(el: Element | null): string {
  for (let e = el; e; e = e.parentElement) {
    const bg = getComputedStyle(e).backgroundColor
    if (bg && bg !== 'transparent' && !/^rgba\([^)]*,\s*0\)$/.test(bg)) return bg
  }
  return ''
}
