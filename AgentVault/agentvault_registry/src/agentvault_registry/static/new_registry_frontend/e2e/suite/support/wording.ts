/**
 * The critical wording, as a reader meets it on a page (agentvault2-5b, 2026-10-25; W5 of
 * sessionlogs2026/PLAN_2026-10-25_COMPLIANT_OPENING.md, the request relayed by agentvault2-69: "i want the illegal wording
 * completly gone before opening"). The words are the plan's table: journal 52's guard list (the BaFin lane's) plus
 * insurance, APY/APR and tokenomics, and AGORA's old securities words "share(s)" and "float" (his 09-21 list: shares are
 * points, the IPO float is the launch allocation), the same set agentvault2-69's scanner reads in the source
 * (scratchpad/compliant/scan_wording.py, its WORD and SOFT kinds): keep the two in step.
 *
 * What is read: every visible text node (data the page renders included: agent cards, templates, names), the
 * title, aria-label, placeholder and alt of visible elements, and the document's title. Never a hit: a name a client
 * calls or a ledger stores (P1 in the plan: renamed beside the old name, not here): a word inside a token holding "_",
 * ".", "/" or ":" (staking.manage, /staking/stake, "token":), a camelCase or PascalCase token (unstakeTokens), a
 * generated slug of three or more lowercase parts (fedsuite-ironkey-stake-e740bc4e), a header's name
 * (X-Capability-Token), and code: in a code sample or
 * inline code only a comment's words count (require('crypto') is a module's name, a CSS float is a property; a
 * "# staking is off" comment is prose).
 *
 * A hit in a KEPT SENSE (agentvault2-69's list, 2026-10-25, the one a hard gate may not fail on) is returned with its
 * sense in `kept`: the inventory shows it, a row never fails on it. The senses, each with its reason, are SENSES below
 * (a phrase around the word), CUES (a soft word's sense read from its own sentence), the negation (the compliant
 * statements: "not investments", "No insurance.", "Zero revenue share") and, until the target runs V0644, the journal's
 * screenshot alt texts (agentvault2-69's retakes for V0644), and on /admin/console-suite the suite's own records (RECORDS:
 * its lifecycles' and steps' names, what they said, the runner's log; the page's own headings and labels stay checked).
 * "cryptographic" never matches.
 * It runs against V0643 or later (the release that carries W1/W2's wording; the target's release is its card's, as
 * global-setup.ts reads it) and wherever FESUITE_WORDING=1 asks for it; FESUITE_WORDING=0 turns it off. Each page's
 * wording is then a row of its own (routes.spec.ts), which the nightly runner reads apart (report mode until his
 * opening gate: agentvault2-d6 and agentvault2-69, 2026-10-25).
 */
import type { Page } from '@playwright/test'
import { TARGET_RELEASE } from './env'

export const WORDING_ON = process.env.FESUITE_WORDING === '1' || (process.env.FESUITE_WORDING !== '0' && TARGET_RELEASE >= 643)
/** the release that carries the journal's retaken screenshots (agentvault2-69): their alt texts are kept before it */
const JOURNAL_RETAKES_IN = 644
/** a page's own records, read as records, not as the console's wording (agentvault2-69, 2026-10-25): page -> the
 *  elements that hold them */
const RECORDS: Record<string, string> = {
  '/admin/console-suite': '.cs-tool, .cs-said, .cs-lc-title, .cs-tag, .cs-step-name, .cs-step-said, .cs-log, .cs-run-scope',
}
/** The elements of a page that hold the suite's own records ('' on every other page): what a run said, quoted back. */
export function recordsOn(path: string): string {
  return RECORDS[path] || ''
}

/** One hit: the word, where it stood (text, an attribute, a code comment, the document title), the sentence around
 *  it, and the kept sense it stands in, if any (logged, never failing a row). */
export interface WordingHit { word: string; where: string; text: string; kept?: string }

export async function criticalWording(page: Page, path: string): Promise<WordingHit[]> {
  const blueprint = /^\/blueprints(\/|$)/.test(path)
  const journal = /^\/blog(\/|$)/.test(path)
  const journalAlt = journal && (!TARGET_RELEASE || TARGET_RELEASE < JOURNAL_RETAKES_IN)
  const records = RECORDS[path] || ''
  return page.evaluate(({ blueprint, journal, journalAlt, records }) => {
    const WORD = new RegExp(String.raw`\b(staking|staked|stakes?|unstak\w*|restak\w*|rewards?|yields?|interest rates?|`
      + String.raw`dividends?|shareholders?|shares?|stocks?|stock market|invest(?:s|ed|ing|ment|ments|or|ors)?|profit share|profits?|`
      + String.raw`revenue|earn(?:s|ed|ing|ings)?|crypto(?!graph)\w*|on-chain|tokenomics|token economy|utility tokens?|tokens?|`
      + String.raw`floats?|floated|insurance|premiums?|banks?|banking|central bank|e-money|securities)\b`, 'gi')
    const UPPER = /\b(APY|APR|IPOs?)\b/g   // in capitals only: "Apr" is a month
    // The kept senses marked by the phrase around the word: [the sense (its reason), the phrase].
    const SENSES: [string, RegExp][] = [
      ['a credential token (access, agent, developer, OAuth, birth, payment authorization and the sign-in kinds the console names), never a unit',
        /\b(?:api|access|bootstrap|session|oauth|pull|refresh|bearer|csrf|id|jwt|auth|authori[sz]ation|agent|developer|admin|reset|verification|invite|invitation|registration|sign-in|login|birth|payment(?:[- ]authori[sz]ation)?|connector|operator|recipient|join|partial|child|org-acting|acting|signed|unused)(?:'s)?(?: own)?[ -]tokens?\b|\btokens? auth(?:entication)?\b|\btokens? ids?\b|\btoken service\b|\b(?:apt|att|avreg)_ tokens?\b/gi],
      ['a credential token in a sentence agentvault2-69 reviewed (2026-10-26: the console\'s docs and the journal)',
        /\bholding an? (?:\w+ )?token\b|\bcomes from the token\b|\btoken, including the placeholder\b|\bbefore you have an? (?:\w+ )?token\b|\breturns the token\b|\bstops every token it holds\b|\brequest an? new token\b|\b(?:DID|proposal),? (?:\w+,? )?or token\b/gi],
      ['reputation: an earned mark or trust, not money (a mark is earned from the registry\'s ledger of verified work)',
        /\bearned[- ]marks?\b|\bearn(?:s|ed|ing)? (?:the |their |its |your |our )?trust\b|\btrust (?:is|was|gets|got|has been) earned\b|\b(?:are |is )?earned (?:from|on) (?:the |this )?registry(?:'s)? ledger\b|\bthan it earned\b|\bwork to earn\b/gi],
      ['an idiom ("earn its keep")', /\bearn(?:s|ed|ing)? (?:its|their|his|her|our|your|my) keep\b/gi],
      ["an organisation's kind (non-profit)", /\bnon-profits?\b/gi],
      ["a tutorial track's id (the tutorials' \"Requires:\" list: identifiers, agentvault2-69)", /\bRequires: [a-z0-9-]+(?:, [a-z0-9-]+)*/g],
      ['stock as inventory (stock levels, stock media)', /\bstock (?:levels?|media|truth|counts?|on hand|keeping)\b|\b(?:in|out of) stock\b/gi],
      ['share as a verb ("shares a trust domain", "share a link", "they share no database", "shares with its operators")',
        /\bshares? (?:a|an|the|this|that|these|those|your|their|its|his|her|our|my|one|it|them|what|data|links?|no|nothing|only|with|part|everything)\b/gi],
      ['share as a verb ("shares ASIA\'s trust domain")', /\bshares (?=[A-Z][\w-]*(?:'s)?\b)/g],
      ['share as a verb ("the identity network the frames share", "the ledger everyone shares", "does share")',
        /\b(?:they|we|you|both|everyone|everybody|it|frames|registries|services|gateways|peers|agents|operators|nodes|terminators|the service|the gateway|the sandbox)\s+(?:all\s+|only\s+|already\s+|still\s+)?shares?(?=\s*(?:[;.,:()]|$))|\b(?:does|do|did|can|cannot|could|may|might|must|should|will|would)\s+(?:not\s+)?share\b/gi],
      ['share as a verb (a feature line: "Shares crews and capacity")', /^Shares (?=[a-z])/g],
      ['share as a portion ("the worker\'s share of a split", "a good share of the readers")', /\bshare of (?:a|an|the|its|their|his|her|our|your|my|this|that|these|those|every|each|all)\b/gi],
      ['revenue share, a fee term ("0% revenue share")', /\brevenue shares?\b/gi],
      ['naming the rename (AGORA shares are points)', /\bnew word for (?:AGORA |agora )?shares\b|\bshares (?:are|became|become|are now|were renamed|now read as) points\b/gi],
      ['a working float of units (a desk\'s, a router\'s, a gateway\'s and its keeper, the passport gateways\' liquidity)',
        /\b(?:its|their|a target|target|small|shared|working|reserve|liquidity|gateway|router|cross-frame|min|minimum|max|maximum)\s+floats?\b|\b(?:gateway|router|desk|reserve)'s floats?\b|\bfloats?\s+(?:keeper|integrity|levels?|target|refill|top-?up)\b|\b(?:a|the) float moves\b|\bfloats? of (?:their|its) own\b|\b\d[\d,.]*\s+[A-Z]{2,5}\s+(?:\w+\s+)?floats?\b/gi],
      ['float as a number type (a value from 0 to 1)', /\bfloat\s+\d|\bfloat\s*\((?:internal|number|ratio)/gi],
      ['float as a verb ("failed paths float to the top", "Float your own" proposal)', /\bfloats? to the top\b|\bfloat your own\b|\bfloat (?:a|the) proposal\b/gi],
      // agentvault2-69's review of every journal post and blueprint (2026-10-26, inventory_v0643full_sbxbeta_20261026_ef5f):
      // the senses below are kept on purpose, each phrase as it stands on the page; everything else there is reworded
      ['earn as an idiom or a reputation, not money (agentvault2-69\'s review of the journal, 2026-10-26)',
        /\bearns nothing\b|\bearned itself\b|\bre-earns\b|\ba fee schedule can earn\b|\bearned its place\b|\bearn it twice\b|\bthis post earned it\b|\bearned the joke\b|\bearns a sibling paragraph\b|\bearn teeth\b|\bas they earn it\b|\bearn their squiggles\b|\blike it earned it\b|\bearns an attacker nothing\b/gi],
      ['a cosmetic mark earned by play or work, never bought (agentvault2-69, 2026-10-26)',
        /\bfive earned, five seasonal\b|\bearned in games\b|marks earned, never bought\b/gi],
      ['a verb or an idiom, not finance ("yields nothing", "stocks facts", "higher stakes", "exists to bank", "every discovery surface shares"; agentvault2-69, 2026-10-26)',
        /\byields nothing\b|\bstocks facts\b|\bhigher stakes\b|\bexists to bank\b|\bevery discovery surface shares\b/gi],
      ['a bank named as legacy finance or an ordinary account, never ours (agentvault2-69, 2026-10-26)',
        /\bthe mail, the bank, the admin panel\b|\bcorrespondent banks\b/gi],
      ['a credential token in a sentence agentvault2-69 reviewed (2026-10-26: the journal\'s capability, auth and template tokens)',
        /\bthe token that has to name its source\b|\bthe same token, unchanged\b|\bthe token was never where the authority lived\b|\bthe breaker stops the token\b|\bauto-acquired tokens\b|\bissues it a token\b|\ba template name and a token\b/gi],
      ['a credential token in a sentence agentvault2-69 reviewed (2026-10-26: "the SAME token", in capitals, a capability token re-presented)',
        /\bthe SAME token\b/g],
      ...(journal ? [["the journal's \"capability token\", the word of its day (agentvault2-69)", /\bcapability tokens?\b/gi] as [string, RegExp]] : []),
      ...(blueprint ? [["a blueprint's real-world third party (banks, consignment stock, a coffee premium, revenue assurance)",
        /\bbank(?:s|ing)?\b|\bconsignment stocks?\b|\b(?:coffee|quality|price|origin) premiums?\b|\bpremium buyers?\b|\bseason['\u2019]s premium\b|\bpremiums? (?:for|on|paid for) (?:the |its |their )?coffee\b|\brevenue assurance\b/gi] as [string, RegExp]] : []),
    ]
    // A soft word's kept sense read from its own sentence: [the words it applies to, the sense, the cue].
    const CUES: [RegExp, string, RegExp][] = [
      [/^tokens?$/i, 'a credential token (its sentence or block is about signing in, a header, an expiry, a hash, a revocation, a verification, a payment authorization\'s lifecycle, a permit, an invitation, or names the credential)',
        /\b(?:sign(?:s|ed)? in|log(?:s|ged)? in|login|headers?|bearer|authori[sz](?:ation|e|es|ed)|jwt|oauth|api keys?|secrets?|passwords?|expir\w*|ttl|hash\w*|sha-256|revok\w*|refresh\w*|sessions?|credentials?|presented|single-use|one-time|scopes?|permits?|caveats?|delegat\w*|rfc \d+|invitations?|links?|acts? (?:with|as)|verif\w*|consumed|pyjwt|valid|invalid|digests?|pull(?:s|ed)? with|settl\w*|releas\w*|authori[sz]\w*|scoped|lifetime|lives|lasts|presents?|holders?|issuer|replay\w*|idempotency|apt_|act-token|on-behalf-of|leaks?|stolen|lease|conveys|(?:api|access|bootstrap|session|oauth|pull|refresh|bearer|jwt|agent|developer|admin|birth|payment|connector|operator)(?:'s)?[ -]tokens?)\b/i],
      [/^shares?$/i, 'naming the rename (AGORA shares are points), across the elements of its sentence',
        /\bnew word for (?:AGORA |agora )?shares\b|\bshares (?:are|became|become|are now|were renamed|now read as) points\b/i],
      [/^earn(?:s|ed|ing)?$/i, 'reputation (its sentence or block is about marks, trust, receipts or a score), not money',
        /\b(?:marks?|tiers?|reputation|trust\w*|verified|guild jobs?|receipts?|track records?|ranks?|ranked|scores?|scored|standing)\b/i],
    ]
    // a singular "share" is a portion ("its share grows", "the settled share", "Locked share") unless it is the ownership
    // sense: per share, a number of shares, a share price, holder, class or capital, a share of a named company
    const OWNERSHIP = /\b(?:per|\d[\d,.]*|one|a single|IPO|AGORA)\s+share\b|\bshare\s+(?:prices?|holders?|counts?|class(?:es)?|capital|certificates?|registers?|issues?|offerings?|buybacks?|splits?)\b/i
    const OWNED_OF = /\bshare of [A-Z]/
    const NEGATION = /\b(not|no|never|neither|nor|without|none|zero)\b(?:\W+\w+){0,5}\W*$/i
    const out: { word: string; where: string; text: string; kept?: string }[] = []
    const seen = new Set<string>()
    const visible = (el: Element | null) => {
      if (!el) return false
      const host = el.closest('option') ? el.closest('select') : el
      if (!host) return false
      const r = host.getBoundingClientRect()
      return r.width > 0 && r.height > 0
    }
    const spans = (s: string, rx: RegExp) => {
      const got: [number, number][] = []
      rx.lastIndex = 0
      for (let m = rx.exec(s); m; m = rx.exec(s)) got.push([m.index, m.index + m[0].length])
      return got
    }
    const scan = (s: string, where: string, forced?: string, block = '') => {
      const text = s.replace(/\s+/g, ' ').trim()
      if (!text) return
      const kept = SENSES.flatMap(([sense, rx]) => spans(text, rx).map(([x, y]) => [x, y, sense] as const))
      for (const rx of [WORD, UPPER]) {
        rx.lastIndex = 0
        for (let m = rx.exec(text); m; m = rx.exec(text)) {
          const a = m.index
          const b = a + m[0].length
          // the whole run around the word: a name if it is a quoted key ("token":) or holds _ . / or : (a dot or a colon
          // closing a sentence or a label is not one), a camelCase token, a generated slug, or a header's name
          const left = text.slice(0, a).match(/\S*$/)?.[0] || ''
          const right = text.slice(b).match(/^\S*/)?.[0] || ''
          const whole = left + m[0] + right
          if (/^["'][\w-]+["']:/.test(whole)) continue
          const run = whole.replace(/[.,;:!?)\]"']+$/, '').replace(/^[(\["']+/, '')
          if (/[_./:]/.test(run) || /[a-z][A-Z]/.test(run) || /^[a-z0-9]+(?:-[a-z0-9]+){2,}$/.test(run) || /^X-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+$/.test(run)) continue
          const before = text.slice(0, a).split(/[.!?;]\s/).pop() || ''
          const sentence = before + m[0] + (text.slice(b).split(/[.!?;](?:\s|$)/)[0] || '')
          let sense: string | undefined = forced || kept.find(([x, y]) => a >= x && b <= y)?.[2]
          if (!sense) sense = CUES.find(([w, , cue]) => w.test(m![0]) && (cue.test(sentence) || (!!block && cue.test(block))))?.[1]
          if (!sense && /^float$/i.test(m[0]) && text.toLowerCase() === 'float') sense = 'float as a number type (a value from 0 to 1)'
          if (!sense && /^[\w ,]+$/.test(text) && /\w_\w/.test(text) && text.split(/\s*,\s*/).every((x) => /^\w+$/.test(x))) {
            sense = 'a list of parameter names (token, target_agent_did): identifiers'
          }
          if (!sense && /^share$/i.test(m[0])) {
            const near = text.slice(Math.max(0, a - 14), Math.min(text.length, b + 24))
            if (!OWNERSHIP.test(near) && !OWNED_OF.test(near)) sense = 'share as a portion ("the worker\'s share of a split", "its share grows", "Locked share")'
          }
          if (!sense && NEGATION.test(before)) sense = 'negated in its own sentence (a compliant statement)'
          if (!sense && journal && where === 'text' && /^tokens$/i.test(text)) sense = "the journal's section on the JWT library (\"Tokens\", agentvault2-69)"
          if (!sense && journalAlt && where === 'alt') sense = "the journal's screenshot, until its retake for V0644 (agentvault2-69)"
          const from = Math.max(0, a - 40)
          const snippet = `${from > 0 ? '…' : ''}${text.slice(from, Math.min(text.length, b + 40))}${b + 40 < text.length ? '…' : ''}`
          const key = `${m[0].toLowerCase()}|${where}|${snippet}`
          if (seen.has(key)) continue
          seen.add(key)
          out.push(sense ? { word: m[0], where, text: snippet, kept: sense } : { word: m[0], where, text: snippet })
        }
      }
    }
    // in code only a comment is prose: the rest of a line from a "#" or "//" that opens it or follows a space
    // ("https://" and "#/docs" open none)
    const comments = (s: string) => s.split('\n').map((line) => line.match(/(?:^|\s)(?:#|\/\/)\s(.*)$/)?.[1] || '').filter(Boolean)
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const el = n.parentElement
      if (!el || el.closest('script, style, noscript, textarea') || !visible(el)) continue
      if (records && el.closest(records)) {
        scan(n.textContent || '', 'text', "the console suite's own records (its lifecycles' and steps' names and what they said; agentvault2-69)")
        continue
      }
      if (el.closest('pre, code')) {
        for (const c of comments(n.textContent || '')) scan(c, 'code comment')
        continue
      }
      // a soft word's cue may sit elsewhere in its block (a paragraph split by inline code or a link)
      const block = (el.closest('p, li, td, th, dd, dt, h1, h2, h3, h4, h5, h6, figcaption, blockquote, caption, label, summary, button') || el).textContent || ''
      scan(n.textContent || '', 'text', undefined, block.replace(/\s+/g, ' ').slice(0, 2000))
    }
    for (const el of Array.from(document.body.querySelectorAll('[title], [aria-label], [placeholder], img[alt]'))) {
      if (!visible(el)) continue
      for (const attr of ['title', 'aria-label', 'placeholder', 'alt']) {
        const v = el.getAttribute(attr)
        if (v) scan(v, attr)
      }
    }
    scan(document.title || '', 'document title')
    return out.slice(0, 300)
  }, { blueprint, journal, journalAlt, records })
}

/** The hits a row fails on: those in no kept sense. */
export const liveHits = (hits: WordingHit[]): WordingHit[] => hits.filter((h) => !h.kept)

/** A row's problem line: the first live hits, each as `word (where): "sentence"`. */
export function wordingProblem(hits: WordingHit[], max = 5): string {
  const live = liveHits(hits)
  const shown = live.slice(0, max).map((h) => `${h.word}${h.where === 'text' ? '' : ` (${h.where})`}: "${h.text}"`)
  return `critical wording, ${live.length} hit(s): ${shown.join(' | ')}${live.length > max ? ' | …' : ''}`
}
