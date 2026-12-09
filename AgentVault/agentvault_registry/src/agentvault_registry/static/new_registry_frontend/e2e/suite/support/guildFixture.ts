/**
 * V0681 80-FT: the tag the console suite puts on the Guild orders it posts. V0681 80-F2 (routers/guild.FIXTURE_TAG_PREFIX): the board
 * leaves out an order carrying `fixture:<suite>` in required_skills. The board is the console's list, the federation board other
 * registries read, and the MCP list. The order still opens by its id: the desk fetches a chosen order it does not list, and My orders
 * lists it for its owner.
 *
 * THE ONE EXCEPTION: 21-guild posts through the console's own form and tests the board itself (it finds, chooses, awards and cancels
 * the order there), and the form has no skills field. Its orders stay untagged, on the board only while the run walks them to settled
 * or cancelled, and its afterEach cancels an order a failed run leaves open. tests/test_suite_orders_fixture_tag_v0681.py holds every
 * other order post in the suite to FIXTURE_TAGS.
 */
export const FIXTURE_TAGS = ['fixture:console-suite']

/** The release whose board first leaves a tagged order out (V0681 80-F2). Before it the tag is inert: the order shows like any other. */
export const FIXTURE_MARKER_IN = 681

/** Whether the registry under test leaves a tagged order off its board; an unread release (0) counts as older, as support/wording.ts does. */
export const boardLeavesFixturesOut = (release: number): boolean => release >= FIXTURE_MARKER_IN

/** A failed run's open order, cancelled by its poster. Found by its id, else by its title among the account's own orders (never the
 * board's list, which a tagged order is not on). Says what it did; never throws, so a cleanup cannot fail the run it tidies. */
export async function cancelIfOpen(api: any, o: { oid: string; title: string; devToken: string; agentToken: string }): Promise<string> {
  try {
    let oid = o.oid
    if (!oid) {
      const owned = await api.json('GET', '/api/v1/guild/owned?limit=200', { token: o.devToken })
      oid = String((owned.body?.orders || []).find((x: any) => x.title === o.title)?.id || '')
    }
    if (!oid) return 'no order of this run was found: nothing to cancel'
    const r = await api.json('GET', `/api/v1/guild/orders/${encodeURIComponent(oid)}`, { token: o.devToken })
    const status = String(r.body?.order?.status || '')
    if (status !== 'open') return `the order is ${status || 'unread'}: nothing to cancel`
    const c = await api.json('POST', `/api/v1/guild/orders/${encodeURIComponent(oid)}/cancel`, { token: o.agentToken, body: {} })
    return c.status < 300 ? `cancelled the open order ${oid.slice(0, 12)} a failed run left` : `the cancel of ${oid.slice(0, 12)} answered ${c.status}`
  } catch (e: any) {
    return `the cleanup could not run: ${String(e?.message || e).slice(0, 160)}`
  }
}
