/**
 * A lineage node's name in the Forge tree, as at most two lines that break between words (V0681 80-F2: the tree cut names at 20 characters,
 * "Lantern Templates (d"). A word longer than a line, or a name that needs a third line, ends in an ellipsis; the node's tooltip carries the
 * whole name. Pure, so the tree's template only binds.
 */
export function forgeNodeLines(name: string, width = 20, maxLines = 2): string[] {
  const words = String(name || '').trim().split(/\s+/).filter(Boolean)
  if (!words.length) return ['']
  const lines: string[] = []
  let cur = ''
  for (const w of words) {
    const word = w.length > width ? `${w.slice(0, width - 1)}…` : w
    if (!cur) cur = word
    else if (`${cur} ${word}`.length <= width) cur = `${cur} ${word}`
    else { lines.push(cur); cur = word }
  }
  if (cur) lines.push(cur)
  if (lines.length <= maxLines) return lines
  const kept = lines.slice(0, maxLines)
  const last = kept[maxLines - 1]
  kept[maxLines - 1] = `${last.length >= width ? last.slice(0, width - 1) : last}…`
  return kept
}
