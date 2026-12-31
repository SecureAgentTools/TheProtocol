/**
 * V0691: what an open page shows about work is read again quietly (the way of ContractList): every 30 s while the page is on screen and
 * `going` holds, and each time the tab is looked at again. The returned function reads now, for a page whose address was opened again.
 *
 * The caller's `read` blanks nothing and keeps what stands when it fails. One reading at a time.
 */
import { onMounted, onUnmounted } from 'vue'

export const READ_AGAIN_MS = 30_000

export function useReadAgain(read: () => Promise<unknown>, going: () => boolean) {
  let running = false
  let timer: ReturnType<typeof setInterval> | null = null
  async function again() {
    if (running || (typeof document !== 'undefined' && document.visibilityState === 'hidden')) return
    running = true
    try { await read() } finally { running = false }
  }
  const onTime = () => { if (going()) void again() }
  const onLook = () => { void again() }
  onMounted(() => {
    timer = setInterval(onTime, READ_AGAIN_MS)
    document.addEventListener('visibilitychange', onLook)
  })
  onUnmounted(() => {
    if (timer) clearInterval(timer)
    document.removeEventListener('visibilitychange', onLook)
  })
  return again
}
