import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { askedByMember } from './approvals'

/**
 * V0674 74-RA: a member's own treasury draw above the organization's threshold asks an approval as the member (the record's requester names
 * a developer_id, no agent DID). The approvals panels name the member as a member, never a blank DID tail; an agent's ask reads as before.
 */
describe('askedByMember', () => {
  it("is true for a member's ask and false for an agent's", () => {
    expect(askedByMember({ requester: { developer_id: 3, name: 'd3' } })).toBe(true)
    expect(askedByMember({ requester: { agent_did: 'did:theprotocol:a:1', name: 'payer' } })).toBe(false)
    expect(askedByMember({ requester: null })).toBe(false)
    expect(askedByMember(undefined)).toBe(false)
  })
})

const read = (p: string) => readFileSync(path.resolve(__dirname, p), 'utf-8')
const tpl = (src: string) => src.slice(src.indexOf('<template>'), src.lastIndexOf('</template>'))

describe("the approvals panels name a member's ask", () => {
  // (the chat's panel names the asker in three places: the request's compact card, its list row, and a waiting plan: 91-IN)
  it.each([['../../views/pocket/PocketChatApprovals.vue', 'pca', 1], ['../../views/pocket/OurChatApprovals.vue', 'oca', 3]])(
    '%s', (file, cls, n) => {
      const src = read(file as string)
      const t = tpl(src)
      const member = new RegExp(`<span v-if="askedByMember\\(a\\)" class="${cls}-member"[^>]*>\\{\\{ t\\('ourstate\\.approvals\\.member', 'member'\\) \\}\\}</span><code v-else>\\{\\{ didTail\\(a\\.requester\\?\\.agent_did\\) \\}\\}</code>`, 'g')
      expect((t.match(member) || []).length).toBe(n)
      expect(t).not.toMatch(/\|\| '' \}\} <code>\{\{ didTail\(a\.requester\?\.agent_did\) \}\}<\/code>/)   // RED before: every ask read as an agent's
      expect(src).toMatch(/import \{ askedByMember, didTail/)
    })
})
