// V0691 91-OL (sessionlogs2026/orders_v0691/DESIGN_91OL.md, decisions 3, 4, 7 and 8): an organization's own look, as the console draws it.
// The registry answers only what its checker accepts (services/org_look.py); the console reads every answer through the same rules again, because
// an entry of another registry arrives through the federated index and an older or a foreign registry may say anything:
//   the tagline  one line, at most 200 characters
//   the texts    about and work_with_us (public), welcome (members only, the registry sends it only to them): line breaks kept, at most 600
//   the colour   #rrggbb that can be seen on the console's ground (3 to 1 against #141d2d), else none. It is only ever the line beside the logo.
// Control and direction characters are taken out of every text. A text is drawn as text: nothing becomes a link, no markup.
// A text that speaks for a registry (the platform's name, or "official" and "verified by" in a sentence that also speaks of a registry) is not drawn: the
// same rule as the registry's checker, looked for in a folded copy of the text (speaksForRegistry). The console knows the platform's name and these
// words; the registry's own name and the names of the other organizations stay with the registry's checker.

export interface OrgLook {
  tagline: string | null
  accentColor: string | null
  about: string | null
  workWithUs: string | null
  welcome: string | null
}

export const NO_LOOK: OrgLook = Object.freeze({ tagline: null, accentColor: null, about: null, workWithUs: null, welcome: null }) as OrgLook

const TAGLINE_MAX = 200
const TEXT_MAX = 600
const GROUND = '#141d2d'
const HEX = /^#[0-9a-fA-F]{6}$/
// C0 and C1 controls (a line break is kept where a text may have lines), direction marks and embeddings, invisible joiners
const HIDDEN = /[\u0000-\u0009\u000b-\u001f\u007f-\u009f\u061c\u200b\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]/g
const HIDDEN_LINE = /[\u0000-\u001f\u007f-\u009f\u061c\u200b\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]/g
// the joiners (U+200C, U+200D): an emoji of several parts holds one, so they go only between two letters or digits of the Latin, Greek or Cyrillic
// alphabet, where all they can do is hide a word (the registry's rule, services/org_look.py)
const ALPHABET = '[\\p{Script=Latin}\\p{Script=Greek}\\p{Script=Cyrillic}0-9]'
const JOINER = new RegExp(`(?<=${ALPHABET})[\\u200c\\u200d]+(?=${ALPHABET})`, 'gu')

// 91-OL (DESIGN_91OL.md, after the six changes): services/org_look.py's words that speak for a registry, its words for "registry", "this network", "this platform" and
// its folded copy, in the console's regular expressions (a JS \b and \w know only ASCII, so the edges are written out)
const B = '(?<![\\p{L}\\p{N}_])'
const E = '(?![\\p{L}\\p{N}_])'
const WORDS = new RegExp([
  `${B}official${E}`, `${B}verified by${E}`,                                                       // en
  `${B}offiziell`, `${B}verifiziert (?:von|durch)${E}`, `${B}gepr\u00fcft (?:von|durch)${E}`,       // de
  `${B}oficial${E}`, `${B}verificad[oa]s? (?:por|pela|pelo)${E}`,                                  // es, pt
  `${B}officiel(?:le)?s?${E}`, `${B}v\u00e9rifi\u00e9e?s? par${E}`,                                // fr
  `${B}\u043e\u0444\u0438\u0446\u0438\u0430\u043b\u044c\u043d`, `${B}\u043f\u0440\u043e\u0432\u0435\u0440\u0435\u043d`,   // ru: official..., verified...
  '\u516c\u5f0f', '\u8a8d\u8a3c\u6e08',                                                         // ja: official, verified
  '\uacf5\uc2dd', '\uc778\uc99d',                                                               // ko: official, certified
  '\u5b98\u65b9', '\u8ba4\u8bc1', '\u8a8d\u8b49',                                              // zh: official, certified
].join('|'), 'u')
const REF_FOLDED = new RegExp(`${B}(?:registry|this\\s+(?:network|platform)|diese[srnm]?\\s+(?:netzwerk|plattform)`
  + `|(?:este|esta|neste|nesta|deste|desta)\\s+(?:registro|registo|red|rede|plataforma)|(?:ce|cette)\\s+(?:registre|r\u00e9seau|plateforme))${E}`, 'u')
const REF_PLAIN = new RegExp('\u0440\u0435\u0435\u0441\u0442\u0440'                                         // ru: registry
  + '|\u044d\u0442\\p{L}*\\s+(?:\u0441\u0435\u0442\\p{L}*|\u043f\u043b\u0430\u0442\u0444\u043e\u0440\u043c\\p{L}*)'   // ru: this network, this platform
  + '|\u30ec\u30b8\u30b9\u30c8\u30ea|\u3053\u306e\u30cd\u30c3\u30c8\u30ef\u30fc\u30af|\u3053\u306e\u30d7\u30e9\u30c3\u30c8\u30d5\u30a9\u30fc\u30e0'   // ja
  + '|\ub808\uc9c0\uc2a4\ud2b8\ub9ac|\uc774\\s*\ub124\ud2b8\uc6cc\ud06c|\uc774\\s*\ud50c\ub7ab\ud3fc'   // ko
  + '|\u6ce8\u518c\u8868|[\u672c\u6b64\u8be5](?:\u7f51\u7edc|\u5e73\u53f0)', 'u')                           // zh
/** the platform's own name: speaks for a registry wherever it stands, in one word ("the protocol" is ordinary English) */
export const PLATFORM_NAMES = ['TheProtocol']
// the folded copy: NFKC and lower case, then the Cyrillic and Greek letters that look like Latin ones read as Latin, 0 as o and 1 as l. One letter for
// one letter, so a place in the folded copy is the same place in the plain one. A hyphen inside a name is skipped by its pattern.
const LOOKALIKE: Record<string, string> = {
  '\u0430': 'a', '\u0432': 'b', '\u0435': 'e', '\u0451': 'e', '\u043a': 'k', '\u043c': 'm', '\u043d': 'h', '\u043e': 'o', '\u0440': 'p',
  '\u0441': 'c', '\u0442': 't', '\u0443': 'y', '\u0445': 'x', '\u0455': 's', '\u0456': 'i', '\u0457': 'i', '\u0458': 'j', '\u0501': 'd',
  '\u04bb': 'h', '\u051b': 'q', '\u051d': 'w', '\u04cf': 'l',
  '\u03b1': 'a', '\u03b2': 'b', '\u03b5': 'e', '\u03b7': 'n', '\u03b9': 'i', '\u03ba': 'k', '\u03bd': 'v', '\u03bf': 'o', '\u03c1': 'p',
  '\u03c4': 't', '\u03c5': 'u', '\u03c7': 'x', '\u03b3': 'y', '\u03c9': 'w', '\u03bc': 'u',
  '\u0131': 'i', '0': 'o', '1': 'l',
}
const LOOKALIKE_RX = new RegExp(`[${Object.keys(LOOKALIKE).join('')}]`, 'g')
const HYPHEN = '[-\\u2010\\u2011\\u00ad]?'
const SENTENCE_END = /[.!?;](?=\s|$)|[\u3002\uff01\uff1f\n]/g

const plainOf = (text: string) => text.normalize('NFKC').toLowerCase()
const foldOf = (plain: string) => plain.replace(LOOKALIKE_RX, (c) => LOOKALIKE[c])
const escape = (c: string) => c.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&')
function nameWords(name: string): string[] {
  return foldOf(plainOf(name)).split(/\s+/).map((w) => w.replace(/[-\u2010\u2011\u00ad]/g, '')).filter(Boolean)
}
function namePattern(name: string): string | null {
  const words = nameWords(name)
  return words.length ? words.map((w) => Array.from(w).map(escape).join(HYPHEN)).join('\\s+') : null
}
const PLATFORM = new RegExp(`${B}(?:${PLATFORM_NAMES.map(namePattern).filter(Boolean).join('|')})${E}`, 'u')

/** whether a text speaks for a registry, as the registry's checker judges it: the platform's name, or one of the words in a sentence that also speaks of a
 *  registry. The organization's own name is taken out first: it may write it. Only the search uses the folded copy, so no text is judged by its alphabet. */
export function speaksForRegistry(text: string, ownName?: string | null): boolean {
  let plain = plainOf(text)
  let folded = foldOf(plain)
  const own = typeof ownName === 'string' ? namePattern(ownName) : null
  if (own) {
    for (const m of Array.from(folded.matchAll(new RegExp(`${B}(?:${own})${E}`, 'gu')))) {
      const a = m.index ?? 0
      const b = a + m[0].length
      plain = plain.slice(0, a) + ' '.repeat(b - a) + plain.slice(b)
      folded = folded.slice(0, a) + ' '.repeat(b - a) + folded.slice(b)
    }
  }
  if (PLATFORM.test(folded)) return true
  let start = 0
  const ends = [...Array.from(plain.matchAll(SENTENCE_END)).map((m) => (m.index ?? 0) + m[0].length), plain.length]
  for (const end of ends) {
    const p = plain.slice(start, end)
    const f = folded.slice(start, end)
    start = end
    if ((WORDS.test(f) || WORDS.test(p)) && (REF_FOLDED.test(f) || REF_PLAIN.test(p))) return true
  }
  return false
}

function luminance(hex: string): number {
  const ch = (i: number) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * ch(1) + 0.7152 * ch(3) + 0.0722 * ch(5)
}

/** the WCAG contrast of two #rrggbb colours */
export function contrast(a: string, b: string = GROUND): number {
  const la = luminance(a)
  const lb = luminance(b)
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05)
}

/** a colour the console may draw as the line beside a logo, or null */
export function seenColor(v: unknown): string | null {
  return typeof v === 'string' && HEX.test(v) && contrast(v) >= 3 ? v.toLowerCase() : null
}

function oneLine(v: unknown, cap: number): string | null {
  if (typeof v !== 'string') return null
  const first = v.replace(/\r\n?/g, '\n').split('\n', 1)[0]
  const out = first.replace(HIDDEN_LINE, '').replace(JOINER, '').trim().slice(0, cap)
  return out || null
}

function lines(v: unknown, cap: number): string | null {
  if (typeof v !== 'string') return null
  const out = v.replace(/\r\n?/g, '\n').replace(HIDDEN, '').replace(JOINER, '').trim().slice(0, cap)
  return out || null
}

/** the look from a registry's answer: an organization's own (GET /organizations/{id}: `look`), one entry of a listed answer (its four fields), or an entry of the
 *  federated index (camelCase). What is missing or does not fit is null: the entry looks as it did before. */
export function readLook(o: any): OrgLook {
  if (!o || typeof o !== 'object') return NO_LOOK
  const src = o.look && typeof o.look === 'object' ? o.look : o
  const name = typeof o.name === 'string' ? o.name : null
  const own = (v: string | null) => (v && speaksForRegistry(v, name) ? null : v)
  return {
    tagline: own(oneLine(src.tagline, TAGLINE_MAX)),
    accentColor: seenColor(src.accent_color ?? src.accentColor),
    about: own(lines(src.about, TEXT_MAX)),
    workWithUs: own(lines(src.work_with_us ?? src.workWithUs, TEXT_MAX)),
    welcome: own(lines(src.welcome, TEXT_MAX)),
  }
}
