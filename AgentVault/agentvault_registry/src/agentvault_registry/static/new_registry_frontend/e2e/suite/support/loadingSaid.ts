/**
 * The words with which a page says it is still loading, as the recovery sweep reads them before it compares a page with
 * itself (sweeps/recovery.spec.ts, untilLoaded). Pure; unit-tested in src/e2eSuite/recoveryLoadingSaid.test.ts.
 *
 * A page still saying it is loading has not answered yet. settle() ends on half a second of quiet network, and a page
 * whose reads run one after another can pause that long between them: /ourchat read "Loading…" after settle() on its
 * fresh load AND after recovery, and "No threads yet" 6 s later (2026-10-09, V0588), so the sweep named the true empty
 * state "kept" whenever the two reads fell differently.
 * 2026-10-10: and a live feed that is still connecting (the MCP tester's "Waiting for the store to answer." and its
 * "CONNECTING…" pill: its stream answers about 2 s after the person is back, measured; the sweep read it before that).
 * 90-MV: and a lone "…" (the pipelines page's three tables say only that while they load), which none of the sentences
 * matched, so that page was compared half loaded.
 */
export const LOADING_SAID = String.raw`^(loading|reading)\b[^.!?]{0,40}(…|\.\.\.)?$|^waiting for the [^.!?]{0,40}\.?$|^connecting(…|\.\.\.)$|^(…|\.\.\.)$`

/** Whether one visible text (spaces already collapsed and trimmed) says the page is still loading. */
export function saysLoading(text: string): boolean {
  return new RegExp(LOADING_SAID, 'i').test(text)
}
