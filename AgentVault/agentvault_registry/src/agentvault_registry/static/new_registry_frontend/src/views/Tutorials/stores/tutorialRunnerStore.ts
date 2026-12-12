// ============================================================================
// TheProtocol Tutorial System — Pinia Store
// Manages all tutorial runtime state, step execution, variable capture,
// and progress persistence.
//
// AUTH CONTEXT DISTINCTION:
//   - Production JWT (authStore.token) → authenticates user to /admin/tutorial/execute
//     This is handled AUTOMATICALLY by apiClient's axios interceptor.
//   - Sandbox tokens (capturedValues) → forwarded to registry-test via the proxy
//     These are captured step-by-step: $developerToken, $bootstrapToken, $agentToken
//     They live entirely within capturedValues and never touch authStore.
// ============================================================================

import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type {
  TutorialTrack,
  TutorialStep,
  StepResult,
  SavedTrackProgress,
  CaptureRule,
  DynamicBodyField
} from '../types/tutorial.types'
import { tutorialApiService } from '../services/tutorialApiService'
import { allTracks } from '../data/trackDefinitions'
import { isSessionStep, scrubSecrets } from '../data/sandboxLogin'
import { useLogger } from '@/composables/useLogger'
import { useI18n } from '@/composables/useI18n'
import { newIdempotencyKey } from '@/services/api/idempotencyKey'

const log = useLogger('tutorialRunner')

const STORAGE_KEY = 'theprotocol_tutorial_progress'

// V0683 83-TU: a writing step sent and not answered yet, kept with its exact request (credentials are placeholders) until
// an answer arrives: running it again, after a reload too, asks about that send instead of writing again
const UNANSWERED_KEY = 'theprotocol_tutorial_unanswered'
interface UnansweredRun { key: string; method: TutorialStep['apiCall']['method']; path: string; body: any; authType: TutorialStep['apiCall']['authType']; authToken: string | null; registry: 'a' | 'b' }
const onlyReads = (method: string) => ['GET', 'HEAD'].includes(method.toUpperCase())

// Form-encoded endpoints (must match backend FORM_ENDPOINTS)
const FORM_ENDPOINTS = new Set(['/auth/login', '/auth/agent/token'])

/** f038: the achievement a finished track records, `tutorial_<track id>` (agent-lifecycle -> tutorial_agent_lifecycle).
 *  D6-737: derived from the id, so every track records one; a hand-kept map named the first twelve and the four newer
 *  tracks (AGORA Trading, Organizations, CI/CD, Regulatory Approval) recorded nothing. */
export function achievementTypeFor(trackId: string): string {
  return `tutorial_${trackId.replace(/-/g, '_')}`
}

/** V0681 80-LC: no step asks for a password. A sign-in step (`/auth/login`, data/sandboxLogin.ts) starts this person's own
 *  sandbox session on the console's server instead; every credential stays there, and the page holds placeholders. */
const registryOf = (step: TutorialStep) => (step.apiCall.targetBase ? 'b' : 'a') as 'a' | 'b'

/** V0680 80-AT: a value a track needs unique per run, as `$runTicker`: the AGORA track listed every run under one fixed
 *  symbol, so the second run on a sandbox (or the second person) answered 409 "organization already listed or symbol
 *  taken". Six characters of A-Z0-9 (the listing's symbol rule), seeded when a track loads and saved with its progress. */
const TICKER_CHARS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
export function newRunTicker(): string {
  const bytes = new Uint8Array(5)
  if (globalThis.crypto?.getRandomValues) globalThis.crypto.getRandomValues(bytes)
  else for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256)
  return 'T' + Array.from(bytes, (b) => TICKER_CHARS[b % TICKER_CHARS.length]).join('')
}

export const useTutorialRunnerStore = defineStore('tutorialRunner', () => {
  // --- State ---
  const activeTrack = ref<TutorialTrack | null>(null)
  const currentStepIndex = ref(0)
  const completedStepIds = ref<Set<string>>(new Set())
  const capturedValues = ref<Record<string, any>>({})
  const stepResults = ref<Record<string, StepResult>>({})
  const isExecuting = ref(false)
  const sandboxFacts = ref<Record<string, { name?: string | null; public_url?: string | null }>>({})   // V0681 80-LC: labels only
  const nowTick = ref(Date.now())   // V0681 80-LC: a step that waits (waitSeconds) counts down against this
  let ticker: ReturnType<typeof setInterval> | null = null
  const sandboxHealthy = ref<boolean | null>(null)

  // --- Computed ---
  const currentStep = computed((): TutorialStep | null =>
    activeTrack.value?.steps[currentStepIndex.value] ?? null
  )

  const totalSteps = computed(() =>
    activeTrack.value?.steps.length ?? 0
  )

  const completedCount = computed(() => completedStepIds.value.size)

  const progressPercent = computed(() =>
    totalSteps.value > 0
      ? Math.round((completedCount.value / totalSteps.value) * 100)
      : 0
  )

  const currentStepIsSession = computed(() => !!currentStep.value && isSessionStep(currentStep.value))
  const currentStepReadOnly = computed(() => !!currentStep.value?.apiCall.readOnly)
  /** seconds until a waiting step may run (its required step's completion + waitSeconds), else 0 */
  const waitRemaining = computed(() => {
    const step = currentStep.value
    const w = step?.apiCall.waitSeconds
    if (!step || !w || !step.requiresStepId) return 0
    const at = stepResults.value[step.requiresStepId]?.executedAt
    if (!at) return 0
    return Math.max(0, Math.ceil((Date.parse(at) + w * 1000 - nowTick.value) / 1000))
  })

  const canExecuteCurrentStep = computed(() => {
    if (!currentStep.value || isExecuting.value) return false
    const step = currentStep.value
    if (waitRemaining.value > 0) return false
    if (!step.requiresStepId) return true
    return completedStepIds.value.has(step.requiresStepId)
  })

  const canAdvance = computed(() =>
    currentStep.value
      ? completedStepIds.value.has(currentStep.value.id)
      : false
  )

  const isTrackComplete = computed(() =>
    activeTrack.value
      ? activeTrack.value.steps.every(s => completedStepIds.value.has(s.id))
      : false
  )

  // --- Unanswered sends ---

  const { t } = useI18n()
  const unanswered: Record<string, UnansweredRun> = readUnanswered()

  function readUnanswered(): Record<string, UnansweredRun> {
    try {
      return JSON.parse(localStorage.getItem(UNANSWERED_KEY) || '{}')
    } catch {
      return {}
    }
  }

  function keepUnanswered(): void {
    try {
      localStorage.setItem(UNANSWERED_KEY, JSON.stringify(unanswered))
    } catch (e) {
      log.warn('Failed to save the unanswered tutorial sends:', e)
    }
  }

  function forgetUnanswered(prefix: string): void {
    for (const slot of Object.keys(unanswered)) if (slot.startsWith(prefix)) delete unanswered[slot]
    keepUnanswered()
  }

  function lostMessage(writes: boolean): string {
    return writes
      ? t('tutorialRunner.lostWrite', 'No answer came back, so this step may have run. Run it again: if it did, you get its answer, and nothing runs twice.')
      : t('tutorialRunner.lostSafe', 'No answer came back from the console. Run the step again.')
  }

  /** a step's send through the console: a write carries a key, and a send not answered is asked about, never rebuilt */
  async function sendStep(step: TutorialStep, body: any, path: string, token: string | null, registry: 'a' | 'b') {
    const method = step.apiCall.method
    if (onlyReads(method)) {
      const read = await tutorialApiService.executeStep(step.apiCall, body, path, token, step.apiCall.authType, registry)
      return read.lost ? { ...read, error: lostMessage(false) } : read
    }
    const slot = `${activeTrack.value!.id}/${step.id}`
    const run = unanswered[slot] || { key: newIdempotencyKey(), method, path, body, authType: step.apiCall.authType, authToken: token, registry }
    unanswered[slot] = run
    keepUnanswered()
    const answer = await tutorialApiService.executeStep(
      { ...step.apiCall, method: run.method }, run.body, run.path, run.authToken, run.authType, run.registry, run.key)
    if (answer.lost) return { ...answer, error: lostMessage(true) }
    if (answer.outcome !== 'unknown') {
      delete unanswered[slot]
      keepUnanswered()
    }
    return answer
  }

  // --- Actions ---

  function loadTrack(track: TutorialTrack) {
    activeTrack.value = track
    currentStepIndex.value = 0
    completedStepIds.value = new Set()
    capturedValues.value = {}
    stepResults.value = {}

    // Restore saved progress
    const saved = loadProgress(track.id)
    if (saved) {
      completedStepIds.value = new Set(saved.completedStepIds)
      capturedValues.value = scrubSecrets({ ...saved.capturedValues })   // V0681 80-LC: progress saved before kept tokens
      currentStepIndex.value = saved.lastStepIndex
    }
    seedRunValues()
  }

  function seedRunValues() {
    if (capturedValues.value.runTicker === undefined) {
      capturedValues.value = { ...capturedValues.value, runTicker: newRunTicker() }
    }
  }

  if (typeof window !== 'undefined' && !ticker) ticker = setInterval(() => { nowTick.value = Date.now() }, 1000)

  function goToStep(index: number) {
    if (index >= 0 && index < totalSteps.value) {
      currentStepIndex.value = index
    }
  }

  function nextStep() {
    if (currentStepIndex.value < totalSteps.value - 1) {
      currentStepIndex.value++
    }
  }

  function previousStep() {
    if (currentStepIndex.value > 0) {
      currentStepIndex.value--
    }
  }

  /**
   * V0682 82-TW: a step with retryWhile asks again while the answer is one of its codes (something another registry sends,
   * such as a peer's card, has not arrived yet), every everySeconds, for at most upToSeconds. result.waiting shows the asks
   * while it waits, and the last answer decides the step. Without retryWhile the first answer decides, as before. Leaving
   * the track (another track, or a reset) stops the asking.
   */
  async function askWhileWaiting<R extends { statusCode: number }>(step: TutorialStep, result: StepResult, ask: () => Promise<R>): Promise<R> {
    const w = step.apiCall.retryWhile
    const run = stepResults.value
    const started = Date.now()
    for (let asked = 1; ; asked++) {
      const response = await ask()
      if (!w) return response
      const seconds = Math.round((Date.now() - started) / 1000)
      const notYet = w.statusCodes.includes(response.statusCode)
      if (notYet || asked > 1) result.waiting = { asked, seconds, upToSeconds: w.upToSeconds }
      if (!notYet || seconds + w.everySeconds > w.upToSeconds || stepResults.value !== run) return response
      stepResults.value[step.id] = { ...result }
      await new Promise((resolve) => setTimeout(resolve, w.everySeconds * 1000))
      if (stepResults.value !== run) return response
    }
  }

  /**
   * Core execution: run the current step's API call through the proxy.
   *
   * Flow:
   * 1. Resolve path variables ($agentDid → actual DID)
   * 2. Resolve body variables ($bootstrapToken → actual token)
   * 3. Determine which SANDBOX token to forward
   * 4. Call tutorialApiService.executeStep (production auth is automatic)
   * 5. Validate response
   * 6. Capture values from response
   * 7. Persist progress
   */
  async function executeCurrentStep(): Promise<StepResult> {
    const step = currentStep.value
    if (!step) throw new Error('No active step')

    isExecuting.value = true

    // Build resolved path (replace $variables)
    const resolvedPath = resolvePath(step.apiCall.path, step.apiCall.pathParams)

    // Build resolved body (inject captured values)
    const resolvedBody = resolveBody(step.apiCall.body, step.apiCall.bodyDynamic)
    // V0681 80-LC: no password anywhere; a sign-in step is a session step, and its request shows no body
    const registry = registryOf(step)
    const sessionStep = isSessionStep(step)
    const sendBody = resolvedBody
    const shownBody = sessionStep ? null : resolvedBody

    // Determine sandbox auth token from captured values
    const sandboxToken = resolveSandboxAuthToken(step.apiCall.authType, step.apiCall.authTokenRef)
    const isFormEncoded = step.apiCall.formEncoded || FORM_ENDPOINTS.has(resolvedPath)

    // V0681 80-LC: the address shown is the sandbox's own public one, as its card states it
    const displayUrl = sessionStep
      ? tutorialApiService.sessionDisplay(registry, sandboxFacts.value[registry], step.apiCall.sessionRole)
      : tutorialApiService.buildDisplayUrl(resolvedPath, sandboxFacts.value[registry])

    // Build display headers (informational — shows what hits the sandbox)
    const displayHeaders = tutorialApiService.buildDisplayHeaders(
      step.apiCall.authType,
      sandboxToken || undefined,
      isFormEncoded,
      step.apiCall.headers
    )

    // Record the request we're about to make
    const result: StepResult = {
      stepId: step.id,
      status: 'executing',
      request: {
        method: step.apiCall.method,
        url: displayUrl,
        headers: displayHeaders,
        body: shownBody
      },
      executedAt: new Date().toISOString()
    }
    stepResults.value[step.id] = result

    try {
      // V0681 80-LC: a read-only step is shown, never run; a session step starts this person's session on the server;
      // every other step goes through the console's execute on that session (registry B too: Sandbox A relays it)
      if (step.apiCall.readOnly) {
        result.status = 'skipped'
        result.response = { statusCode: 0, body: { not_run: step.apiCall.readOnlyWhy || 'This step changes the sandbox for everyone, so the tutorial shows it without running it.' }, timeMs: 0 }
        completedStepIds.value.add(step.id)
        saveProgress()
        return result
      }
      const isAdminEndpoint = resolvedPath.startsWith('/admin/tutorial/')
      const response = sessionStep
        ? await (async () => {
            const startTime = Date.now()
            // V0682 82-TW: a step with sessionRole opens the person's second account for that role (the Guild's worker)
            const role = step.apiCall.sessionRole
            const r = await tutorialApiService.ensureSession(registry, role)
            if (r.ok) {
              sandboxFacts.value = { ...sandboxFacts.value, ...r.facts }
              return { statusCode: 200, body: { access_token: role ? `session:${registry}:${role}` : `session:${registry}`, signed_in_for_you: true, sandbox: r.facts[registry]?.name || null }, timeMs: Date.now() - startTime }
            }
            return { statusCode: r.status, body: r.body, timeMs: Date.now() - startTime, error: r.lost ? lostMessage(false) : r.error }
          })()
        : isAdminEndpoint
        ? await (async () => {
            // Admin tutorial endpoints run on this console directly (not proxied to the sandbox)
            const { apiClient } = await import('@/services/api/client')
            const startTime = Date.now()
            try {
              // generate-proof proves two at a time on the server, so a call can queue: 180 s, like tutorialApiService.
              const resp = await apiClient.post(resolvedPath, sendBody, { timeout: 180000, quietNoAnswer: true })
              return { statusCode: resp.status || 200, body: resp.data, timeMs: Date.now() - startTime }
            } catch (err: any) {
              return {
                statusCode: err.response?.status || 0,
                body: err.response?.data || null,
                timeMs: Date.now() - startTime,
                error: err.response ? err.message : lostMessage(false)
              }
            }
          })()
        : await askWhileWaiting(step, result, () => sendStep(step, sendBody, resolvedPath, sandboxToken, registry))

      result.response = {
        statusCode: response.statusCode,
        body: response.body,
        timeMs: response.timeMs
      }

      // Validate
      const isSuccess = step.validation.successStatusCodes.includes(response.statusCode)

      if (isSuccess) {
        result.status = 'success'

        // Capture values from response
        if (step.captures && response.body) {
          const captured: Record<string, any> = {}
          for (const rule of step.captures) {
            const value = getNestedValue(response.body, rule.responsePath)
            if (value !== undefined) {
              captured[rule.key] = value
              capturedValues.value[rule.key] = value
            }
          }
          result.capturedValues = captured
        }

        // Mark complete
        completedStepIds.value.add(step.id)

        // Persist
        saveProgress()

        // f038: Record achievement if track just completed
        if (activeTrack.value && activeTrack.value.steps.every(s => completedStepIds.value.has(s.id))) {
          recordAchievement(activeTrack.value)
        }
      } else {
        result.status = 'failed'
        result.error = response.error ||
          step.validation.failureMessage ||
          `Expected status ${step.validation.successStatusCodes.join('/')}, got ${response.statusCode}`
      }
    } catch (err: any) {
      result.status = 'failed'
      result.error = err.message
    } finally {
      isExecuting.value = false
      stepResults.value[step.id] = { ...result }
    }

    return result
  }

  // --- Sandbox Auth Token Resolution ---
  // All sandbox tokens come from capturedValues — NEVER from authStore

  function resolveSandboxAuthToken(authType: string, tokenRef?: string): string | null {
    // If explicit token reference provided, use it
    if (tokenRef) {
      const key = tokenRef.startsWith('$') ? tokenRef.slice(1) : tokenRef
      return capturedValues.value[key] || null
    }
    // Fallback: infer from authType using convention
    if (authType === 'developer' || authType === 'admin') {
      return capturedValues.value['developerToken'] || null
    }
    if (authType === 'agent') {
      return capturedValues.value['agentToken'] || null
    }
    if (authType === 'bootstrap') {
      return capturedValues.value['bootstrapToken'] || null
    }
    return null
  }

  // --- Variable Resolution ---

  function resolvePath(
    path: string,
    pathParams?: Record<string, string>
  ): string {
    let resolved = path
    if (pathParams) {
      for (const [param, ref] of Object.entries(pathParams)) {
        const value = ref.startsWith('$')
          ? capturedValues.value[ref.slice(1)] || ref
          : ref
        resolved = resolved.replace(`{${param}}`, encodeURIComponent(value))
      }
    }
    // Also resolve any remaining $variables in the path
    resolved = resolved.replace(/\$(\w+)/g, (_, key) =>
      capturedValues.value[key] !== undefined ? String(capturedValues.value[key]) : `$${key}`
    )
    return resolved
  }

  function resolveBody(
    body: Record<string, any> | null | undefined,
    dynamicFields?: DynamicBodyField[]
  ): any {
    if (!body) return null
    const resolved = JSON.parse(JSON.stringify(body)) // Deep clone

    // Replace $variable strings in values
    resolveObjectVariables(resolved)

    // Apply dynamic field overrides
    if (dynamicFields) {
      for (const field of dynamicFields) {
        const value = capturedValues.value[field.capturedKey]
        if (value !== undefined) {
          setNestedValue(resolved, field.jsonPath, value)
        }
      }
    }

    return resolved
  }

  function resolveObjectVariables(obj: any): void {
    if (!obj || typeof obj !== 'object') return
    for (const key of Object.keys(obj)) {
      if (typeof obj[key] === 'string' && obj[key].startsWith('$')) {
        const capturedKey = obj[key].slice(1)
        if (capturedValues.value[capturedKey] !== undefined) {
          obj[key] = capturedValues.value[capturedKey]
        }
      } else if (typeof obj[key] === 'object' && obj[key] !== null) {
        resolveObjectVariables(obj[key])
      }
    }
  }

  // --- Helpers ---

  function getNestedValue(obj: any, path: string): any {
    return path.split('.').reduce((acc, key) => {
      if (acc == null) return undefined
      // Support numeric array indices: "peers.0.id" → acc[0]
      const index = Number(key)
      return Number.isInteger(index) ? acc[index] : acc[key]
    }, obj)
  }

  function setNestedValue(obj: any, path: string, value: any): void {
    const keys = path.split('.')
    const last = keys.pop()!
    const target = keys.reduce((acc, key) => {
      if (acc[key] === undefined) acc[key] = {}
      return acc[key]
    }, obj)
    target[last] = value
  }

  // --- Persistence ---

  function saveProgress(): void {
    if (!activeTrack.value) return
    try {
      const allProgress = loadAllProgress()
      const existing = allProgress[activeTrack.value.id]
      const isNowComplete = activeTrack.value.steps.every(s => completedStepIds.value.has(s.id))
      allProgress[activeTrack.value.id] = {
        trackId: activeTrack.value.id,
        completedStepIds: Array.from(completedStepIds.value),
        capturedValues: scrubSecrets({ ...capturedValues.value }),
        lastStepIndex: currentStepIndex.value,
        savedAt: new Date().toISOString(),
        firstStepAt: existing?.firstStepAt || new Date().toISOString(),
        completedAt: isNowComplete ? (existing?.completedAt || new Date().toISOString()) : existing?.completedAt
      }
      localStorage.setItem(STORAGE_KEY, JSON.stringify(allProgress))
    } catch (e) {
      log.warn('Failed to save tutorial progress:', e)
    }
  }

  function loadProgress(trackId: string): SavedTrackProgress | null {
    const all = loadAllProgress()
    return all[trackId] || null
  }

  function loadAllProgress(): Record<string, SavedTrackProgress> {
    try {
      return JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}')
    } catch {
      return {}
    }
  }

  function resetTrack(): void {
    if (!activeTrack.value) return
    forgetUnanswered(`${activeTrack.value.id}/`)
    completedStepIds.value = new Set()
    capturedValues.value = {}
    stepResults.value = {}
    currentStepIndex.value = 0
    seedRunValues()

    try {
      const allProgress = loadAllProgress()
      delete allProgress[activeTrack.value.id]
      localStorage.setItem(STORAGE_KEY, JSON.stringify(allProgress))
    } catch (e) {
      log.warn('Failed to clear tutorial progress:', e)
    }
  }

  function resetAll(): void {
    forgetUnanswered('')
    try {
      localStorage.removeItem(STORAGE_KEY)
    } catch (e) {
      log.warn('Failed to clear all tutorial progress:', e)
    }
    completedStepIds.value = new Set()
    capturedValues.value = {}
    stepResults.value = {}
    currentStepIndex.value = 0
    activeTrack.value = null
  }

  /** the last check could not be read (null after an attempt): neither "on" nor "off" is known */
  const sandboxCheckFailed = ref(false)
  async function checkSandbox(): Promise<boolean | null> {
    sandboxHealthy.value = await tutorialApiService.checkSandboxHealth()
    sandboxCheckFailed.value = sandboxHealthy.value === null
    return sandboxHealthy.value
  }

  // f038: Record achievement on track completion (idempotent — backend deduplicates)
  async function recordAchievement(track: TutorialTrack): Promise<void> {
    const achievementType = achievementTypeFor(track.id)

    try {
      const { apiClient } = await import('@/services/api/client')
      const { useAuthStore } = await import('@/stores/auth')
      const authStore = useAuthStore()

      // Use the currently selected agent from the agent selector (top-right dropdown)
      // If no agent selected, record without payout — user can claim later via /claim-pending
      const agentDid = authStore.activeAgent?.did || undefined

      const result = await apiClient.post('/achievements/record', {
        achievement_type: achievementType,
        agent_did: agentDid,
        metadata: {
          track_id: track.id,
          track_name: track.title,
          steps_completed: track.steps.length,
          completed_at: new Date().toISOString(),
        }
      })
      const data = result.data || result
      import.meta.env.DEV && console.log(`[Achievement] ${data.status}: ${achievementType}${data.achievement?.payout_avt ? ' +' + data.achievement.payout_avt + ' units' : ''}`)

      // Check if all tutorials complete → award master achievement (every track the hub lists)
      const allProgress = loadAllProgress()
      const allTrackIds = allTracks.map(t => t.id)
      const allComplete = allTrackIds.every(id => {
        const p = allProgress[id]
        return p && p.completedAt
      })
      if (allComplete) {
        await apiClient.post('/achievements/record', {
          achievement_type: 'all_tutorials_complete',
          agent_did: agentDid,
          metadata: { completed_at: new Date().toISOString() }
        })
        log.info('ALL TUTORIALS COMPLETE — Protocol Master!')
      }
    } catch (e) {
      log.warn('[Achievement] Failed to record (non-blocking):', e)
    }
  }

  return {
    // State
    activeTrack, currentStepIndex, completedStepIds,
    capturedValues, stepResults, isExecuting, sandboxHealthy, sandboxCheckFailed,
    // Computed
    currentStep, totalSteps, completedCount, progressPercent,
    canExecuteCurrentStep, canAdvance, isTrackComplete, currentStepIsSession, currentStepReadOnly, waitRemaining, sandboxFacts,
    // Actions
    loadTrack, goToStep, nextStep, previousStep,
    executeCurrentStep, resetTrack, resetAll, checkSandbox,
    // Utilities (exposed for hub)
    loadAllProgress
  }
})
