/**
 * 91-IN: the one answer and the one number of everything that waits for the person (DESIGN_91IN section 3). Every place
 * that shows the list or its number reads this store, so they agree. It reads when a place starts it, when the window
 * becomes visible again, two seconds after a notice arrived, shortly after an act of the person, and at most once a
 * minute while visible. An answer overtaken by a later one is dropped.
 */
import { defineStore } from 'pinia'
import { computed, ref, watch, type WatchStopHandle } from 'vue'
import { waitingApi, type WaitingAnswer } from '@/services/api/waiting'
import { foreignQuestion, readForeign, type ForeignLine } from '@/services/waiting/foreign'
import { waitingActs, waitingNumber } from '@/services/waiting/number'
import { readAccessToken } from '@/services/accessToken'
import { useAuthStore } from './auth'
import { useNotificationStore } from './notifications'

export const READ_EVERY_MS = 60_000
export const AFTER_NOTICE_MS = 2_000
export const AFTER_ACT_MS = 500
/** another registry is asked again after this long (a failed one at the next read) */
export const FOREIGN_EVERY_MS = 5 * 60_000

export const useWaitingStore = defineStore('waiting', () => {
  const auth = useAuthStore() as any
  const notices = useNotificationStore() as any

  const answer = ref<WaitingAnswer | null>(null)
  /** when `answer` was read */
  const readAt = ref<number | null>(null)
  const loading = ref(false)
  /** the last read got no answer: what is shown (if anything) is older */
  const failed = ref(false)
  /** true once a read has ended, however it ended: before that nothing is claimed */
  const readOnce = ref(false)
  const foreign = ref<ForeignLine[]>([])
  const foreignFailed = ref<string[]>([])
  const foreignDone = ref(false)

  const actingDid = computed<string | null>(() => auth.activeAgent?.did || null)
  const foreignTotal = computed(() => foreign.value.reduce((a, f) => a + f.count, 0))
  /** what waits for a decision, here and elsewhere; null while it is not known (never a 0 nobody earned) */
  const number = computed<number | null>(() => {
    const n = answer.value?.number
    return n === null || n === undefined ? null : n + foreignTotal.value
  })
  watch(number, n => { waitingNumber.value = n }, { immediate: true, flush: 'sync' })
  /** everything was read and nothing is in it */
  const clear = computed(() => !!answer.value && !failed.value && !answer.value.not_read.length && !answer.value.items.length
    && !foreignTotal.value)
  const ready = computed(() => readOnce.value && !loading.value && foreignDone.value)

  let seq = 0
  let foreignKey: string | null = null
  let foreignAt = 0
  let foreignBusy = false

  function forget(): void {
    seq++
    answer.value = null; readAt.value = null; failed.value = false; readOnce.value = false; loading.value = false
    foreign.value = []; foreignFailed.value = []; foreignDone.value = false; foreignKey = null
  }

  async function load(): Promise<void> {
    if (!(auth.token || readAccessToken())) { forget(); return }
    const mine = ++seq
    loading.value = true
    try {
      const got = await waitingApi.list()
      if (mine !== seq) return
      // an answer is a list; anything else (a page where JSON was asked) is no answer
      if (!got || !Array.isArray(got.items)) throw new Error('no list')
      answer.value = got
      readAt.value = Date.now()
      failed.value = false
    } catch {
      if (mine !== seq) return
      failed.value = true
    }
    loading.value = false
    readOnce.value = true
    void loadForeign()
  }

  /** The other registries, after this one's list is there: asked again when the question changed, when one did not answer,
   *  and when what they said is old. */
  async function loadForeign(): Promise<void> {
    if (foreignBusy) return
    // every read there is one of an agent's, so without an acting agent there is nothing to ask
    if (!actingDid.value) { foreign.value = []; foreignFailed.value = []; foreignDone.value = true; foreignKey = null; return }
    const { key, groups } = foreignQuestion(actingDid.value)
    if (key === foreignKey && !foreignFailed.value.length && Date.now() - foreignAt < FOREIGN_EVERY_MS) return
    foreignKey = key
    foreignBusy = true
    foreignDone.value = false
    try {
      const got = await readForeign(groups)
      foreign.value = got.rows
      foreignFailed.value = got.failed
      foreignAt = Date.now()
    } finally {
      foreignBusy = false
      foreignDone.value = true
    }
  }

  let users = 0
  let every: ReturnType<typeof setInterval> | null = null
  let soonTimer: ReturnType<typeof setTimeout> | null = null
  const stops: WatchStopHandle[] = []

  function soon(ms: number): void {
    if (soonTimer) clearTimeout(soonTimer)
    soonTimer = setTimeout(() => { soonTimer = null; void load() }, ms)
  }
  function onVisible(): void { if (document.visibilityState === 'visible') void load() }

  /** A place that shows the list or its number starts the reading, and stops it when it goes. `deferMs`: not before paint. */
  function start(deferMs = 0): void {
    if (++users > 1) { if (!deferMs) void load(); return }
    if (deferMs) soon(deferMs)
    else void load()
    every = setInterval(onVisible, READ_EVERY_MS)
    document.addEventListener('visibilitychange', onVisible)
    stops.push(watch(() => Number(notices.unreadCount || 0), (n, before) => { if (n > before) soon(AFTER_NOTICE_MS) }))
    stops.push(watch(waitingActs, () => soon(AFTER_ACT_MS)))
    stops.push(watch(actingDid, () => { void loadForeign() }))
    stops.push(watch(() => auth.user?.id ?? null, (id, before) => { if (id !== before && before !== null) { forget(); void load() } }))
  }

  function stop(): void {
    if (!users || --users > 0) return
    if (every) clearInterval(every)
    if (soonTimer) clearTimeout(soonTimer)
    every = null; soonTimer = null
    document.removeEventListener('visibilitychange', onVisible)
    stops.splice(0).forEach(s => s())
  }

  return { answer, readAt, loading, failed, readOnce, foreign, foreignFailed, foreignDone, foreignTotal, number, clear, ready,
           load, start, stop, forget }
})
