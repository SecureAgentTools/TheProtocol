/**
 * The guided tours' coach text (V0681 80-F5): minimal, safe markdown. Escape first, then **bold**, *emphasis*, `code` and [text](https://...)
 * links, and paragraph breaks. A code span is kept whole: no emphasis or link reaches inside one. Emphasis needs its asterisks against the
 * word they mark (`*you*`), so "5 * 3" and a mid-word asterisk stay as they are. The jurisdiction tour's "*you* permits" printed its
 * asterisks while the coach rendered bold only.
 */
export function tourMarkdown(s: string): string {
  const esc = String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  // a code span waits as a placeholder while emphasis and links render, then comes back whole: bold around it still works
  // ("**`contract.template.publish`**"), and nothing reaches inside it
  const codes: string[] = []
  const html = esc
    .replace(/`([^`]+)`/g, (_m, c: string) => { codes.push(c); return `\u0000${codes.length - 1}\u0000` })
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*\w])\*(?=\S)([^*\n]*?\S)\*(?![*\w])/g, '$1<em>$2</em>')
    .replace(/\[([^\]]+)\]\((https?:[^)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
    .replace(/\u0000(\d+)\u0000/g, (_m, i: string) => `<code>${codes[Number(i)]}</code>`)
  return html.split(/\n\n+/).map((p) => `<p>${p.replace(/\n/g, '<br>')}</p>`).join('')
}
