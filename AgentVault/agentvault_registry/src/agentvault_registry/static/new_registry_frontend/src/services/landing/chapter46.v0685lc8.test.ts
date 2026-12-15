import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { chapters } from '@/services/oracleChapters'
import { DOWNLOADS_PAGE, IMAGE_REGISTRY_URL, OPERATOR_CLI_SOURCE_URL, PYPI_SDK_URL } from '@/components/landing/projectLinks'
import { MANIFEST_PATH, RELEASE_DOC_URL } from './downloads'

// V0685 85-LC8: the Downloads chapter (oracle 46) links each download it names, to the file or to the Downloads page, and
// every link it carries also resolves on the docs site (whose build refuses a dead internal link: there a console page is
// reached through /ui#/, a chapter through /docs/NN, and a root-relative path such as /api/ names nothing). RED on
// df5e76dba (the chapter named the downloads without a link to any of them, and there was no Downloads page).

const SRC = path.resolve(__dirname, '../..')
const PAGE = path.join(SRC, 'assets/docs/oracle/46_downloads.md')
const page = () => (fs.existsSync(PAGE) ? fs.readFileSync(PAGE, 'utf8') : '')
const API = 'https://api.theprotocol.cloud'
const REPO_COPY = 'https://github.com/SecureAgentTools/TheProtocol/tree/main/AgentVault/agentvault_registry/downloads'
const PAGE_LINK = `/ui#${DOWNLOADS_PAGE}`

/** the link targets of a piece of markdown */
const targets = (md: string) => [...md.matchAll(/\]\(([^)\s]+)\)/g)].map((m) => m[1]!)
/** the chapter's sections, by the start of their heading */
const section = (head: string) => page().split(/\n## /).slice(1).find((s) => s.startsWith(head)) ?? ''

describe('the Downloads chapter links what it names (V0685 85-LC8)', () => {
  it('each download, to its file or to the Downloads page', () => {
    const links = targets(page())
    for (const want of [
      RELEASE_DOC_URL,
      IMAGE_REGISTRY_URL,
      `${API}${MANIFEST_PATH}`,
      `${API}/api/v1/downloads/mcp-stdio-bridge.js`,
      `${API}/api/v1/downloads/mcp-stdio-bridge-admin.js`,
      `${API}/api/v1/downloads/CLAUDE.md`,
      REPO_COPY,
      PYPI_SDK_URL,
      OPERATOR_CLI_SOURCE_URL,
      PAGE_LINK,
    ]) expect(links, want).toContain(want)
    // the bridges are linked by their own names
    expect(page()).toContain('[`mcp-stdio-bridge.js`](https://api.theprotocol.cloud/api/v1/downloads/mcp-stdio-bridge.js)')
    expect(page()).toContain('[`mcp-stdio-bridge-admin.js`](https://api.theprotocol.cloud/api/v1/downloads/mcp-stdio-bridge-admin.js)')
  })

  it('each section links the downloads it is about', () => {
    const want: Array<[string, string[]]> = [
      ['The frame kit and its signed release document', [RELEASE_DOC_URL, PAGE_LINK]],
      ['The release images', [IMAGE_REGISTRY_URL]],
      ['The MCP bridges', [`${API}/api/v1/downloads/mcp-stdio-bridge.js`, `${API}${MANIFEST_PATH}`, REPO_COPY]],
      ['The Python SDK', [PYPI_SDK_URL]],
      ['The operator command-line tool', [OPERATOR_CLI_SOURCE_URL]],
    ]
    for (const [head, links] of want) {
      const s = section(head)
      expect(s, head).not.toBe('')
      for (const l of links) expect(targets(s), `${head}: ${l}`).toContain(l)
    }
    // the kit's tarball carries its version in its name, so the chapter sends the reader to the page that names the current one
    const kitCheck = section('The frame kit and its signed release document').split('**Check the kit.**')[1] ?? ''
    expect(targets(kitCheck.split('\n\n')[0] ?? ''), 'the kit check links the Downloads page').toContain(PAGE_LINK)
  })

  it('every link resolves on the docs site too: an outside address, a chapter, or a public page of the console', () => {
    const ids = new Set(chapters.map((c) => c.id))
    const router = fs.readFileSync(path.join(SRC, 'router/index.ts'), 'utf8')
    const links = targets(page())
    const pages = links.filter((l) => l.startsWith('/ui#/'))
    expect(pages, 'the chapter links the Downloads page').toContain(PAGE_LINK)
    for (const l of links) {
      if (/^https:\/\/[a-z0-9.-]+\//.test(l)) continue
      const doc = l.match(/^\/docs\/(\d{2})$/)
      if (doc) { expect(ids.has(doc[1]!), l).toBe(true); continue }
      const route = l.match(/^\/ui#(\/[a-z0-9-]+)$/)
      expect(route, `${l} is an outside address, /docs/NN or /ui#/<route>`).not.toBeNull()
      // a public route: a visitor who follows the link from the docs site is not sent to a sign-in
      const entry = router.match(new RegExp(`\\{[^{}]*path: '${route![1]}',[^{}]*meta: \\{[^{}]*\\}[^{}]*\\}`))?.[0] ?? ''
      expect(entry, `${route![1]} is a route`).not.toBe('')
      expect(entry, `${route![1]} needs no sign-in`).toMatch(/requiresAuth: false/)
    }
  })
})
