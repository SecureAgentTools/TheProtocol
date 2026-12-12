// ============================================================================
// TheProtocol Tutorial System — API Service
// Wraps the NEW /admin/tutorial/execute endpoint (NOT admin_api_test.py)
// ============================================================================

import { apiClient } from '@/services/api/client'
import type { ApiCallDefinition } from '../types/tutorial.types'

interface ProxyResponse {
  status_code: number
  response: any
  response_time: number
  error?: string | null
  outcome?: string
}

class TutorialApiService {
  private readonly PROXY_ENDPOINT = '/admin/tutorial/execute'
  private readonly HEALTH_ENDPOINT = '/admin/tutorial/health'
  private readonly SESSION_ENDPOINT = '/admin/tutorial/session'

  /**
   * Execute a tutorial API call through the dedicated sandbox proxy.
   *
   * IMPORTANT: The production developer JWT authenticates the user to ACCESS
   * this endpoint (handled automatically by apiClient's interceptor).
   * auth_token is a session marker or a placeholder: the console puts the real credential in on its server (V0681 80-LC).
   * These are two completely different auth contexts.
   */
  async executeStep(
    apiCall: ApiCallDefinition,
    resolvedBody: any | null,
    resolvedPath: string,
    sandboxAuthToken: string | null,
    sandboxAuthType: string,
    registry: 'a' | 'b' = 'a',
    runKey?: string
  ): Promise<{
    statusCode: number
    body: any
    timeMs: number
    error?: string
    /** V0683 83-TU: 'unknown' when the console cannot say whether this send ran; the same key asks again */
    outcome?: string
    /** no answer reached the page: the console may have run the step */
    lost?: boolean
  }> {
    const startTime = Date.now()

    try {
      // V0681 80-LC: auth_token is a marker (session:a, session:b) or a placeholder the console handed out, never a credential
      const response = await apiClient.post(this.PROXY_ENDPOINT, {
        method: apiCall.method,
        path: resolvedPath,
        body: resolvedBody,
        auth_token: sandboxAuthToken,
        auth_type: sandboxAuthType,
        registry
      }, {
        // the console gives the sandbox 30 s: the page waits longer, so a slow step's answer still arrives
        timeout: 45000,
        // the step says itself that no answer came back
        quietNoAnswer: true,
        ...(runKey ? { headers: { 'Idempotency-Key': runKey } } : {})
      })

      const data: ProxyResponse = response.data

      return {
        statusCode: data.status_code,
        body: data.response,
        timeMs: data.response_time || (Date.now() - startTime),
        error: data.error || undefined,
        outcome: data.outcome
      }
    } catch (err: any) {
      return {
        statusCode: err.response?.status || 0,
        body: err.response?.data || null,
        timeMs: Date.now() - startTime,
        error: err.message || 'Request failed',
        // a gateway's 502/504 is no answer from the console either: it may have run the step
        lost: !err.response || err.response.status === 502 || err.response.status === 504
      }
    }
  }

  /** V0681 80-LC: the address shown is the sandbox's own public one, as its card states it (a name until the session says) */
  buildDisplayUrl(path: string, facts?: { name?: string | null; public_url?: string | null }): string {
    const base = facts?.public_url || `https://${(facts?.name || 'the tutorial sandbox').replace(/\s+/g, '-').toLowerCase()}`
    return `${base}/api/v1${path}`
  }

  /** what a session step's request line says: no call leaves the page for the sandbox, the console signs in for you */
  sessionDisplay(registry: 'a' | 'b', facts?: { name?: string | null }, role?: 'worker'): string {
    const where = facts?.name || (registry === 'b' ? 'the second sandbox' : 'the sandbox')
    if (role) return `${this.SESSION_ENDPOINT}?role=${role} (this console signs you in to ${where} with a second account of your own, for the ${role})`
    return `${this.SESSION_ENDPOINT} (this console signs you in to ${where} with an account of your own)`
  }

  /**
   * V0681 80-LC: this person's sandbox session for `registry`, started on the console's server only when it is not already
   * open (the console allows a few a hour). Answers the sandboxes' labels, never a token. V0682 82-TW: with a role, the
   * person's second account for it (the Guild's worker) on Sandbox A, opened after the person's own session.
   */
  async ensureSession(registry: 'a' | 'b', role?: 'worker'): Promise<{ ok: boolean; status: number; body: any; error?: string; lost?: boolean; facts: Record<string, { name?: string | null; public_url?: string | null }> }> {
    const facts = (d: any) => Object.fromEntries((d?.sandboxes || []).map((x: any) => [x.registry, { name: x.name, public_url: x.public_url }]))
    try {
      const cur = await apiClient.get(this.SESSION_ENDPOINT)
      const has = (d: any) => role ? !!d?.roles?.[role]?.ready : (d?.sandboxes || []).some((x: any) => x.registry === registry)
      if (cur.data?.ready && has(cur.data)) return { ok: true, status: 200, body: cur.data, facts: facts(cur.data) }
      const made = role
        ? await apiClient.post(this.SESSION_ENDPOINT, {}, { params: { role } })
        : await apiClient.post(this.SESSION_ENDPOINT, {})
      if (made.data?.ready && has(made.data)) return { ok: true, status: 200, body: made.data, facts: facts(made.data) }
      return { ok: false, status: 503, body: made.data, error: role ? `The ${role}'s sandbox session did not open` : registry === 'b' ? 'This console has no second sandbox to sign you in to' : 'The sandbox session did not open', facts: facts(made.data) }
    } catch (err: any) {
      return { ok: false, status: err.response?.status || 0, body: err.response?.data || null, error: err.response?.data?.detail || err.message, facts: {}, lost: !err.response }
    }
  }

  /**
   * Build the display headers shown to the user (informational only).
   * Shows what headers the sandbox call uses.
   */
  buildDisplayHeaders(
    authType: string,
    tokenValue?: string,
    isFormEncoded?: boolean,
    extraHeaders?: Record<string, string>
  ): Record<string, string> {
    const headers: Record<string, string> = {
      'Content-Type': isFormEncoded
        ? 'application/x-www-form-urlencoded'
        : 'application/json'
    }

    if (authType === 'developer' || authType === 'admin' || authType === 'agent') {
      headers['Authorization'] = `Bearer ${this.maskToken(tokenValue)}`
    } else if (authType === 'bootstrap') {
      headers['Bootstrap-Token'] = this.maskToken(tokenValue)
    }

    if (extraHeaders) {
      Object.assign(headers, extraHeaders)
    }

    return headers
  }

  /** V0681 80-LC: the page holds no token: a session marker or a placeholder is what it shows */
  private maskToken(token?: string): string {
    if (!token) return '<pending>'
    if (token === 'session:a' || token === 'session:b') return 'your sandbox session (held by the console)'
    if (token === 'session:a:worker') return 'the worker\'s sandbox session (held by the console)'
    if (token.startsWith('‹held for you #')) return token
    return 'held by the console'
  }

  /**
   * Generate a real UltraHonk proof (Noir + Barretenberg) for a tutorial circuit.
   * Runs nargo execute + bb prove on the server, with a random salt and a random
   * label, and answers with the proof as base64.
   *
   * `agentDid` is the agent that will submit the proof: its reference is derived
   * from that DID and the label (public_inputs.reference_label), and
   * /attestations/submit does not verify it for any other agent.
   *
   * Available circuits (the v1.0.0 ids are answered with the v2.0.0 proof):
   * - "fairMarkupPolicy/v2.0.0"
   * - "accurateResourceUsagePolicy/v2.0.0"
   * - "fairCrossRegistryFee/v2.0.0"
   * - "contentSafetyAttestation/v2.0.0"
   *
   * Submit `circuit_id` and `public_inputs` (reference_label included) from this
   * answer as they are, with that agent's token: the registry compares every
   * stated public input with the value the proof carries.
   */
  async generateZkpProof(circuitId: string, agentDid: string): Promise<{
    circuit_id: string
    proof_bytes_base64: string
    /** the public inputs as decimal strings, and reference_label */
    public_inputs: Record<string, string>
    /** the commitment the circuit outputs, as a decimal string */
    public_outputs: Record<string, string>
    generation_time_ms: number
  }> {
    const response = await apiClient.post('/admin/tutorial/generate-proof', {
      circuit_id: circuitId,
      agent_did: agentDid
    }, { timeout: 180000 })  // 3 min: proving is slow, and the server proves two at a time
    return response.data
  }

  /**
   * Health check — verify sandbox is reachable.
   * Uses the production JWT automatically via apiClient interceptor.
   */
  /** true = the sandbox tier answers healthy; false = it answered "not healthy", or this registry serves no sandbox tier
   *  (404); null = the check itself failed (§FESUITE, 2026-10-04: a failed check said "switched off on this registry") */
  async checkSandboxHealth(): Promise<boolean | null> {
    try {
      const response = await apiClient.get(this.HEALTH_ENDPOINT, { timeout: 5000 })
      return response.data?.healthy === true
    } catch (e: any) {
      return e?.response?.status === 404 ? false : null
    }
  }
}

export const tutorialApiService = new TutorialApiService()
