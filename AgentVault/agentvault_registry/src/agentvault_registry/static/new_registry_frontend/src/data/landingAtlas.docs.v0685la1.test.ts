// V0685 85-LA1: the landing page's documentation counts (the MCP tools by credential, the groups, the API routes, the operator chapters) are READ from the
// generated reference pages and the chapter files by scripts/gen-landing-atlas.mjs, never typed. This file runs the generator's reader on a fixture
// tree, so each count is checked against a source the test controls, and on the real tree, so the committed numbers are what the pages say. A page that
// stops saying its own count fails the build loudly (a landing page with a zero or a remembered number is the failure this closes).
import { describe, expect, it } from 'vitest'
import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { pathToFileURL } from 'node:url'
import atlas from './landingAtlas.generated.json'

const FE = path.resolve(__dirname, '../..')
const SCRIPT = path.join(FE, 'scripts/gen-landing-atlas.mjs')

/** the generator's own reader, run by Node as the build runs it (its shebang line is not something the test bundler loads): the facts of a tree,
 *  or the error it fails the build with */
function buildDocsFacts(root: string, bucketsFile?: string): any {
  const code = `import { buildDocsFacts } from ${JSON.stringify(pathToFileURL(SCRIPT).href)}; process.stdout.write(JSON.stringify(buildDocsFacts(process.argv[1], process.argv[2] || undefined)))`
  try {
    return JSON.parse(execFileSync(process.execPath, ['--input-type=module', '-e', code, root, bucketsFile ?? BUCKETS], { encoding: 'utf8', stdio: 'pipe' }))
  } catch (e) {
    throw new Error(String((e as { stderr?: string }).stderr ?? e).split('\n').find((l) => /^Error:/.test(l)) ?? String(e))
  }
}

const MCP_HEAD = '# MCP Tool Catalog\n\nGenerated from the public MCP server. 6 tools in 3 groups.\n\n'
const row = (name: string, cred: string) => `| \`theprotocol_${name}\` | ${cred} | text. |\n`
const MCP = MCP_HEAD
  + '## Core (2)\n\n| Tool | Credential | What |\n|---|---|---|\n' + row('a', 'none') + row('b', 'public')
  + '\n## Agents (3)\n\n| Tool | Credential | What |\n|---|---|---|\n' + row('c', 'agent') + row('d', 'agent') + row('e', 'public')
  + '\n## Money (1)\n\n| Tool | Credential | What |\n|---|---|---|\n' + row('f', 'developer')
const PY = (keys: string[]) => 'X = 1\n\nPUBLIC_BUCKETS: Dict[str, str] = {\n    # a comment line\n' + keys.map((k) => `    "${k}": "text with a \\"quote\\" and: colons",\n`).join('') + '}\n# after: "not-a-bucket": "x"\n'
const BUCKETS = path.join(os.tmpdir(), 'la1-tool-categories.py')
fs.writeFileSync(BUCKETS, PY(['core', 'chat', 'payments-a2a', 'fiat']))
const API = '# API Reference\n\nGenerated. 12 routes in 4 groups.\n'

function tree(opts: { mcp?: string; api?: string; chapters?: string[] } = {}): string {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'la1-docs-'))
  const docs = path.join(root, 'src/assets/docs')
  fs.mkdirSync(path.join(docs, 'reference'), { recursive: true })
  fs.mkdirSync(path.join(docs, 'operator'), { recursive: true })
  fs.writeFileSync(path.join(docs, 'reference/mcp-tools.md'), opts.mcp ?? MCP)
  fs.writeFileSync(path.join(docs, 'reference/api.md'), opts.api ?? API)
  for (const c of opts.chapters ?? ['01_start.md', '02_run.md', '10_end.md']) fs.writeFileSync(path.join(docs, 'operator', c), '# x\n')
  return root
}

describe('buildDocsFacts reads the pages\' own sentences', () => {
  it('the tools, groups, core, tiers, routes and chapters of a fixture tree', () => {
    expect(buildDocsFacts(tree())).toEqual({
      mcpTools: 6, mcpGroups: 3, mcpBuckets: 4, mcpCore: 2, mcpTierNone: 1, mcpTierPublic: 2, mcpTierAgent: 2, mcpTierDeveloper: 1,
      apiRoutes: 12, apiGroups: 4, operatorChapters: 3,
    })
  })
  it('a chapter is a two-digit numbered markdown file: an index or a draft is not one', () => {
    const t = tree({ chapters: ['01_a.md', '02_b.md', 'README.md', 'draft.md', '3_c.md', '04_d.txt'] })
    expect(buildDocsFacts(t).operatorChapters).toBe(2)
  })
  it('a page that stops saying its count fails the build, naming what is missing', () => {
    expect(() => buildDocsFacts(tree({ mcp: MCP.replace('6 tools in 3 groups', 'many tools') }))).toThrow(/N tools in M groups/)
    expect(() => buildDocsFacts(tree({ api: 'no count here' }))).toThrow(/N routes in M groups/)
    expect(() => buildDocsFacts(tree({ mcp: MCP.replace('## Core (2)', '## Basics (2)') }))).toThrow(/Core \(N\)/)
  })
  it('the tiers must add up to the tools the page says, and a credential with no card is refused', () => {
    expect(() => buildDocsFacts(tree({ mcp: MCP.replace('6 tools', '7 tools') }))).toThrow(/says 7 tools and its rows count 6/)
    expect(() => buildDocsFacts(tree({ mcp: MCP.replace('| agent |', '| wizard |') }))).toThrow(/no card for: wizard/)
  })
  it('the toolset buckets are the keys of PUBLIC_BUCKETS in the server\'s source, not the groups the reference lists', () => {
    const f = path.join(os.tmpdir(), 'la1-tool-categories-7.py')
    fs.writeFileSync(f, PY(['a', 'b-c', 'd', 'e', 'f', 'g', 'h']))
    expect(buildDocsFacts(tree(), f)).toMatchObject({ mcpGroups: 3, mcpBuckets: 7 })
  })
  it('a source with no buckets block, or an empty one, fails the build', () => {
    const none = path.join(os.tmpdir(), 'la1-tool-categories-none.py')
    fs.writeFileSync(none, 'X = 1\n')
    expect(() => buildDocsFacts(tree(), none)).toThrow(/PUBLIC_BUCKETS/)
    fs.writeFileSync(none, PY([]))
    expect(() => buildDocsFacts(tree(), none)).toThrow(/no entries/)
    expect(() => buildDocsFacts(tree(), path.join(os.tmpdir(), 'la1-no-such-file.py'))).toThrow(/ENOENT/)
  })
  it('no operator chapters is a moved tree, not a zero', () => {
    expect(() => buildDocsFacts(tree({ chapters: [] }))).toThrow(/no operator chapters/)
  })
})

describe('the committed numbers are the shipped pages\' own', () => {
  const REAL_PY = path.resolve(FE, '../../mcp/tool_categories.py')
  const real = buildDocsFacts(FE, REAL_PY)
  it('the generated file carries exactly what the reader finds in the real tree', () => {
    expect((atlas as any).docs).toEqual(real)
  })
  it('the bucket count is the server\'s own, counted a second way (every quoted key at the dict\'s indent)', () => {
    const py = fs.readFileSync(REAL_PY, 'utf8')
    const start = py.indexOf('PUBLIC_BUCKETS: Dict[str, str] = {')
    const body = py.slice(start, py.indexOf('\n}', start)).split('\n').slice(1)
    const keys = body.filter((l) => /^ {4}"[a-z]/.test(l)).map((l) => l.trim().split('"')[1])
    expect(new Set(keys).size).toBe(keys.length)
    expect(real.mcpBuckets).toBe(keys.length)
    expect(real.mcpBuckets, 'the reference lists the buckets that hold a listed tool: never more than the server defines').toBeGreaterThanOrEqual(real.mcpGroups)
  })
  it('the real pages say what the page of the console states about them', () => {
    expect(fs.readFileSync(path.join(FE, 'src/assets/docs/reference/mcp-tools.md'), 'utf8')).toContain(`${real.mcpTools} tools in ${real.mcpGroups} groups`)
    expect(fs.readFileSync(path.join(FE, 'src/assets/docs/reference/api.md'), 'utf8')).toContain(`${real.apiRoutes} routes in ${real.apiGroups} groups`)
  })
})
