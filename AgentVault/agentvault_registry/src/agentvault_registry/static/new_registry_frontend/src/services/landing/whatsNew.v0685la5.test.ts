// V0685 (gwo_d3b0ba2b8ff1aa4af4d6c47d, 85-LA5, design C36): the landing page's "What's new" keeps whole sentences.
// A member line of the release notes comes in two shapes: "**Lead-in.** A sentence." (the lead-in is a heading, the
// body is its own sentence) and "**The first words** of a sentence, and the rest." (the bold words ARE the start of the
// sentence). The parser used to treat both alike and printed the second shape's tail on its own line: "now records the
// acts of every door", ", and a poster can take an order back". It also cut a sentence at "e.g.".
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { parseWhatsNew } from './whatsNew'

const NOTES = fs.readFileSync(path.resolve(__dirname, '../../assets/docs/oracle/38_release_notes.md'), 'utf8')

/** What a reader sees for one item: a run reads title then line as one sentence; a label's line is its own sentence. */
function shown(i: { title: string; line: string; run: boolean }): string {
  return i.run ? `${i.title}${i.line}` : i.line
}

const MD = `# Release Notes

## V0800

**For members**

- **Mentions you cannot miss.** The thread marks the line that names you. A second sentence.
- **Rooms keep the sender** in each line, for every member. Another sentence.
- **The Guild checks the spend**, and a poster can take an order back. More.
- **A regulator can certify two more acts:** currency exchange and transfers between registries. More.
- **Name a card.** Use a short name, e.g. a place or a trade, for the card. Next.
- **A page for each order** shows the vote as a weight of 1.19 where the list read 119. Then more.
- **The lead-in alone is a whole sentence.**
- **Rooms are a switch.** \`ROOMS_MODE\` turns the room routes on. More.
- **Two changes:** The first is a new door. The second is older.
- **Migration kits.** \`tp-proxy migrate new\` writes a kit from a starter. More.

**For operators**

- **Chat Delivery.** Operator only.
`

describe('What\'s new keeps whole sentences', () => {
  it('a lead-in that starts the sentence is one run with the rest of it', () => {
    const out = parseWhatsNew(MD, 99)
    const by = Object.fromEntries(out.items.map((i) => [i.title, i]))
    expect(by['Rooms keep the sender']).toEqual({ title: 'Rooms keep the sender', line: ' in each line, for every member.', run: true })
    expect(shown(by['Rooms keep the sender']!)).toBe('Rooms keep the sender in each line, for every member.')
  })

  it('a comma after the lead-in joins without a space, a colon keeps its colon', () => {
    const out = parseWhatsNew(MD, 99)
    const by = Object.fromEntries(out.items.map((i) => [i.title, i]))
    expect(shown(by['The Guild checks the spend']!)).toBe('The Guild checks the spend, and a poster can take an order back.')
    expect(by['The Guild checks the spend']!.line.startsWith(',')).toBe(true)
    expect(shown(by['A regulator can certify two more acts:']!)).toBe('A regulator can certify two more acts: currency exchange and transfers between registries.')
  })

  it('a lead-in that is a heading stays a heading, its body one whole sentence on its own line', () => {
    const out = parseWhatsNew(MD, 99)
    const first = out.items[0]!
    expect(first).toEqual({ title: 'Mentions you cannot miss', line: 'The thread marks the line that names you.', run: false })
    const rooms = out.items.find((i) => i.title === 'Rooms are a switch')!
    expect(rooms).toEqual({ title: 'Rooms are a switch', line: 'ROOMS_MODE turns the room routes on.', run: false })
    // a colon after the lead-in, then a sentence that starts with a capital: still a heading, the colon is not part of the title
    expect(out.items.find((i) => i.title === 'Two changes')).toEqual({ title: 'Two changes', line: 'The first is a new door.', run: false })
    // a heading whose sentence opens with a code name (lowercase by nature) is still a heading over its own sentence, never a run
    expect(out.items.find((i) => i.title === 'Migration kits')).toEqual({ title: 'Migration kits', line: 'tp-proxy migrate new writes a kit from a starter.', run: false })
  })

  it('a sentence is not cut at an abbreviation or inside a number', () => {
    const out = parseWhatsNew(MD, 99)
    const by = Object.fromEntries(out.items.map((i) => [i.title, i]))
    expect(by['Name a card']!.line).toBe('Use a short name, e.g. a place or a trade, for the card.')
    expect(shown(by['A page for each order']!)).toBe('A page for each order shows the vote as a weight of 1.19 where the list read 119.')
  })

  it('a lead-in with nothing after it says nothing, as before', () => {
    expect(parseWhatsNew(MD, 99).items.some((i) => i.title.startsWith('The lead-in alone'))).toBe(false)
  })

  it('a named release can be read, not only the newest', () => {
    const two = `## V0900\n\n**For members**\n\n- **New.** The newest line.\n\n## V0899\n\n**For members**\n\n- **Old.** The older line.\n`
    expect(parseWhatsNew(two, 4).items.map((i) => i.title)).toEqual(['New'])
    expect(parseWhatsNew(two, 4, 'V0899').items.map((i) => i.title)).toEqual(['Old'])
    expect(parseWhatsNew(two, 4, 'V0123')).toEqual({ version: '', items: [] })
  })
})

describe('V0669\'s lines on the real release notes', () => {
  const v0669 = parseWhatsNew(NOTES, 99, 'V0669')

  it('each of its member lines is one whole sentence, none starting or ending mid-sentence', () => {
    expect(v0669.version).toBe('V0669')
    expect(v0669.items.length).toBeGreaterThanOrEqual(5)
    for (const i of v0669.items) {
      const s = shown(i)
      expect(s, s).toMatch(/^[A-Z0-9"“(‘']/)
      expect(s, s).toMatch(/[.!?][)"”’']*$/)
      expect(s, s).not.toMatch(/\]\(|`|\*\*/)
    }
  })

  it('the lines that used to be fragments read whole', () => {
    const s = v0669.items.map(shown)
    expect(s).toContain('The organization\'s audit trail now records the acts of every door into the organization, the agent door included, and a procurement limit can be scoped to one agent and to one day.')
    expect(s).toContain('The Guild checks the spend when an order is posted, and a poster can take an order back after its work deadline has passed with nothing awarded.')
    expect(s).toContain('Code changes can name the public repository in the console\'s proposal form.')
    expect(s).toContain('The architecture chapter gained its maps: the capabilities, what breaks, the roles, and a walkthrough by plane.')
    // a run's own line is the tail of its sentence by design: what a reader sees is title then line, and that opens with a capital
    for (const i of v0669.items.filter((x) => x.run)) expect(i.title).toMatch(/^[A-Z]/)
    expect(v0669.items.filter((x) => x.run).length, 'V0669 has lines that start their sentence in bold').toBeGreaterThanOrEqual(3)
  })

  it('the strip\'s four lines (the newest release) are whole too', () => {
    const top = parseWhatsNew(NOTES, 4)
    expect(top.items.length).toBeGreaterThanOrEqual(3)
    for (const i of top.items) expect(shown(i)).toMatch(/^[A-Z0-9"“(‘'].*[.!?][)"”’']*$/)
  })
})

describe('every release in the notes', () => {
  it('no member line starts mid-sentence or ends without a stop (a line that opens with a code name may start lowercase)', () => {
    const versions = [...NOTES.matchAll(/^## (V\d{4,6})\s*$/gm)].map((m) => m[1]!)
    expect(versions.length).toBeGreaterThan(20)
    // the bodies that open with a code span: their first word is a name, lowercase by nature
    const codeLed = new Set<string>()
    for (const m of NOTES.matchAll(/^- \*\*(.+?)\*\*\s*`/gm)) codeLed.add(m[1]!.replace(/[.:]\s*$/, '').trim())
    let items = 0
    const bad: string[] = []
    for (const v of versions) {
      const read = parseWhatsNew(NOTES, 999, v)
      expect(read.version, 'the sweep reads each release, not the newest one over and over').toBe(v)
      for (const i of read.items) {
        items += 1
        const s = shown(i)
        const startsOk = /^[A-Z0-9"“(‘']/.test(s) || (!i.run && codeLed.has(i.title))
        if (!startsOk || !/[.!?][)"”’']*$/.test(s)) bad.push(`${v}: ${s.slice(0, 90)}`)
      }
    }
    expect(items).toBeGreaterThan(80)
    expect(bad).toEqual([])
  })
})
