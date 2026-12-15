/**
 * The first name a view shows as it was written (V0685 cut 7, test-only).
 *
 * The IRONHAND monitor labels an identity by its name, except one whose name is its DID (it starts with `did:`): that
 * one is shown by the DID's host part, cut to twelve characters, and its DID is cut again beside it. A row's `pick` that
 * takes the first name the read answered therefore names text the page does not carry whenever the first identity is
 * named by its DID (sandbox-b, 2026-12-14: its first enrolled identity was). The rows after it carry ordinary names the
 * page shows whole, so the pick skips the DID-named ones; none left is NOT MEASURED, never a pass and never a red.
 */
export function nameShownAsWritten(...lists: unknown[][]): string | undefined {
  for (const rows of lists) {
    for (const r of rows) {
      const name = typeof (r as { name?: unknown } | null)?.name === 'string' ? ((r as { name: string }).name).trim() : ''
      if (name && !name.startsWith('did:')) return name
    }
  }
  return undefined
}
